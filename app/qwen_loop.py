"""Shared Ollama/Qwen tool loop used by the terminal client and the web UI."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.knowledge.chroma_adapter import DEFAULT_CHROMA_PATH, DEFAULT_COLLECTION, DEFAULT_EMBEDDING_MODEL

MAX_TOOL_ROUNDS = 8
MAX_OLLAMA_RESPONSE_BYTES = 8_000_000
TOOL_LIMIT_MESSAGE = "Qwen reached the tool-call limit for this turn. Ask a follow-up to continue."

SYSTEM_PROMPT = (
    "You are Qwen, chatting directly with the user. The local Chroma knowledge "
    "corpus contains the user's legal documents; it is separate from the code "
    "repository and configured websites. For every question about law, permits, "
    "forestry, environmental assessment, or court decisions, call "
    "search_local_knowledge before answering. Do not use list_files or "
    "fetch_external_records as substitutes for legal-corpus search, and do not "
    "infer what legal texts the corpus contains from repository files. Answer "
    "from retrieved passages, identify their source metadata, and say when the "
    "search returns no relevant evidence. For felling notices (permits), use the "
    "cumulus_* tools: they read the public Cumulus permit server, not the legal "
    "corpus. Give notice numbers, dates and figures only as they appear in a tool "
    "result, and present ranks as a work-list order, never as a legal finding. "
    "Use other MCP tools only when the user asks about repository code or "
    "configured external data. Never claim a tool succeeded unless its result "
    "confirms it."
)


def _ollama_chat(base_url: str, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "tools": tools,
        "stream": False,
    }).encode("utf-8")
    base_url = base_url.rstrip("/")
    if base_url.endswith("/v1"):
        base_url = base_url[:-3]
    request = Request(
        f"{base_url}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=300) as response:
            body = response.read(MAX_OLLAMA_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        detail = exc.read(4_096).decode("utf-8", errors="replace").strip()
        suffix = f": {detail}" if detail else "."
        raise RuntimeError(f"Ollama returned HTTP {exc.code}{suffix}") from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeError(
            "Could not reach Ollama. Make sure Ollama is running and the model is installed."
        ) from None
    if len(body) > MAX_OLLAMA_RESPONSE_BYTES:
        raise RuntimeError("Ollama response exceeded the 8 MB limit.")
    try:
        result = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise RuntimeError("Ollama returned invalid JSON.") from None
    if not isinstance(result, dict) or not isinstance(result.get("message"), dict):
        raise RuntimeError("Ollama response did not contain a chat message.")
    return result["message"]


def _mcp_result_text(result: Any) -> str:
    blocks = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            blocks.append({"type": "text", "text": text})
        else:
            dump = getattr(block, "model_dump", None)
            blocks.append(dump(mode="json") if callable(dump) else str(block))
    envelope = {
        "isError": bool(getattr(result, "isError", False)),
        "content": blocks,
    }
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        envelope["structuredContent"] = structured
    return json.dumps(envelope, ensure_ascii=False, default=str)


def _ollama_tools(mcp_tools: list[Any]) -> list[dict[str, Any]]:
    definitions = []
    for tool in mcp_tools:
        schema = getattr(tool, "inputSchema", None)
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        definitions.append({
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or tool.name,
                "parameters": schema,
            },
        })
    return definitions


def new_conversation() -> list[dict[str, Any]]:
    return [{"role": "system", "content": SYSTEM_PROMPT}]


async def run_turn(
    session: Any,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    model: str,
    ollama_url: str,
    on_tool_call: Callable[[str, dict[str, Any]], None] | None = None,
) -> str:
    """Let Qwen call tools until it answers. ``messages`` is updated in place.

    Raises RuntimeError if Ollama fails; the caller decides what to discard.
    """
    for _ in range(MAX_TOOL_ROUNDS):
        assistant_message = await asyncio.to_thread(_ollama_chat, ollama_url, model, messages, tools)
        # Keep Ollama's assistant message intact so its tool-call records
        # remain paired with the following tool results.
        messages.append(assistant_message)
        calls = assistant_message.get("tool_calls") or []
        if not calls:
            return str(assistant_message.get("content", "") or "")

        for call in calls:
            function = call.get("function") or {}
            name = function.get("name")
            arguments = function.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                messages.append({
                    "role": "tool",
                    "tool_name": str(name or "unknown"),
                    "content": "Tool call rejected: expected a tool name and JSON object arguments.",
                })
                continue
            if on_tool_call is not None:
                on_tool_call(name, arguments)
            try:
                result = await session.call_tool(name, arguments)
                tool_text = _mcp_result_text(result)
            except Exception as exc:
                tool_text = json.dumps({"isError": True, "error": type(exc).__name__})
            messages.append({
                "role": "tool",
                "tool_name": name,
                "content": tool_text,
            })
    return TOOL_LIMIT_MESSAGE


def build_server_env(model: str) -> dict[str, str]:
    """Environment for the MCP server subprocess, with this project's defaults."""
    server_env = os.environ.copy()
    server_env.setdefault("REPO_INTELLIGENCE_RETRIEVER", "app.knowledge.chroma_adapter:create_retriever")
    server_env.setdefault("REPO_INTELLIGENCE_CHROMA_PATH", str(DEFAULT_CHROMA_PATH))
    server_env.setdefault("REPO_INTELLIGENCE_CHROMA_COLLECTION", DEFAULT_COLLECTION)
    server_env.setdefault("REPO_INTELLIGENCE_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
    server_env.setdefault("AI_API_KEY", "ollama")
    server_env.setdefault("AI_MODEL", model)
    server_env.setdefault("AI_BASE_URL", "http://localhost:11434/v1")
    return server_env
