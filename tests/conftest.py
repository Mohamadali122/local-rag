import hashlib
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("RAG_DATA_DIR", "/tmp/ragdata-test")


class FakeLLM:
    """Deterministic bag-of-words embedder + scripted chat. No network."""
    dim = 256

    def __init__(self, reply="Answer [S1]."):
        self.reply = reply
        self.calls = []
        self.fail_embed_after = None
        self.embed_calls = 0

    def _vec(self, text):
        from app.textnorm import tokens
        v = np.zeros(self.dim, np.float32)
        for t in tokens(text):
            v[int(hashlib.md5(t.encode()).hexdigest(), 16) % self.dim] += 1
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed(self, texts):
        from app.llm import LLMUnavailable
        self.embed_calls += 1
        if self.fail_embed_after is not None and self.embed_calls > self.fail_embed_after:
            raise LLMUnavailable("simulated outage")
        return np.vstack([self._vec(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)

    def embed_query(self, q):
        return self._vec(q)

    def chat_stream(self, messages):
        self.calls.append(messages)
        for part in self.reply.split(" "):
            yield "content", part + " "


@pytest.fixture
def env(tmp_path):
    from app.config import Settings
    from app.indexer import Indexer
    from app.retrieval import Retriever
    from app.store import Store
    from app.vectors import VectorIndex

    src = tmp_path / "sources"
    (src / "docs").mkdir(parents=True)
    s = Settings(data_dir=tmp_path / "data", sources_dir=src, chunk_tokens=120, chunk_overlap=20,
                 max_file_mb=1, parse_timeout_s=10, min_dense_score=0.2, lm_api_token="")
    store = Store(s.data_dir / "t.sqlite3")
    vec = VectorIndex()
    llm = FakeLLM()
    idx = Indexer(s, store, vec, llm.embed)
    ret = Retriever(s, store, vec, llm)

    class E:
        pass
    e = E()
    e.s, e.store, e.vec, e.llm, e.idx, e.ret, e.root = s, store, vec, llm, idx, ret, src / "docs"
    return e


def make_pdf(pages: list[str]) -> bytes:
    """Minimal valid PDF with one Helvetica text line per page."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream.decode()}\nendstream")
        content_id = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R /Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out
