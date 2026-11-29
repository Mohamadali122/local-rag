"""Hybrid retrieval: SQLite FTS5 (exact/keyword) + FAISS dense, fused with Reciprocal Rank Fusion.
A reranker is optional: any object with rerank(query, hits) -> hits (best first, rerank_score set).
None = disabled. A failing reranker never fails the search: the fused order is kept and a warning returned."""
import logging
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .llm import LLMUnavailable
from .textnorm import tokens

log = logging.getLogger("rag.retrieval")
RRF_K = 60


@dataclass
class Hit:
    chunk_id: int
    doc_id: int
    root: str
    rel_path: str
    text: str
    page: int | None
    heading: str | None
    line_start: int | None
    line_end: int | None
    method: str
    chunk_hash: str
    doc_sha: str
    score: float = 0.0
    keyword_rank: int | None = None
    dense_score: float | None = None
    rerank_score: float | None = None
    stable_id: str = field(default="")

    def location(self) -> str:
        bits = [f"{self.root}/{self.rel_path}"]
        if self.page:
            bits.append(f"{'slide' if self.method == 'pptx' else 'page'} {self.page}")
        if self.line_start:
            bits.append(f"{'rows' if self.method == 'xlsx' else 'lines'} {self.line_start}-{self.line_end}")
        if self.method in ("pdf-ocr", "image-ocr"):
            bits.append("text read by OCR")
        if self.heading:
            bits.append(f"section: {self.heading}")
        return ", ".join(bits)


def fts_query(q: str) -> str | None:
    seen, out = set(), []
    for t in tokens(q):
        if t not in seen:
            seen.add(t)
            out.append('"' + t.replace('"', '') + '"')
    return " OR ".join(out[:32]) or None


class Retriever:
    def __init__(self, s, store, vectors, llm, reranker=None):
        self.s, self.store, self.vectors, self.llm, self.reranker = s, store, vectors, llm, reranker

    def search(self, q: str, mode: str = "hybrid", k: int | None = None, root: str | None = None,
               ext: str | None = None, rerank: bool = True) -> tuple[list[Hit], list[str]]:
        k = k or self.s.top_k
        n = self.s.candidates
        warnings: list[str] = []
        kw, dense = [], []
        if mode in ("hybrid", "keyword"):
            m = fts_query(q)
            kw = self.store.fts(m, n) if m else []
        if mode in ("hybrid", "semantic"):
            try:
                dense = self.vectors.search(self.llm.embed_query(q), n)
            except LLMUnavailable as e:
                warnings.append(f"semantic search unavailable ({e}); keyword results only")

        fused: dict[int, float] = {}
        for rank, (cid, _) in enumerate(kw):
            fused[cid] = fused.get(cid, 0) + 1 / (RRF_K + rank + 1)
        for rank, (cid, _) in enumerate(dense):
            fused[cid] = fused.get(cid, 0) + 1 / (RRF_K + rank + 1)
        kw_rank = {cid: i + 1 for i, (cid, _) in enumerate(kw)}
        dense_score = dict(dense)

        rows = self.store.chunks_with_docs(list(fused))
        hits, seen_hash = [], set()
        for cid in sorted(fused, key=fused.get, reverse=True):
            r = rows.get(cid)
            if r is None:
                continue
            if root and r["root"] != root:
                continue
            if ext and PurePosixPath(r["rel_path"]).suffix.lower() != ext.lower():
                continue
            if r["chunk_hash"] in seen_hash:  # identical text in duplicate files
                continue
            seen_hash.add(r["chunk_hash"])
            hits.append(Hit(
                chunk_id=cid, doc_id=r["doc_id"], root=r["root"], rel_path=r["rel_path"], text=r["text"],
                page=r["page"], heading=r["heading"], line_start=r["line_start"], line_end=r["line_end"],
                method=r["method"], chunk_hash=r["chunk_hash"], doc_sha=r["sha256"], score=fused[cid],
                keyword_rank=kw_rank.get(cid), dense_score=dense_score.get(cid),
                stable_id=f"{r['sha256'][:16]}:{r['ord']}",
            ))
        if rerank and self.s.rerank_enabled and self.reranker is not None and hits:
            try:
                n = self.s.rerank_candidates  # bounds CPU cost whatever k is; the tail keeps fused order
                hits = self.reranker.rerank(q, hits[:n]) + hits[n:]
            except Exception as e:
                log.warning("rerank skipped: %s", e)
                warnings.append(f"reranker unavailable ({e}); fused order kept")
        return hits[:k], warnings

    def has_evidence(self, hits: list[Hit]) -> bool:
        return any(h.keyword_rank is not None or (h.dense_score or 0) >= self.s.min_dense_score for h in hits)
