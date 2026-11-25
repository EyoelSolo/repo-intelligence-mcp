"""Client for the Cumulus permit MCP server (public Estonian felling-notice data).

The Cumulus server runs separately (see the eko-guard repository, mcp/). This module
calls its tools over the streamable HTTP endpoint and returns a result envelope.
It never raises: a server that cannot be reached is reported as "not checked",
never as an empty result.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

DEFAULT_CUMULUS_URL = "https://cumulus-mcp.fly.dev/mcp"  # hosted Cumulus MCP (eko-guard, mcp/)
CALL_TIMEOUT_SECONDS = 60
CALL_ATTEMPTS = 2
RETRY_PAUSE_SECONDS = 4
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


def _describe(exc: BaseException) -> str:
    """Name the innermost error; SDK task groups wrap the real cause in an ExceptionGroup."""
    leaves = getattr(exc, "exceptions", None)
    while leaves:
        exc = leaves[0]
        leaves = getattr(exc, "exceptions", None)
    message = str(exc).strip()
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


async def _call_once(url: str, tool: str, clean: dict[str, Any]) -> Any:
    async with streamable_http_client(url) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await asyncio.wait_for(session.call_tool(tool, clean), CALL_TIMEOUT_SECONDS)


async def call_cumulus(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Call one Cumulus tool and return ``{source, tool, status, data|text}``.

    The hosted server sleeps when idle, so one retry is made after a short pause.
    """
    url = cumulus_url()
    clean = {key: value for key, value in arguments.items() if value is not None}
    last_error = ""
    for attempt in range(CALL_ATTEMPTS):
        try:
            result = await _call_once(url, tool, clean)
            return _envelope_from_result(tool, result)
        except Exception as exc:
            last_error = _describe(exc)
            if attempt + 1 < CALL_ATTEMPTS:
                await asyncio.sleep(RETRY_PAUSE_SECONDS)
    return {
        "source": "cumulus",
        "tool": tool,
        "status": "not checked",
        "error": f"Cumulus MCP not reached at {url} after {CALL_ATTEMPTS} tries ({last_error}). Check the server is running, or set CUMULUS_MCP_URL.",
    }


# ---- filter arguments for the Cumulus search and scan tools ----

FELLING_TYPES = ("LR", "HR", "AR", "UR")  # clear-felling, thinning, shelterwood, renewal
LAT_RANGE = (57.4, 59.8)
LON_RANGE = (21.7, 28.3)
SEARCH_RADIUS_RANGE = (100, 12_000)
SCAN_RADIUS_RANGE = (500, 12_000)


def _clean(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def _check_location(lat: float | None, lon: float | None) -> str | None:
    if (lat is None) != (lon is None):
        return "Give both lat and lon, or neither."
    if lat is None:
        return None
    if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
        return "Coordinates must be in Estonia (lat 57.4 to 59.8, lon 21.7 to 28.3)."
    return None


def _check_days(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    try:
        if DAY_PATTERN.fullmatch(value):
            datetime.date.fromisoformat(value)
            return None
    except ValueError:
        pass
    return f"{label} must be a real date written YYYY-MM-DD."


def _felling_types(values: list[str] | None) -> tuple[list[str] | None, str | None]:
    if not values:
        return None, None
    cleaned = [str(v).strip().upper() for v in values if str(v).strip()]
    if len(cleaned) > 6 or any(v not in FELLING_TYPES for v in cleaned):
        return None, "Felling types are LR (clear-felling), HR (thinning), AR (shelterwood) or UR (renewal)."
    return cleaned or None, None


def _size_check(min_ha: float | None, max_ha: float | None) -> str | None:
    if min_ha is not None and min_ha < 0 or max_ha is not None and max_ha < 0:
        return "Area limits cannot be negative."
    if min_ha is not None and max_ha is not None and min_ha > max_ha:
        return "min_area_ha is larger than max_area_ha."
    return None


def build_search_args(
    *,
    area_name: str | None = None,
    place_name: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    radius_m: int = 1000,
    date_from: str | None = None,
    date_to: str | None = None,
    felling_types: list[str] | None = None,
    min_area_ha: float | None = None,
    max_area_ha: float | None = None,
    include_archive: bool = True,
    sort: str = "area",
    limit: int = 30,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate search filters and return (arguments, None) or (None, error message)."""
    area = _clean(area_name)
    place = _clean(place_name)
    if area and not 3 <= len(area) <= 120:
        return None, "area_name must be 3 to 120 characters."
    if place and not 2 <= len(place) <= 120:
        return None, "place_name must be 2 to 120 characters."
    if (error := _check_location(lat, lon)):
        return None, error
    date_from, date_to = _clean(date_from), _clean(date_to)
    if (error := _check_days(date_from, "date_from") or _check_days(date_to, "date_to")):
        return None, error
    types, error = _felling_types(felling_types)
    if error:
        return None, error
    if (error := _size_check(min_area_ha, max_area_ha)):
        return None, error
    if sort not in ("area", "date"):
        return None, "sort must be 'area' (largest first) or 'date' (newest first)."
    has_place = bool(area or place or lat is not None)
    if not (has_place or date_from or date_to or types):
        return None, "Give a place, an area, coordinates, a date range or a felling type."
    args = {
        "area_name": area,
        "place_name": place,
        "lat": lat,
        "lon": lon,
        "radius_m": max(SEARCH_RADIUS_RANGE[0], min(int(radius_m), SEARCH_RADIUS_RANGE[1])) if lat is not None else None,
        "date_from": date_from,
        "date_to": date_to,
        "felling_types": types,
        "min_area_ha": min_area_ha,
        "max_area_ha": max_area_ha,
        "include_archive": bool(include_archive),
        "sort": sort,
        "limit": max(1, min(int(limit), 100)),
    }
    return args, None


def build_scan_args(
    *,
    area_name: str | None = None,
    place_name: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    radius_m: int = 8000,
    days: int = 30,
    deep_assess: int = 4,
    felling_types: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate scan filters and return (arguments, None) or (None, error message)."""
    area = _clean(area_name)
    place = _clean(place_name)
    if area and not 3 <= len(area) <= 120:
        return None, "area_name must be 3 to 120 characters."
    if place and not 2 <= len(place) <= 120:
        return None, "place_name must be 2 to 120 characters."
    if (error := _check_location(lat, lon)):
        return None, error
    if not (area or place or lat is not None):
        return None, "Give an area, a village or parish, or coordinates to scan."
    types, error = _felling_types(felling_types)
    if error:
        return None, error
    args = {
        "area_name": area,
        "place_name": place,
        "lat": lat,
        "lon": lon,
        "radius_m": max(SCAN_RADIUS_RANGE[0], min(int(radius_m), SCAN_RADIUS_RANGE[1])) if lat is not None else None,
        "days": max(1, min(int(days), 180)),
        "deep_assess": max(0, min(int(deep_assess), 8)),
        "felling_types": types,
    }
    return args, None
