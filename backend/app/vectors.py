"""In-memory FAISS index derived from SQLite. Rebuilt at startup, updated only after a successful commit,
so it can never reference chunks that do not exist in the database."""
import threading

import faiss
import numpy as np


class VectorIndex:
    def __init__(self):
        self.lock = threading.Lock()
        self.index = None
        self.dim = None

    def rebuild(self, ids: np.ndarray, mat) -> None:
        with self.lock:
            self.index, self.dim = None, None
            if mat is not None and len(ids):
                self._ensure(mat.shape[1])
                self.index.add_with_ids(np.ascontiguousarray(mat, dtype=np.float32), ids)

    def _ensure(self, dim: int) -> None:
        if self.index is None:
            # ponytail: exact flat search, fine to ~200k chunks; switch to IVF/HNSW beyond that
            self.index = faiss.IndexIDMap2(faiss.IndexFlatIP(dim))
            self.dim = dim

    def update(self, remove_ids: list[int], add_ids: list[int], add_vecs) -> None:
        with self.lock:
            if self.index is not None and remove_ids:
                self.index.remove_ids(np.asarray(remove_ids, dtype=np.int64))
            if add_ids:
                self._ensure(add_vecs.shape[1])
                self.index.add_with_ids(np.ascontiguousarray(add_vecs, dtype=np.float32), np.asarray(add_ids, dtype=np.int64))

    def search(self, q: np.ndarray, k: int) -> list[tuple[int, float]]:
        with self.lock:
            if self.index is None or self.index.ntotal == 0 or q.shape[-1] != self.dim:
                return []
            scores, ids = self.index.search(q.reshape(1, -1).astype(np.float32), min(k, self.index.ntotal))
        return [(int(i), float(s)) for i, s in zip(ids[0], scores[0]) if i != -1]

    @property
    def size(self) -> int:
        return 0 if self.index is None else self.index.ntotal
