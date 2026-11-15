import asyncio
import json
from types import SimpleNamespace

from app.cumulus_client import _envelope_from_result, call_cumulus


def test_unreachable_cumulus_is_not_checked_not_empty(monkeypatch):
    monkeypatch.setenv("CUMULUS_MCP_URL", "http://127.0.0.1:9/mcp")
    result = asyncio.run(call_cumulus("get_permit", {"permit_id": "50000436647"}))
    assert result["status"] == "not checked"
    assert "not reached" in result["error"]
    assert "data" not in result


def test_envelope_parses_json_text_and_errors():
    payload = {"id": "50000436647", "type": "LR"}
    block = SimpleNamespace(text=json.dumps(payload))
    ok = _envelope_from_result("get_permit", SimpleNamespace(content=[block], isError=False))
    assert ok["status"] == "ok" and ok["data"] == payload

    failed = _envelope_from_result("get_permit", SimpleNamespace(content=[SimpleNamespace(text="No notice")], isError=True))
    assert failed["status"] == "error"
    assert failed["text"] == "No notice"


def test_long_results_are_truncated():
    block = SimpleNamespace(text="x" * 70_000)
    envelope = _envelope_from_result("scan_recent_notices", SimpleNamespace(content=[block], isError=False))
    assert envelope["truncated"] is True
    assert len(envelope["text"]) == 60_000
