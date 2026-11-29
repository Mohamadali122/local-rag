import os
import tempfile

os.environ["RAG_DATA_DIR"] = tempfile.mkdtemp()
os.environ["RAG_SOURCES_DIR"] = tempfile.mkdtemp()

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)  # lifespan (scanner thread) intentionally not started


def test_post_without_custom_header_is_rejected():
    assert client.post("/api/scan").status_code == 403
    assert client.post("/api/chat", json={"question": "x"}).status_code == 403


def test_foreign_host_header_rejected():
    assert client.get("/api/roots", headers={"host": "evil.example.com"}).status_code == 400


def test_security_headers_and_no_openapi():
    r = client.get("/api/roots")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert client.get("/openapi.json").status_code == 404 or "openapi" not in client.get("/openapi.json").text


def test_static_ui_served_without_external_assets():
    html = client.get("/").text
    assert "<script src=\"/app.js\">" in html
    assert "http://" not in html and "https://" not in html
    assert client.get("/app.js").headers["cache-control"] == "no-cache"
