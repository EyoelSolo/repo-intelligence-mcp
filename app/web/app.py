"""Local web UI: chat with Qwen over the MCP tools, and add acts and court rulings to the knowledge base.

Run with `uv run --extra rag --extra ui repo-intelligence-ui`, then open http://127.0.0.1:8765.
It binds to 127.0.0.1 by default; uploads and chat are not authenticated, so keep it local.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import threading
import urllib.request
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from app.cumulus_client import cumulus_health_url
from app.knowledge.chroma_adapter import DEFAULT_CHROMA_PATH, DEFAULT_COLLECTION, DEFAULT_EMBEDDING_MODEL
from app.knowledge.documents import (
    KIND_ACT,
    KIND_RULING,
    MAX_UPLOAD_BYTES,
    DocumentError,
    index_document,
    list_documents,
    open_collection,
)
from app.knowledge.permit_report import permit_report
from app.qwen_loop import _ollama_tools, build_server_env, new_conversation, normalize_language, run_turn, system_prompt

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_MODEL = "qwen3:8b"
DEFAULT_UI_PORT = 8765
MAX_MESSAGE_CHARS = 4_000
# A felling notice number is 8 to 12 digits, e.g. 50000436647.
NOTICE_NUMBER = re.compile(r"(?<![\w-])(\d{8,12})(?![\w-])")
MAX_SESSIONS = 50
MAX_FILES_PER_UPLOAD = 20


def _probe(url: str) -> str:
    """'ok' if the URL answers within 3 seconds, otherwise 'not reached'."""
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            return "ok" if response.status < 500 else "not reached"
    except Exception:
        return "not reached"


def _ollama_root(url: str) -> str:
    url = url.rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


def _collection_settings() -> tuple[str, str]:
    path = os.environ.get("REPO_INTELLIGENCE_CHROMA_PATH", str(DEFAULT_CHROMA_PATH)).strip()
    name = os.environ.get("REPO_INTELLIGENCE_CHROMA_COLLECTION", DEFAULT_COLLECTION).strip()
    return path, name


def _upload_root() -> Path:
    configured = os.environ.get("REPO_INTELLIGENCE_UPLOAD_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    path, _ = _collection_settings()
    return Path(path).expanduser().parent / "uploads"


def _get_embedder(app: Starlette) -> Any:
    with app.state.embedder_lock:
        if app.state.embedder is None:
            from sentence_transformers import SentenceTransformer

            name = os.environ.get("REPO_INTELLIGENCE_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL).strip()
            app.state.embedder = SentenceTransformer(name)
        return app.state.embedder


def _open_upload_collection() -> Any:
    path, name = _collection_settings()
    return open_collection(path, name)


@asynccontextmanager
async def lifespan(app: Starlette):
    model = os.environ.get("QWEN_MODEL", DEFAULT_MODEL)
    server = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from repo_intelligence_mcp import main; main()"],
        cwd=str(PROJECT_ROOT),
        env=build_server_env(model),
    )
    app.state.model = model
    app.state.ollama_url = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    app.state.chat_lock = asyncio.Lock()
    app.state.conversations: dict[str, list[dict[str, Any]]] = {}
    app.state.embedder = None
    app.state.embedder_lock = threading.Lock()
    print("Starting the repository intelligence MCP server...", flush=True)
    async with stdio_client(server) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            listed = await session.list_tools()
            app.state.session = session
            app.state.tools = _ollama_tools(listed.tools)
            print(f"MCP ready with {len(app.state.tools)} tools.", flush=True)
            yield


async def index(_request: Request) -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


async def status(request: Request) -> JSONResponse:
    app = request.app
    ollama, cumulus = await asyncio.gather(
        asyncio.to_thread(_probe, _ollama_root(app.state.ollama_url) + "/api/tags"),
        asyncio.to_thread(_probe, cumulus_health_url()),
    )
    _, name = _collection_settings()
    return JSONResponse({
        "model": app.state.model,
        "mcp_tools": len(app.state.tools),
        "ollama": ollama,
        "cumulus": cumulus,
        "collection": name,
    })


def _json_from_result(result: Any) -> dict[str, Any]:
    """The first JSON object in a tool result, read whole (the model-facing text may be cut)."""
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            try:
                value = json.loads(text)
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    return {}


async def chat(request: Request) -> JSONResponse:
    app = request.app
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "Send a JSON body."}, status_code=400)
    message = str(body.get("message", "")).strip()
    if not message:
        return JSONResponse({"error": "Type a question first."}, status_code=400)
    if len(message) > MAX_MESSAGE_CHARS:
        return JSONResponse({"error": f"Messages are limited to {MAX_MESSAGE_CHARS} characters."}, status_code=400)
    session_id = str(body.get("session_id") or "").strip()[:64] or uuid.uuid4().hex
    language = normalize_language(body.get("language"))

    async with app.state.chat_lock:
        conversations = app.state.conversations
        if session_id not in conversations:
            while len(conversations) >= MAX_SESSIONS:
                conversations.pop(next(iter(conversations)))
            conversations[session_id] = new_conversation()
        history = conversations[session_id]
        before = len(history)
        # Keep the instruction in step with the language chosen for this message.
        if history and history[0].get("role") == "system":
            history[0]["content"] = system_prompt(language)
        used: list[str] = []
        notice = NOTICE_NUMBER.search(message)
        try:
            if notice:
                # Permit questions get the lookup and a fixed report, not the model's choice of tool.
                number = notice.group(1)
                used.append("cumulus_permit_legal_context")
                result = await app.state.session.call_tool("cumulus_permit_legal_context", {"permit_id": number})
                answer = permit_report(_json_from_result(result), number, language)
                history.append({"role": "user", "content": message})
                history.append({"role": "assistant", "content": answer})
            else:
                # A small model follows the language more reliably when it is on the question itself.
                tag = "[Reply in English. Quote Estonian source text as written, then explain it in English.]" if language == "en" else "[Vasta eesti keeles.]"
                history.append({"role": "user", "content": f"{tag} {message}"})
                answer = await run_turn(
                    app.state.session,
                    history,
                    app.state.tools,
                    model=app.state.model,
                    ollama_url=app.state.ollama_url,
                    on_tool_call=lambda name, _args: used.append(name),
                )
        except RuntimeError as exc:
            del history[before:]
            return JSONResponse({"error": str(exc), "session_id": session_id}, status_code=502)
        except Exception as exc:
            del history[before:]
            return JSONResponse({"error": f"Chat failed ({type(exc).__name__}).", "session_id": session_id}, status_code=500)
    return JSONResponse({"session_id": session_id, "answer": answer, "tools_used": used})


async def reset_chat(request: Request) -> JSONResponse:
    body = await request.json()
    session_id = str(body.get("session_id") or "")
    request.app.state.conversations.pop(session_id, None)
    return JSONResponse({"ok": True})


async def list_knowledge(_request: Request) -> JSONResponse:
    documents = await asyncio.to_thread(lambda: list_documents(_open_upload_collection()))
    _, name = _collection_settings()
    return JSONResponse({"collection": name, "documents": documents})


def _form_text(form: Any, key: str) -> str:
    value = form.get(key, "")
    return value if isinstance(value, str) else ""


async def upload_knowledge(request: Request) -> JSONResponse:
    app = request.app
    form = await request.form(max_part_size=MAX_UPLOAD_BYTES + 1024 * 1024)
    kind = _form_text(form, "kind")
    if kind not in {KIND_ACT, KIND_RULING}:
        return JSONResponse({"error": "Choose Acts or Court rulings."}, status_code=400)
    files = [item for item in form.getlist("files") if hasattr(item, "read")]
    if not files:
        return JSONResponse({"error": "Choose at least one file."}, status_code=400)
    if len(files) > MAX_FILES_PER_UPLOAD:
        return JSONResponse({"error": f"Upload at most {MAX_FILES_PER_UPLOAD} files at a time."}, status_code=400)

    fields = {
        "act": _form_text(form, "act"),
        "title": _form_text(form, "title"),
        "effective_from": _form_text(form, "effective_from"),
        "effective_to": _form_text(form, "effective_to"),
        "decision_date": _form_text(form, "decision_date"),
        "case_number": _form_text(form, "case_number"),
    }
    try:
        embedder = await asyncio.to_thread(_get_embedder, app)
    except Exception as exc:
        return JSONResponse({"error": f"Embedding model could not load ({type(exc).__name__}). Check the model name and network."}, status_code=500)
    collection = await asyncio.to_thread(_open_upload_collection)
    archive_root = _upload_root()

    results = []
    for item in files:
        filename = getattr(item, "filename", None) or "upload"
        data = await item.read(MAX_UPLOAD_BYTES + 1)
        try:
            outcome = await asyncio.to_thread(
                index_document,
                collection,
                embedder,
                filename=filename,
                data=data,
                kind=kind,
                archive_root=archive_root,
                **fields,
            )
            results.append({"file": filename, "ok": True, **outcome})
        except DocumentError as exc:
            results.append({"file": filename, "ok": False, "error": str(exc)})
    return JSONResponse({"results": results})


def create_app() -> Starlette:
    return Starlette(
        routes=[
            Route("/", index),
            Route("/api/status", status),
            Route("/api/chat", chat, methods=["POST"]),
            Route("/api/chat/reset", reset_chat, methods=["POST"]),
            Route("/api/knowledge", list_knowledge),
            Route("/api/knowledge", upload_knowledge, methods=["POST"]),
        ],
        lifespan=lifespan,
    )


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Local UI for Qwen chat and the knowledge base.")
    parser.add_argument("--host", default=os.environ.get("REPO_INTELLIGENCE_UI_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("REPO_INTELLIGENCE_UI_PORT", str(DEFAULT_UI_PORT))),
    )
    args = parser.parse_args()
    print(f"Open http://{args.host}:{args.port} in your browser.", flush=True)
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
