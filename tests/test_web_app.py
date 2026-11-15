import io

import pytest
from starlette.testclient import TestClient

from tests.test_documents import StubEmbedder


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("REPO_INTELLIGENCE_CHROMA_PATH", str(tmp_path / "db"))
    monkeypatch.setenv("REPO_INTELLIGENCE_CHROMA_COLLECTION", "web_test")
    monkeypatch.setenv("REPO_INTELLIGENCE_UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.setenv("CUMULUS_MCP_URL", "http://127.0.0.1:9/mcp")
    from app.web.app import create_app

    app = create_app()
    with TestClient(app) as test_client:
        app.state.embedder = StubEmbedder()
        yield test_client


def test_status_and_page(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Knowledge base" in page.text
    status = client.get("/api/status").json()
    assert status["mcp_tools"] >= 20
    assert status["ollama"] == "not reached"
    assert status["cumulus"] == "not reached"


def test_chat_rejects_empty_and_reports_ollama_down(client):
    assert client.post("/api/chat", json={"message": "   "}).status_code == 400
    response = client.post("/api/chat", json={"message": "Hello"})
    assert response.status_code == 502
    assert "Ollama" in response.json()["error"]


def test_upload_act_then_list(client):
    act = "§ 1. Üldsätted\nSeadus reguleerib metsa majandamist ja metsaressursi kasutamist.".encode()
    response = client.post(
        "/api/knowledge",
        data={"kind": "act", "act": "Metsaseadus", "effective_from": "2026-07-01", "effective_to": "2032-12-31"},
        files={"files": ("metsaseadus.txt", io.BytesIO(act), "text/plain")},
    )
    body = response.json()
    assert response.status_code == 200
    assert body["results"][0]["ok"] is True
    assert body["results"][0]["chunks"] == 1

    listing = client.get("/api/knowledge").json()
    assert listing["documents"][0]["act"] == "Metsaseadus"
    assert listing["documents"][0]["effective_to"] == "2032-12-31"


def test_upload_rejects_bad_kind_and_missing_files(client):
    bad_kind = client.post("/api/knowledge", data={"kind": "law", "act": "X"},
                           files={"files": ("a.txt", io.BytesIO(b"text"), "text/plain")})
    assert bad_kind.status_code == 400
    no_files = client.post("/api/knowledge", data={"kind": "act", "act": "X"})
    assert no_files.status_code == 400
