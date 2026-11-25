import json
from types import SimpleNamespace

from app import qwen_loop


def _result(text, is_error=False):
    return SimpleNamespace(content=[SimpleNamespace(text=text)], isError=is_error)


def test_tool_output_is_plain_json_without_internal_fields():
    payload = {"permit": {"permitId": "50000436647", "approvedAtMs": 1, "workCode": "AR", "licence": "x", "score": 0.2}}
    text = qwen_loop._mcp_result_text(_result(json.dumps(payload)))
    data = json.loads(text)
    assert data == {"permit": {"permitId": "50000436647"}}
    assert '\\"' not in text  # no escaped quotes from an envelope


def test_long_tool_output_is_cut():
    text = qwen_loop._mcp_result_text(_result(json.dumps({"x": "a" * 50_000})))
    assert len(text) <= qwen_loop.MAX_TOOL_CHARS + 60
    assert "cut to keep" in text


def test_timeout_is_reported_as_timeout(monkeypatch):
    import socket
    from urllib.error import URLError

    def boom(*args, **kwargs):
        raise socket.timeout("timed out")

    monkeypatch.setattr(qwen_loop, "urlopen", boom)
    try:
        qwen_loop._ollama_chat("http://localhost:11434", "m", [], [])
    except RuntimeError as exc:
        assert "did not finish" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")


def test_refused_connection_is_reported_as_unreachable(monkeypatch):
    from urllib.error import URLError

    def refuse(*args, **kwargs):
        raise URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr(qwen_loop, "urlopen", refuse)
    try:
        qwen_loop._ollama_chat("http://localhost:11434", "m", [], [])
    except RuntimeError as exc:
        assert "Could not reach Ollama" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")
