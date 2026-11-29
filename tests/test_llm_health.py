import httpx

from app.config import Settings
from app.llm import LLMClient

V0 = {"data": [
    {"id": "chat-m", "state": "loaded", "loaded_context_length": 4096},
    {"id": "embed-m", "state": "not-loaded"},
]}


def client(handler):
    c = LLMClient(Settings(llm_base_url="http://lm:1234/v1", llm_model="chat-m", embed_model="embed-m", lm_api_token=""))
    c.http = httpx.Client(base_url="http://lm:1234/v1", transport=httpx.MockTransport(handler))
    return c


def test_downloaded_but_not_loaded_model_is_unavailable():
    h = client(lambda req: httpx.Response(200, json=V0) if req.url.path == "/api/v0/models" else httpx.Response(500)).health()
    assert h["ok"] and h["llm_available"] and not h["embed_available"]
    assert h["llm_loaded_context"] == 4096


def test_non_lmstudio_server_falls_back_to_listing():
    def handler(req):
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "chat-m"}, {"id": "embed-m"}]})
        return httpx.Response(404)
    h = client(handler).health()
    assert h["llm_available"] and h["embed_available"] and h["llm_loaded_context"] is None


def test_bad_token():
    h = client(lambda req: httpx.Response(401)).health()
    assert not h["ok"] and "401" in h["error"]
