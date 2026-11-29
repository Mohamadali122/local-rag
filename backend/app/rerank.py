"""mLateOn late-interaction reranker (LightOn, Apache-2.0) on CPU with ONNX Runtime. No torch, no network.

Model contract (export_onnx.py in the model repo): input_ids / attention_mask int64 [batch, seq] with the
[Q]/[D] prefix token inserted right after <bos>; output float32 [batch, seq, 128], L2-normalised per token,
padding positions NOT zeroed (masked here). Score = ColBERT MaxSim (sum over query tokens of the best
matching document token), divided by the query token count so it reads 0..1 like a cosine.

Document token vectors are computed once per chunk by a background pass (backfill) and stored in SQLite as int8
(unit vectors x127). A query then costs one short query encode (~15 ms) + MaxSim over the candidates. Candidates whose
vectors are not stored yet are encoded on the fly. Stored vectors are tied to a key (model file hash + token limit);
a different key clears them and the backfill starts over."""
import hashlib
import json
import logging
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("rag.rerank")


class RerankUnavailable(Exception):
    pass


class MLateOnReranker:
    MAX_ON_THE_FLY = 4  # candidates without stored vectors encoded per query (~0.4 s each on 2 CPUs); more => skip
    def __init__(self, model_dir: Path, model_file: str = "model_int8.onnx", doc_tokens: int = 1024,
                 threads: int = 2, store=None):
        self.model_dir, self.model_file, self.store = Path(model_dir), model_file, store
        self.doc_tokens, self.threads = doc_tokens, threads
        self.state = {"name": "mlateon", "status": "not loaded", "error": None, "load_s": None, "model_file": model_file}
        self._lock = threading.Lock()
        self.sess = self.tok = self.cfg = None

    def load(self) -> None:
        """Idempotent. A failed load is not retried per query (restart the app after fixing the files)."""
        with self._lock:
            if self.sess is not None:
                return
            if self.state["status"] == "error":
                raise RerankUnavailable(self.state["error"])
            t0 = time.time()
            try:
                import onnxruntime as ort
                from tokenizers import Tokenizer

                ort.disable_telemetry_events()  # offline app: no usage telemetry, even if a route existed

                self.cfg = json.loads((self.model_dir / "onnx_config.json").read_text(encoding="utf-8"))
                if self.cfg.get("model_type") != "ColBERT" or self.cfg.get("do_query_expansion"):
                    raise ValueError("unexpected onnx_config.json (not a ColBERT export without query expansion)")
                tok = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
                tok.no_padding()
                opts = ort.SessionOptions()
                opts.intra_op_num_threads, opts.inter_op_num_threads = self.threads, 1
                self.sess = ort.InferenceSession(str(self.model_dir / self.model_file), opts,
                                                 providers=["CPUExecutionProvider"])
                self.tok = tok
                if self.store is not None:
                    self._sync_store()
            except Exception as e:
                self.sess = None
                self.state.update(status="error", error=f"{type(e).__name__}: {e}"[:300])
                log.warning("reranker load failed: %s", self.state["error"])
                raise RerankUnavailable(self.state["error"]) from e
            self.state.update(status="loaded", load_s=round(time.time() - t0, 2))
            log.info("reranker loaded in %.1fs", time.time() - t0)

    def _sync_store(self) -> None:
        h = hashlib.sha256()
        with open(self.model_dir / self.model_file, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        key = f"{self.model_file}|{h.hexdigest()[:16]}|doc_tokens={self.doc_tokens}|{self.cfg['document_prefix_id']}"
        if self.store.get_meta("late_model") != key:
            log.info("reranker model/settings changed: clearing stored token vectors")
            self.store.clear_late()
            self.store.set_meta("late_model", key)

    @staticmethod
    def pack(v: np.ndarray) -> bytes:
        return np.clip(np.rint(v * 127), -127, 127).astype(np.int8).tobytes()

    @staticmethod
    def unpack(b: bytes, dim: int) -> np.ndarray:
        return np.frombuffer(b, dtype=np.int8).reshape(-1, dim).astype(np.float32) / 127.0

    @staticmethod
    def doc_text(heading: str | None, text: str) -> str:
        return f"{heading}\n{text}" if heading else text

    def backfill(self, should_stop, batch: int = 16) -> int:
        """Encode chunks that have no stored vectors, a batch at a time, until done or should_stop()."""
        try:
            self.load()
        except RerankUnavailable:
            return 0
        done, t0 = 0, time.time()
        while not should_stop():
            rows = self.store.late_missing(batch)
            if not rows:
                break
            try:
                embs = self.encode([self.doc_text(r["heading"], r["text"]) for r in rows], is_query=False)
            except Exception:
                log.exception("backfill batch failed; will retry next cycle")
                break
            self.store.put_late([(r["id"], self.pack(e)) for r, e in zip(rows, embs)])
            done += len(rows)
        if done:
            log.info("reranker backfill: %d chunks in %.0fs", done, time.time() - t0)
        return done

    def warm(self) -> None:
        """Load + one tiny inference at startup so the first real query is not the slow one."""
        try:
            self.load()
            self.encode(["warm up"], is_query=True)
        except RerankUnavailable:
            pass

    def ids(self, text: str, is_query: bool) -> list[int]:
        """PyLate tokenisation: truncate to max_len - 1, then insert the prefix id after <bos>."""
        c = self.cfg
        max_len = c["query_length"] if is_query else min(c["document_length"], self.doc_tokens)
        self.tok.enable_truncation(max_length=max_len - 1)
        ids = self.tok.encode(text).ids
        return ids[:1] + [c["query_prefix_id"] if is_query else c["document_prefix_id"]] + ids[1:]

    def encode(self, texts: list[str], is_query: bool) -> list[np.ndarray]:
        """One sequence per inference, never padded batches: the int8 model quantizes activations dynamically over
        the whole input tensor, so batching made a chunk's vectors depend on its batch neighbours (measured up to
        0.17 per component). Unbatched, a text always gets the same vectors; costs ~2.7x CPU at index time."""
        self.load()
        with self._lock:  # tokenizer truncation setting is shared state
            seqs = [self.ids(t, is_query) for t in texts]
        out = []
        for s in seqs:
            ids = np.asarray([s], dtype=np.int64)
            out.append(self.sess.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0])
        return out

    @staticmethod
    def maxsim(q: np.ndarray, d: np.ndarray) -> float:
        return float((q @ d.T).max(axis=1).sum() / len(q))

    def rerank(self, query: str, hits: list) -> list:
        """Sets hit.rerank_score and returns hits best-first. Raises RerankUnavailable on any failure."""
        try:
            q = self.encode([query], is_query=True)[0]
            stored = self.store.late([h.chunk_id for h in hits]) if self.store is not None else {}
            dim = self.cfg["embedding_dim"]
            docs = {h.chunk_id: self.unpack(stored[h.chunk_id], dim) for h in hits if h.chunk_id in stored}
            todo = [h for h in hits if h.chunk_id not in docs]  # not backfilled yet: encode now, do not store
            if len(todo) > self.MAX_ON_THE_FLY:  # first backfill still running: don't make every question slow
                p = self.store.late_progress()
                raise RerankUnavailable(f"still preparing: {p['done']}/{p['total']} chunks ready")
            if todo:
                docs.update(zip([h.chunk_id for h in todo],
                                self.encode([self.doc_text(h.heading, h.text) for h in todo], is_query=False)))
        except RerankUnavailable:
            raise
        except Exception as e:  # inference error: caller keeps the fused order
            raise RerankUnavailable(f"inference failed: {type(e).__name__}") from e
        for h in hits:
            h.rerank_score = self.maxsim(q, docs[h.chunk_id])
        return sorted(hits, key=lambda h: h.rerank_score, reverse=True)
