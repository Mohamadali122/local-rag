"""P4: runtime settings (tuning knobs only, validated, persisted) and the container-side metrics endpoint."""
from test_api_security import client  # same app instance and temp data dir

import app.main as m
from app.config import KNOBS, settings, validate_knobs

H = {"X-RAG-Client": "1"}


def test_settings_lists_only_tuning_knobs():
    s = client.get("/api/settings").json()
    assert set(s) == set(KNOBS)
    assert not {"llm_base_url", "llm_model", "embed_model", "sources_dir", "max_file_mb", "lm_api_token"} & set(s)


def test_put_applies_to_components_and_reset_restores_env():
    r = client.put("/api/settings", json={"top_k": 5, "rerank_enabled": False}, headers=H)
    assert r.status_code == 200 and r.json()["top_k"]["value"] == 5 and r.json()["top_k"]["overridden"]
    assert m.S.top_k == 5 and m.retriever.s.top_k == 5 and m.llm.s.top_k == 5 and m.retriever.s.rerank_enabled is False
    r = client.put("/api/settings", json={"top_k": None, "rerank_enabled": None}, headers=H)
    assert r.json()["top_k"]["value"] == settings.top_k and not r.json()["top_k"]["overridden"]
    assert m.retriever.s.top_k == settings.top_k


def test_invalid_values_rejected_and_not_stored():
    for body in ({"top_k": 0}, {"top_k": 2.5}, {"rerank_enabled": "yes"}, {"llm_base_url": "http://evil"},
                 {"llm_max_answer_tokens": settings.llm_context_tokens}, {"llm_temperature": True}):
        assert client.put("/api/settings", json=body, headers=H).status_code == 422, body
    assert not any(v["overridden"] for v in client.get("/api/settings").json().values())


def test_put_requires_csrf_header():
    assert client.put("/api/settings", json={"top_k": 3}).status_code == 403


def test_validate_rejects_unknown_key():
    try:
        validate_knobs({"sources_dir": "/"}, settings)
        raise AssertionError("expected ValueError")
    except ValueError as e:
        assert "not a runtime setting" in str(e)


def test_metrics_shape_and_no_query_text():
    client.get("/api/search", params={"q": "secret-marker-query", "mode": "keyword"})
    r = client.get("/api/metrics")
    assert r.status_code == 200
    d = r.json()
    assert {"container", "storage", "index", "reranker", "scan", "latency", "model_server"} <= set(d)
    assert d["latency"]["search"]["n"] >= 1 and "secret-marker-query" not in r.text
