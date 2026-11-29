"""SQLite is the single source of truth: documents, chunks, FTS5 index and embeddings (float32 BLOBs).
Every document update is one transaction, so an interrupted run leaves either the old or the new version."""
import sqlite3
import threading
import time
from pathlib import Path

import numpy as np

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents(
    id INTEGER PRIMARY KEY,
    root TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL,             -- ok | error | empty
    error TEXT,
    parser TEXT,
    pipeline TEXT,                    -- pipeline+embedding version; mismatch => reindex
    n_chunks INTEGER NOT NULL DEFAULT 0,
    indexed_at REAL,
    UNIQUE(root, rel_path)
);
CREATE INDEX IF NOT EXISTS documents_sha ON documents(sha256);
CREATE TABLE IF NOT EXISTS chunks(
    id INTEGER PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL,
    chunk_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    page INTEGER,
    heading TEXT,
    line_start INTEGER,
    line_end INTEGER,
    method TEXT NOT NULL,             -- text | pdf-text | (ocr later)
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id);
-- Fingerprint of the file version that failed, so it is not re-parsed every scan until it changes.
CREATE TABLE IF NOT EXISTS failures(
    root TEXT NOT NULL, rel_path TEXT NOT NULL, size INTEGER NOT NULL, mtime REAL NOT NULL, pipeline TEXT NOT NULL,
    PRIMARY KEY(root, rel_path)
);
-- Optional per-root scope chosen in the UI. No rows for a root = index the whole root.
CREATE TABLE IF NOT EXISTS selections(root TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY(root, path));
-- mLateOn token vectors per chunk (int8, unit vectors x127, [n_tokens, 128]). Derived data: filled by a background
-- pass, cleared when the reranker model/settings change, deleted with its chunk.
CREATE TABLE IF NOT EXISTS late_vectors(
    chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    vecs BLOB NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    norm, path, tokenize='unicode61 remove_diacritics 2'
);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()  # ponytail: one lock for all access; fine for a single-user app
        with self.lock:
            self.db.executescript(SCHEMA)

    def _q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def _tx(self, fn):
        with self.lock:
            cur = self.db.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                out = fn(cur)
                cur.execute("COMMIT")
                return out
            except BaseException:
                cur.execute("ROLLBACK")
                raise

    # --- meta ---
    def get_meta(self, key: str) -> str | None:
        rows = self._q("SELECT value FROM meta WHERE key=?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str) -> None:
        self._q("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    # --- selections (what to index inside each root) ---
    def selections(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for r in self._q("SELECT root, path FROM selections ORDER BY root, path"):
            out.setdefault(r["root"], []).append(r["path"])
        return out

    def set_selections(self, root: str, paths: list[str]) -> None:
        def tx(cur):
            cur.execute("DELETE FROM selections WHERE root=?", (root,))
            cur.executemany("INSERT INTO selections(root, path) VALUES(?, ?)", [(root, p) for p in paths])
        self._tx(tx)

    # --- documents ---
    def documents(self, root: str | None = None) -> list[sqlite3.Row]:
        if root:
            return self._q("SELECT * FROM documents WHERE root=? ORDER BY rel_path", (root,))
        return self._q("SELECT * FROM documents ORDER BY root, rel_path")

    def doc(self, doc_id: int) -> sqlite3.Row | None:
        rows = self._q("SELECT * FROM documents WHERE id=?", (doc_id,))
        return rows[0] if rows else None

    def replace_document(self, root, rel_path, size, mtime, sha, parser, pipeline, chunks, embeddings, path_norm):
        """Atomically (re)write one document and all its chunks. Returns (doc_id, removed_chunk_ids, new_chunk_ids)."""
        def tx(cur):
            row = cur.execute("SELECT id FROM documents WHERE root=? AND rel_path=?", (root, rel_path)).fetchone()
            status = "ok" if chunks else "empty"
            now = time.time()
            removed: list[int] = []
            keep_late: dict[tuple, bytes] = {}
            if row:
                doc_id = row["id"]
                removed = [r[0] for r in cur.execute("SELECT id FROM chunks WHERE doc_id=?", (doc_id,))]
                # Unchanged chunk text + heading => same late vectors; carry them over instead of re-encoding.
                keep_late = {(r["chunk_hash"], r["heading"]): r["vecs"] for r in cur.execute(
                    "SELECT c.chunk_hash, c.heading, l.vecs FROM chunks c JOIN late_vectors l ON l.chunk_id=c.id WHERE c.doc_id=?",
                    (doc_id,))}
                cur.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in removed])
                cur.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
                cur.execute(
                    "UPDATE documents SET size=?,mtime=?,sha256=?,status=?,error=NULL,parser=?,pipeline=?,n_chunks=?,indexed_at=? WHERE id=?",
                    (size, mtime, sha, status, parser, pipeline, len(chunks), now, doc_id),
                )
            else:
                cur.execute(
                    "INSERT INTO documents(root,rel_path,size,mtime,sha256,status,parser,pipeline,n_chunks,indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (root, rel_path, size, mtime, sha, status, parser, pipeline, len(chunks), now),
                )
                doc_id = cur.lastrowid
            new_ids = []
            for c, emb in zip(chunks, embeddings, strict=True):
                cur.execute(
                    "INSERT INTO chunks(doc_id,ord,chunk_hash,text,page,heading,line_start,line_end,method,embedding) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (doc_id, c.ord, c.chunk_hash, c.text, c.page, c.heading, c.line_start, c.line_end, c.method,
                     np.asarray(emb, dtype=np.float32).tobytes()),
                )
                cid = cur.lastrowid
                new_ids.append(cid)
                if (c.chunk_hash, c.heading) in keep_late:
                    cur.execute("INSERT INTO late_vectors(chunk_id, vecs) VALUES(?,?)", (cid, keep_late[(c.chunk_hash, c.heading)]))
                cur.execute("INSERT INTO chunks_fts(rowid,norm,path) VALUES(?,?,?)", (cid, c.norm, path_norm))
            return doc_id, removed, new_ids
        return self._tx(tx)

    def failed_before(self, root, rel_path, size, mtime, pipeline) -> bool:
        return bool(self._q("SELECT 1 FROM failures WHERE root=? AND rel_path=? AND size=? AND mtime=? AND pipeline=?",
                            (root, rel_path, size, mtime, pipeline)))

    def record_failure(self, root, rel_path, size, mtime, pipeline) -> None:
        self._q("INSERT INTO failures VALUES(?,?,?,?,?) ON CONFLICT(root, rel_path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, pipeline=excluded.pipeline",
                (root, rel_path, size, mtime, pipeline))

    def clear_failure(self, root, rel_path) -> None:
        self._q("DELETE FROM failures WHERE root=? AND rel_path=?", (root, rel_path))

    def mark_error(self, root, rel_path, error: str) -> None:
        """Record a failure without touching previously indexed chunks (the old valid version stays searchable)."""
        def tx(cur):
            row = cur.execute("SELECT id FROM documents WHERE root=? AND rel_path=?", (root, rel_path)).fetchone()
            if row:  # keep old size/mtime/sha => retried next scan
                cur.execute("UPDATE documents SET status='error', error=? WHERE id=?", (error[:500], row["id"]))
            else:    # size -1 never matches => retried next scan
                cur.execute(
                    "INSERT INTO documents(root,rel_path,size,mtime,sha256,status,error,n_chunks) VALUES(?,?,-1,-1,'','error',?,0)",
                    (root, rel_path, error[:500]),
                )
        self._tx(tx)

    def touch(self, doc_id: int, size: int, mtime: float) -> None:
        self._q("UPDATE documents SET size=?, mtime=? WHERE id=?", (size, mtime, doc_id))

    def rename(self, doc_id: int, root: str, rel_path: str, size: int, mtime: float, path_norm: str) -> None:
        def tx(cur):
            cur.execute("UPDATE documents SET root=?, rel_path=?, size=?, mtime=? WHERE id=?", (root, rel_path, size, mtime, doc_id))
            cur.execute("UPDATE chunks_fts SET path=? WHERE rowid IN (SELECT id FROM chunks WHERE doc_id=?)", (path_norm, doc_id))
        self._tx(tx)

    def delete_document(self, doc_id: int) -> list[int]:
        def tx(cur):
            ids = [r[0] for r in cur.execute("SELECT id FROM chunks WHERE doc_id=?", (doc_id,))]
            cur.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in ids])
            cur.execute("DELETE FROM failures WHERE (root, rel_path) IN (SELECT root, rel_path FROM documents WHERE id=?)", (doc_id,))
            cur.execute("DELETE FROM documents WHERE id=?", (doc_id,))  # cascades to chunks
            return ids
        return self._tx(tx)

    def invalidate_all(self) -> None:
        """Force a full reindex (embedding model or pipeline changed)."""
        self._q("UPDATE documents SET pipeline=NULL")

    # --- retrieval support ---
    def all_embeddings(self):
        rows = self._q("SELECT id, embedding FROM chunks WHERE embedding IS NOT NULL")
        if not rows:
            return np.zeros((0,), dtype=np.int64), None
        ids = np.array([r["id"] for r in rows], dtype=np.int64)
        mat = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        return ids, mat

    def fts(self, match: str, limit: int) -> list[tuple[int, float]]:
        try:
            rows = self._q(
                "SELECT rowid, bm25(chunks_fts, 1.0, 2.0) AS s FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY s LIMIT ?",
                (match, limit),
            )
        except sqlite3.OperationalError:
            return []
        return [(r[0], r[1]) for r in rows]

    def chunks_with_docs(self, ids: list[int]) -> dict[int, sqlite3.Row]:
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        rows = self._q(
            f"""SELECT c.id, c.doc_id, c.ord, c.chunk_hash, c.text, c.page, c.heading, c.line_start, c.line_end, c.method,
                       d.root, d.rel_path, d.sha256, d.indexed_at, d.parser
                FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.id IN ({q})""",
            list(ids),
        )
        return {r["id"]: r for r in rows}

    def neighbors(self, chunk_id: int, span: int = 1) -> list[sqlite3.Row]:
        rows = self._q("SELECT doc_id, ord FROM chunks WHERE id=?", (chunk_id,))
        if not rows:
            return []
        return self._q(
            "SELECT id, ord, text, page, heading, line_start, line_end FROM chunks WHERE doc_id=? AND ord BETWEEN ? AND ? ORDER BY ord",
            (rows[0]["doc_id"], rows[0]["ord"] - span, rows[0]["ord"] + span),
        )

    # --- late-interaction vectors (reranker) ---
    def late_missing(self, limit: int) -> list[sqlite3.Row]:
        return self._q("""SELECT c.id, c.heading, c.text FROM chunks c LEFT JOIN late_vectors l ON l.chunk_id=c.id
                          WHERE l.chunk_id IS NULL ORDER BY c.id DESC LIMIT ?""", (limit,))  # newest first: fresh edits before an old backlog

    def put_late(self, pairs: list[tuple[int, bytes]]) -> None:
        """Skips chunks deleted meanwhile (a scan may replace a document while vectors are being computed)."""
        def tx(cur):
            cur.executemany("INSERT OR REPLACE INTO late_vectors(chunk_id, vecs) SELECT ?, ? WHERE EXISTS(SELECT 1 FROM chunks WHERE id=?)",
                            [(cid, blob, cid) for cid, blob in pairs])
        self._tx(tx)

    def late(self, ids: list[int]) -> dict[int, bytes]:
        if not ids:
            return {}
        rows = self._q(f"SELECT chunk_id, vecs FROM late_vectors WHERE chunk_id IN ({','.join('?' * len(ids))})", list(ids))
        return {r["chunk_id"]: r["vecs"] for r in rows}

    def clear_late(self) -> None:
        self._q("DELETE FROM late_vectors")

    def late_progress(self) -> dict:
        r = self._q("SELECT (SELECT COUNT(*) FROM late_vectors) done, (SELECT COUNT(*) FROM chunks) total")[0]
        return {"done": r["done"], "total": r["total"]}

    def late_bytes(self) -> int:
        return self._q("SELECT COALESCE(SUM(LENGTH(vecs)), 0) b FROM late_vectors")[0]["b"]

    def parser_counts(self) -> dict[str, int]:
        return {r["parser"] or "(failed)": r["n"] for r in self._q("SELECT parser, COUNT(*) n FROM documents GROUP BY parser")}

    def chunk_methods(self) -> dict[str, int]:
        return {r["method"]: r["n"] for r in self._q("SELECT method, COUNT(*) n FROM chunks GROUP BY method")}

    def stats(self) -> dict:
        r = self._q(
            "SELECT COUNT(*) n, SUM(status='ok') ok, SUM(status='error') err, SUM(status='empty') empty, SUM(n_chunks) chunks FROM documents"
        )[0]
        return {"documents": r["n"] or 0, "ok": r["ok"] or 0, "errors": r["err"] or 0, "empty": r["empty"] or 0, "chunks": r["chunks"] or 0}
