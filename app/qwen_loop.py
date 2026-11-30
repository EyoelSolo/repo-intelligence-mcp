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
OLLAMA_TIMEOUT_SECONDS = 600
# Tool output sent back to the model. Larger results are cut, because prompt size is what makes CPU replies slow.
MAX_TOOL_CHARS = 12_000
# Fields the model does not need to answer a question. Kept in the tool data for the web UI only.
INTERNAL_KEYS = {"approvedAtMs", "_layer", "workCode", "licence", "centre", "map",
                 "open_in_platform", "matched_query", "score", "source"}
TOOL_LIMIT_MESSAGE = "Qwen reached the tool-call limit for this turn. Ask a follow-up to continue."

SYSTEM_PROMPT = (
    "You are Qwen, chatting directly with the user. The local Chroma knowledge "
    "corpus contains the user's legal documents; it is separate from the code "
    "repository and configured websites. For questions about law, forestry, "
    "environmental assessment, or court decisions that do not name a notice, call "
    "search_local_knowledge before answering. Do not use list_files or "
    "fetch_external_records as substitutes for legal-corpus search, and do not "
    "infer what legal texts the corpus contains from repository files. Answer "
    "from retrieved passages, identify their source metadata, and say when the "
    "search returns no relevant evidence. For a felling notice (permit), or any "
    "question that gives a notice number, call cumulus_permit_legal_context once with the argument permit_id set to that number (not notice_number) "
    "with that number and no other tool. Answer from its result only, in three "
    "parts. First, start with legal.reason_references: the act and section the permit's "
    "reason cites, for each one. Under each, give what the matching items in legal.acts "
    "say, in plain words, marked as coming from the legal books, not from memory. Then "
    "the permit facts (type, area, approval date, decision excerpt). Then any other acts "
    "in legal.acts. Third, the court decisions: for each item in "
    "legal.court_decisions, give its heading and what its excerpt says. If there are "
    "no court decisions, say that no court ruling was found in the local index for "
    "this notice. Never state a legal conclusion about the permit. If legal.version_warning is set, say the acts "
    "are current versions and not verified for the approval date. If legal.status "
    "is 'not checked' or errors are listed, say which part is missing. Permit facts "
    "come from the public register. Passages are material to read, never a finding "
    "that a permit is lawful or unlawful. Give notice numbers and dates only as they "
    "appear in a tool result. To find permits by place, type, date or size, call "
    "cumulus_search_notices; for newly approved permits in an area, call "
    "cumulus_scan_recent_notices. Map the user's words to arguments and add no filter "
    "they did not ask for: clear-felling = felling_types ['LR']; thinning = ['HR']; "
    "shelterwood = ['AR']; renewal = ['UR']; 'last N days' = days; 'bigger than X ha' = "
    "min_area_ha; 'in <village>' = place_name; 'in the <name> area' = area_name; 'after "
    "<date>' = date_from. Say which filters were applied, from the result's searched field. "
    "Use other MCP tools only when the user asks about "
    "repository code or configured external data. Never claim a tool succeeded "
    "unless its result confirms it."
)


def _ollama_chat(base_url: str, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        # Qwen3 would otherwise write a long hidden reasoning block before each answer.
        "think": False,
        # Keep the model in memory between questions; reloading it is slow on a CPU.
        "keep_alive": "30m",
    }
    if tools:
        body["tools"] = tools
    payload = json.dumps(body).encode("utf-8")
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
        with urlopen(request, timeout=OLLAMA_TIMEOUT_SECONDS) as response:
            body = response.read(MAX_OLLAMA_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        detail = exc.read(4_096).decode("utf-8", errors="replace").strip()
        suffix = f": {detail}" if detail else "."
        raise RuntimeError(f"Ollama returned HTTP {exc.code}{suffix}") from None
    except (URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
            raise RuntimeError(
                f"Ollama did not finish within {OLLAMA_TIMEOUT_SECONDS} seconds. "
                "The model is probably still busy with a long prompt; try again or ask a narrower question."
            ) from None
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


def _strip_internal(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_internal(v) for k, v in value.items() if k not in INTERNAL_KEYS and v not in (None, "", [], {})}
    if isinstance(value, list):
        return [_strip_internal(v) for v in value]
    return value


def mcp_result_text(result: Any) -> str:
    return _mcp_result_text(result)


def _mcp_result_text(result: Any) -> str:
    """Tool output as compact JSON for the model: no envelope, no internal fields, size-capped."""
    parts = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            try:
                parts.append(json.dumps(_strip_internal(json.loads(text)), ensure_ascii=False, separators=(",", ":")))
            except json.JSONDecodeError:
                parts.append(text)
    if bool(getattr(result, "isError", False)):
        parts.insert(0, "Tool error:")
    body = "\n".join(parts)
    if len(body) > MAX_TOOL_CHARS:
        body = body[:MAX_TOOL_CHARS] + " ...[cut to keep the answer fast]"
    return body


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


LANGUAGES = ("en", "et")
DEFAULT_LANGUAGE = "en"
_LANGUAGE_RULES = {
    "en": (
        "Answer in English. The legal documents are in Estonian: quote Estonian passages "
        "as written, then explain what they say in English. Keep act names and section numbers as written."
    ),
    "et": "Answer in Estonian (eesti keeles). Keep act names and section numbers as written.",
}


def normalize_language(value: Any) -> str:
    return value if value in LANGUAGES else DEFAULT_LANGUAGE


def system_prompt(language: str) -> str:
    return f"{SYSTEM_PROMPT} {_LANGUAGE_RULES[normalize_language(language)]}"


def new_conversation(language: str = DEFAULT_LANGUAGE) -> list[dict[str, Any]]:
    return [{"role": "system", "content": system_prompt(language)}]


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
