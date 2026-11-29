"""Incremental sync of approved source roots into the store.
Roots = directories mounted (read-only) under /sources, plus the app-owned "uploads" folder.
Nothing outside them is ever read. Inside a root, the UI may narrow what is indexed (selections)."""
import hashlib
import logging
import os
import stat
import threading
import time
from pathlib import Path

import numpy as np

from .chunking import PIPELINE_VERSION, chunk_segments
from .config import Settings
from .llm import LLMUnavailable
from .parsers import PARSER_VERSION, SUPPORTED, ParseError, parse_sandboxed
from .store import Store
from .textnorm import normalize
from .vectors import VectorIndex

log = logging.getLogger("rag.indexer")

EXCLUDED_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache",
                 ".pytest_cache", "dist", "build", ".idea", ".next", "$RECYCLE.BIN", "System Volume Information"}


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def path_norm(root: str, rel: str) -> str:
    return normalize(f"{root} {rel} {rel.replace('/', ' ').replace('_', ' ').replace('-', ' ').replace('.', ' ')}")


UPLOADS_ROOT = "uploads"


def selected(rel: str, sels: list[str]) -> bool:
    """No selection = whole root; otherwise the file must be, or sit under, a selected path."""
    return not sels or any(rel == s or rel.startswith(s + "/") for s in sels)


def dir_relevant(rel_dir: str, sels: list[str]) -> bool:
    """Descend only into directories that are selected, inside a selection, or lead to one."""
    return not sels or any(rel_dir == s or rel_dir.startswith(s + "/") or s.startswith(rel_dir + "/") for s in sels)


def resolve_inside(base: Path, candidate: Path) -> Path | None:
    """Return the real path if it stays inside base, else None (blocks ../, symlink and junction escapes)."""
    try:
        real = candidate.resolve(strict=True)
        base_real = base.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return real if real == base_real or base_real in real.parents else None


class Indexer:
    def __init__(self, s: Settings, store: Store, vectors: VectorIndex, embed):
        self.s, self.store, self.vectors, self.embed = s, store, vectors, embed
        self.pipeline = f"{PIPELINE_VERSION}|parser-{PARSER_VERSION}|ocr-{s.ocr_langs}|{s.embed_model}|{s.chunk_tokens}/{s.chunk_overlap}"
        self.scan_lock = threading.Lock()
        self.status = {"running": False, "current": None, "last_report": None, "last_finished": None}

    # --- discovery ---
    def bases(self) -> dict[str, Path]:
        """Root name -> directory. The single place that knows where each root lives."""
        out = {}
        if self.s.sources_dir.is_dir():
            for e in os.scandir(self.s.sources_dir):
                if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name != UPLOADS_ROOT:
                    out[e.name] = Path(e.path)
        if self.s.uploads_dir.is_dir():
            out[UPLOADS_ROOT] = self.s.uploads_dir
        return dict(sorted(out.items()))

    def roots(self) -> list[str]:
        return list(self.bases())

    def walk(self, root: str):
        """Yield (rel_path, abs_path, stat) for regular, supported, selected files under a root."""
        base = self.bases()[root].resolve()
        sels = self.store.selections().get(root, [])
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            rel_dir = Path(dirpath).relative_to(base).as_posix()
            prefix = "" if rel_dir == "." else rel_dir + "/"
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and not d.startswith(".")
                           and dir_relevant(prefix + d, sels)]
            for name in filenames:
                if name.startswith("~$") or Path(name).suffix.lower() not in SUPPORTED:
                    continue
                if not selected(prefix + name, sels):
                    continue
                p = Path(dirpath) / name
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):  # symlinks, junction reparse points, devices: skipped
                    continue
                if resolve_inside(base, p) is None:
                    continue
                yield p.relative_to(base).as_posix(), p, st

    # --- sync ---
    def scan(self) -> dict:
        if not self.scan_lock.acquire(blocking=False):
            return {"skipped": "scan already running"}
        t0 = time.time()
        rep = {"indexed": 0, "unchanged": 0, "renamed": 0, "deleted": 0, "errors": 0, "known_failures": 0, "aborted": None}
        self.status["running"] = True
        try:
            existing = {(r["root"], r["rel_path"]): r for r in self.store.documents()}
            seen = {}
            for root in self.roots():
                for rel, p, st in self.walk(root):
                    seen[(root, rel)] = (p, st)

            missing = {k: existing[k] for k in existing.keys() - seen.keys()}
            missing_by_sha = {}
            for k, row in missing.items():
                if row["status"] == "ok" and row["pipeline"] == self.pipeline:
                    missing_by_sha.setdefault(row["sha256"], []).append(k)

            for key, (p, st) in sorted(seen.items()):
                root, rel = key
                row = existing.get(key)
                if row and row["size"] == st.st_size and row["mtime"] == st.st_mtime \
                        and row["pipeline"] == self.pipeline and row["status"] != "error":
                    rep["unchanged"] += 1
                    continue
                if self.store.failed_before(root, rel, st.st_size, st.st_mtime, self.pipeline):
                    rep["known_failures"] += 1  # same version failed before; retried only when the file or pipeline changes
                    continue
                self.status["current"] = f"{root}/{rel}"
                if st.st_size > self.s.max_file_mb * 1024 * 1024:
                    self._fail(root, rel, st, f"file larger than {self.s.max_file_mb} MB limit")
                    rep["errors"] += 1
                    continue
                try:
                    sha = sha256_file(p)
                except OSError as e:
                    self._fail(root, rel, st, f"read failed: {e.strerror}")
                    rep["errors"] += 1
                    continue
                if row and row["sha256"] == sha and row["pipeline"] == self.pipeline and row["status"] != "error":
                    self.store.touch(row["id"], st.st_size, st.st_mtime)  # metadata-only change
                    rep["unchanged"] += 1
                    continue
                if not row and missing_by_sha.get(sha):
                    old_key = missing_by_sha[sha].pop()
                    self.store.rename(missing.pop(old_key)["id"], root, rel, st.st_size, st.st_mtime, path_norm(root, rel))
                    rep["renamed"] += 1
                    continue
                try:
                    self.index_file(root, rel, p, st, sha)
                    rep["indexed"] += 1
                except LLMUnavailable as e:
                    rep["aborted"] = f"embedding provider unavailable: {e}"
                    log.warning("scan aborted: %s", e)
                    break  # leave remaining files untouched; retried next scan
                except ParseError as e:
                    self._fail(root, rel, st, str(e))
                    rep["errors"] += 1
                except Exception as e:  # never let one file kill the scan
                    log.exception("indexing failed for a file")
                    self._fail(root, rel, st, f"{type(e).__name__}: {e}")
                    rep["errors"] += 1

            if rep["aborted"] is None:
                for row in missing.values():
                    self.vectors.update(self.store.delete_document(row["id"]), [], None)
                    rep["deleted"] += 1
        finally:
            rep["seconds"] = round(time.time() - t0, 2)
            self.status.update(running=False, current=None, last_report=rep, last_finished=time.time())
            self.scan_lock.release()
        log.info("scan finished: %s", rep)
        return rep

    def _fail(self, root, rel, st, msg: str) -> None:
        self.store.mark_error(root, rel, msg)
        self.store.record_failure(root, rel, st.st_size, st.st_mtime, self.pipeline)

    def index_file(self, root: str, rel: str, p: Path, st, sha: str) -> None:
        parser, segments = parse_sandboxed(p, self.s.parse_timeout_s, self.s.parse_max_s, self.s.parse_max_mem_mb,
                                           self.s.ocr_langs)
        chunks = chunk_segments(segments, self.s.chunk_tokens, self.s.chunk_overlap)
        embs = self.embed([c.embed_text for c in chunks]) if chunks else np.zeros((0, 1), np.float32)
        _, removed, new_ids = self.store.replace_document(
            root, rel, st.st_size, st.st_mtime, sha, parser, self.pipeline, chunks, embs, path_norm(root, rel))
        self.vectors.update(removed, new_ids, embs if new_ids else None)
        self.store.clear_failure(root, rel)
