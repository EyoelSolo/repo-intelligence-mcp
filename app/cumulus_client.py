"""Client for the Cumulus permit MCP server (public Estonian felling-notice data).

The Cumulus server runs separately (see the eko-guard repository, mcp/). This module
calls its tools over the streamable HTTP endpoint and returns a result envelope.
It never raises: a server that cannot be reached is reported as "not checked",
never as an empty result.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

DEFAULT_CUMULUS_URL = "http://localhost:8787/mcp"
CALL_TIMEOUT_SECONDS = 60
MAX_RESULT_CHARS = 60_000
PERMIT_ID_PATTERN = re.compile(r"^[0-9A-Za-z_-]{4,30}$")
FELLING_TYPE_PATTERN = re.compile(r"^[A-Z]{2}$")
DAY_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def cumulus_url() -> str:
    return os.environ.get("CUMULUS_MCP_URL", "").strip() or DEFAULT_CUMULUS_URL


def cumulus_health_url() -> str:
    return cumulus_url().removesuffix("/mcp").rstrip("/") + "/healthz"


def _envelope_from_result(tool: str, result: Any) -> dict[str, Any]:
    texts = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            texts.append(text)
    body = "\n".join(texts).strip()
    # Some SDK versions return protocol errors as plain text rather than isError.
    failed = bool(getattr(result, "isError", False)) or body.startswith("MCP error")
    envelope: dict[str, Any] = {
        "source": "cumulus",
        "tool": tool,
        "status": "error" if failed else "ok",
    }
    if len(body) > MAX_RESULT_CHARS:
        envelope["truncated"] = True
        envelope["text"] = body[:MAX_RESULT_CHARS]
        return envelope
    try:
        envelope["data"] = json.loads(body) if body else None
    except ValueError:
        envelope["text"] = body
    return envelope


async def call_cumulus(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Call one Cumulus tool and return ``{source, tool, status, data|text}``."""
    url = cumulus_url()
    clean = {key: value for key, value in arguments.items() if value is not None}
    try:
        async with streamable_http_client(url) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await asyncio.wait_for(session.call_tool(tool, clean), CALL_TIMEOUT_SECONDS)
    except Exception as exc:
        return {
            "source": "cumulus",
            "tool": tool,
            "status": "not checked",
            "error": f"Cumulus MCP not reached at {url} ({type(exc).__name__}). Start it, or set CUMULUS_MCP_URL.",
        }
    return _envelope_from_result(tool, result)
