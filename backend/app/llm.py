"""OpenAI-compatible client for the local inference server (LM Studio by default; llama.cpp server, Ollama
and vLLM speak the same API, so swapping providers is a config change). No cloud endpoint is ever defaulted."""
import json
import logging
import os
from collections.abc import Iterator

import httpx
import numpy as np

from .config import Settings

log = logging.getLogger("rag.llm")


class LLMUnavailable(Exception):
    pass


class LLMClient:
    def __init__(self, s: Settings):
        self.s = s
        headers = {"Authorization": f"Bearer {s.lm_api_token}"} if s.lm_api_token else {}
        self.http = httpx.Client(base_url=s.llm_base_url, headers=headers,
                                 timeout=httpx.Timeout(s.llm_timeout_s, connect=5.0))
        try:
            self.extra_body = json.loads(os.environ.get("LLM_EXTRA_BODY") or "{}")
        except ValueError:
            self.extra_body = {}

    def _post(self, path: str, body: dict) -> dict:
        try:
            r = self.http.post(path, json=body)
        except httpx.HTTPError as e:
            raise LLMUnavailable(f"cannot reach model server: {type(e).__name__}") from e
        if r.status_code != 200:
            raise LLMUnavailable(f"model server HTTP {r.status_code}: {r.text[:200]}")
        return r.json()

    def health(self) -> dict:
        """Reachable + whether each configured model is LOADED, not merely downloaded.
        LM Studio's native /api/v0/models reports per-model state; other OpenAI-compatible servers
        lack it (404), so fall back to /v1/models where "listed" is the best available signal."""
        try:
            r = self.http.get(self.http.base_url.copy_with(path="/api/v0/models"), timeout=5.0)
            native = r.status_code != 404
            if not native:
                r = self.http.get("/models", timeout=5.0)
            if r.status_code == 401:
                return {"ok": False, "error": "LM Studio rejected the API token (401)", "models": []}
            r.raise_for_status()
            models = {m["id"]: m for m in r.json().get("data", [])}

            def ready(mid: str) -> bool:
                return mid in models and (not native or models[mid].get("state") == "loaded")

            loaded = [{"id": m["id"], "type": m.get("type"), "quantization": m.get("quantization"),
                       "context": m.get("loaded_context_length")} for m in models.values()
                      if native and m.get("state") == "loaded"]
            return {"ok": True, "models": list(models), "loaded": loaded,
                    "llm_available": ready(self.s.llm_model), "embed_available": ready(self.s.embed_model),
                    "llm_loaded_context": models.get(self.s.llm_model, {}).get("loaded_context_length")}
        except httpx.HTTPError as e:
            return {"ok": False, "error": f"unreachable: {type(e).__name__}", "models": []}

    def embed(self, texts: list[str]) -> np.ndarray:
        out = []
        for i in range(0, len(texts), self.s.embed_batch):
            batch = texts[i:i + self.s.embed_batch]
            data = self._post("/embeddings", {"model": self.s.embed_model, "input": batch})["data"]
            data.sort(key=lambda d: d["index"])
            out.extend(d["embedding"] for d in data)
        mat = np.asarray(out, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        return mat / np.maximum(norms, 1e-12)

    def embed_query(self, q: str) -> np.ndarray:
        return self.embed([self.s.embed_query_instruction + q])[0]

    def chat_stream(self, messages: list[dict]) -> Iterator[tuple[str, str]]:
        """Yields ("content", text) and ("reasoning", text) deltas. Only content is ever shown/cited."""
        body = {"model": self.s.llm_model, "messages": messages, "stream": True,
                "temperature": self.s.llm_temperature, "max_tokens": self.s.llm_max_answer_tokens, **self.extra_body}
        try:
            with self.http.stream("POST", "/chat/completions", json=body) as r:
                if r.status_code != 200:
                    r.read()
                    raise LLMUnavailable(f"model server HTTP {r.status_code}: {r.text[:200]}")
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    try:
                        obj = json.loads(payload)
                    except ValueError:
                        continue
                    if "error" in obj:  # LM Studio reports some failures (e.g. context overflow) inside the stream
                        err = obj["error"]
                        raise LLMUnavailable(f"model error: {err.get('message', err) if isinstance(err, dict) else err}"[:300])
                    try:
                        delta = obj["choices"][0].get("delta", {})
                    except (KeyError, IndexError):
                        continue
                    if delta.get("reasoning_content"):
                        yield "reasoning", delta["reasoning_content"]
                    if delta.get("content"):
                        yield "content", delta["content"]
        except httpx.HTTPError as e:
            raise LLMUnavailable(f"generation failed: {type(e).__name__}") from e

