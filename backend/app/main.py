"""FastAPI app: local UI + JSON API. Reachable only through the gateway on 127.0.0.1."""
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .answer import answer_stream
from .config import KNOBS, settings as S_ENV, validate_knobs
from .indexer import EXCLUDED_DIRS, UPLOADS_ROOT, Indexer, resolve_inside
from .llm import LLMClient
from .parsers import SUPPORTED
from .rerank import MLateOnReranker
from .retrieval import Retriever
from .store import Store
from .vectors import VectorIndex

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("rag")
logging.getLogger("httpx").setLevel(logging.WARNING)  # per-request lines add noise; queries are never logged

S = S_ENV  # effective settings = .env + runtime overrides from the Settings page (see _apply_settings)
store = Store(S.data_dir / "rag.sqlite3")
vectors = VectorIndex()
llm = LLMClient(S)
indexer = Indexer(S, store, vectors, llm.embed)
reranker = MLateOnReranker(S.rerank_model_dir, S.rerank_model_file, S.rerank_doc_tokens, S.rerank_threads,
                           store=store) if S.reranker == "mlateon" else None
retriever = Retriever(S, store, vectors, llm, reranker)
_wake = threading.Event()
_stop = threading.Event()
_timings: deque = deque(maxlen=500)  # (kind, seconds, unix time) of recent searches/answers; never the query text


def _overrides() -> dict:
    try:
        return json.loads(store.get_meta("settings") or "{}")
    except ValueError:
        return {}


def _apply_settings() -> None:
    """Rebuild effective settings and hand them to every component that reads tuning knobs."""
    global S
    try:
        over = validate_knobs(_overrides(), S_ENV)
    except ValueError as e:  # stored value no longer valid (e.g. .env context shrank): ignore overrides, keep running
        log.warning("ignoring stored settings: %s", e)
        over = {}
    S = replace(S_ENV, **over)
    retriever.s = llm.s = indexer.s = S


def _check_embedding_config() -> None:
    """Embedding model change => old vectors are meaningless: drop them and force reindex."""
    prev = store.get_meta("embed_model")
    if prev is not None and prev != S.embed_model:
        log.warning("embedding model changed; scheduling full reindex")
        with store.lock:
            store.db.execute("UPDATE chunks SET embedding=NULL")
        store.invalidate_all()
    store.set_meta("embed_model", S.embed_model)


def _scheduler() -> None:
    while not _stop.is_set():
        try:
            indexer.scan()
        except Exception:
            log.exception("scan crashed")
        deadline = time.time() + S.scan_interval_s
        if reranker is not None:  # fill reranker vectors between scans; a rescan request or the timer interrupts it
            try:
                reranker.backfill(lambda: _stop.is_set() or _wake.is_set() or time.time() > deadline)
            except Exception:
                log.exception("reranker backfill crashed")
        _wake.wait(max(0.0, deadline - time.time()))
        _wake.clear()


@asynccontextmanager
async def lifespan(app):
    _apply_settings()
    _check_embedding_config()
    ids, mat = store.all_embeddings()
    vectors.rebuild(ids, mat)
    log.info("vector index loaded: %d vectors", vectors.size)
    if reranker is not None:
        threading.Thread(target=reranker.warm, daemon=True, name="rerank-warm").start()
    t = threading.Thread(target=_scheduler, daemon=True, name="scanner")
    t.start()
    yield
    _stop.set()
    _wake.set()


app = FastAPI(title="Local RAG", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# DNS-rebinding protection: only accept requests addressed to localhost.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "rag", "testserver"])


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    # State-changing calls need a custom header, which a cross-site page cannot send without a CORS preflight
    # (and CORS is never enabled). Blocks drive-by POSTs from other websites in the same browser.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-rag-client") != "1":
        return JSONResponse({"detail": "missing X-RAG-Client header"}, status_code=403)
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-cache")  # UI files revalidate (ETag), so upgrades never mix old and new JS/CSS
    return resp


@app.get("/api/health")
def health():
    return {"model_server": llm.health(), "llm_model": S.llm_model, "embed_model": S.embed_model,
            "index": {**store.stats(), "vectors": vectors.size}, "scan": indexer.status,
            "roots": indexer.roots(), "reranker": {**reranker.state, "vectors": store.late_progress()} if reranker else {"status": "off"}, "time": time.time(),
            "upload": {"extensions": sorted(SUPPORTED), "max_file_mb": S.max_file_mb, "excluded_dirs": sorted(EXCLUDED_DIRS)}}


@app.get("/api/roots")
def roots():
    docs = store.documents()
    out = []
    for r in indexer.roots():
        mine = [d for d in docs if d["root"] == r]
        out.append({"name": r, "documents": len(mine), "errors": sum(d["status"] == "error" for d in mine),
                    "chunks": sum(d["n_chunks"] for d in mine)})
    return out


@app.get("/api/documents")
def documents(root: str | None = None, q: str | None = None, status: str | None = None, limit: int = 500):
    rows = store.documents(root)
    out = []
    for d in rows:
        if status and d["status"] != status:
            continue
        if q and q.lower() not in d["rel_path"].lower():
            continue
        out.append({k: d[k] for k in ("id", "root", "rel_path", "size", "status", "error", "parser", "n_chunks", "indexed_at", "sha256")})
        if len(out) >= limit:
            break
    return out


@app.post("/api/scan")
def scan_now():
    _wake.set()
    return {"queued": True, "running": indexer.status["running"]}


@app.get("/api/search")
def search(q: str, mode: str = "hybrid", root: str | None = None, ext: str | None = None, k: int = 10,
           rerank: bool = True):
    if mode not in ("hybrid", "keyword", "semantic"):
        raise HTTPException(400, "mode must be hybrid, keyword or semantic")
    t0 = time.time()
    hits, warnings = retriever.search(q[:1000], mode=mode, root=root, ext=ext, k=min(max(k, 1), 50), rerank=rerank)
    _timings.append(("search", time.time() - t0, time.time()))
    return {"ms": round((time.time() - t0) * 1000, 1), "warnings": warnings, "results": [
        {"chunk_id": h.chunk_id, "doc_id": h.doc_id, "root": h.root, "path": h.rel_path, "page": h.page,
         "line_start": h.line_start, "line_end": h.line_end, "heading": h.heading, "method": h.method,
         "score": round(h.score, 5), "keyword_rank": h.keyword_rank,
         "dense_score": None if h.dense_score is None else round(h.dense_score, 4),
         "rerank_score": None if h.rerank_score is None else round(h.rerank_score, 4),
         "excerpt": h.text[:700]} for h in hits]}


@app.get("/api/chunks/{chunk_id}")
def chunk(chunk_id: int):
    rows = store.chunks_with_docs([chunk_id])
    if chunk_id not in rows:
        raise HTTPException(404, "chunk not found (file may have been re-indexed)")
    r = rows[chunk_id]
    return {"chunk_id": chunk_id, "root": r["root"], "path": r["rel_path"], "page": r["page"], "heading": r["heading"],
            "line_start": r["line_start"], "line_end": r["line_end"], "method": r["method"], "text": r["text"],
            "context": [dict(n) for n in store.neighbors(chunk_id)]}


# ---- sources: browse approved roots, choose what to index, upload copies ----
def _inside(root: str, rel: str) -> tuple[Path, Path]:
    """(real root dir, real existing path) for rel inside root, else 404. Blocks ../, absolute and symlink escapes."""
    base = indexer.bases().get(root)
    real = resolve_inside(base, base / rel) if base else None
    if real is None:
        raise HTTPException(404, "path not found in this folder")
    return base.resolve(), real


@app.get("/api/browse")
def browse(root: str, path: str = ""):
    base, d = _inside(root, path)
    if not d.is_dir():
        raise HTTPException(400, "not a folder")
    entries = []
    with os.scandir(d) as it:
        for e in it:
            if e.name.startswith((".", "~$")) or e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                if e.name not in EXCLUDED_DIRS:
                    entries.append({"name": e.name, "type": "dir"})
            elif e.is_file(follow_symlinks=False):
                entries.append({"name": e.name, "type": "file", "supported": Path(e.name).suffix.lower() in SUPPORTED})
    entries.sort(key=lambda x: (x["type"] != "dir", x["name"].lower()))
    rel = d.relative_to(base).as_posix()
    return {"root": root, "path": "" if rel == "." else rel, "entries": entries[:2000], "truncated": len(entries) > 2000}


class SelectionsIn(BaseModel):
    root: str
    paths: list[str] = Field(default_factory=list, max_length=500)


@app.get("/api/selections")
def get_selections():
    return store.selections()


@app.put("/api/selections")
def put_selections(body: SelectionsIn):
    """Empty list = index the whole root. Deselected files drop out on the next scan via the normal delete path."""
    base, _ = _inside(body.root, "")
    paths = {_inside(body.root, p)[1].relative_to(base).as_posix() for p in body.paths}
    paths.discard(".")
    paths = sorted(p for p in paths if not any(p.startswith(q + "/") for q in paths))  # parent covers child
    store.set_selections(body.root, paths)
    _wake.set()
    return {"root": body.root, "paths": paths}


_SEGMENT = re.compile(r'^[^\x00-\x1f/\\:*?"<>|]{1,200}$')


def _upload_target(rel: str) -> Path:
    parts = rel.split("/")
    if not rel or len(rel) > 1000 or len(parts) > 20 or any(
            not _SEGMENT.match(p) or p.startswith(".") or p.endswith((" ", ".")) for p in parts):
        raise HTTPException(400, "invalid file path")
    if Path(parts[-1]).suffix.lower() not in SUPPORTED:
        raise HTTPException(415, "file type not supported")
    return S.uploads_dir.joinpath(*parts)


@app.put("/api/uploads")
async def upload(request: Request, path: str):
    """One file per request, raw body. Copies live on the app volume; they do not follow the original file."""
    target = _upload_target(path)
    limit = int(S.max_file_mb * 1024 * 1024)
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(413, f"file larger than {S.max_file_mb:g} MB limit")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_dir() or resolve_inside(S.uploads_dir, target.parent) is None:
        raise HTTPException(409, "a folder with that name already exists")
    tmp = target.parent / f".{uuid.uuid4().hex}.part"  # hidden + unsupported suffix: never indexed half-written
    size = 0
    try:
        with open(tmp, "wb") as f:
            async for block in request.stream():
                size += len(block)
                if size > limit:  # Content-Length can be absent or wrong; enforce on the bytes actually received
                    raise HTTPException(413, f"file larger than {S.max_file_mb:g} MB limit")
                f.write(block)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return {"root": UPLOADS_ROOT, "path": path, "size": size}


@app.delete("/api/uploads")
def delete_upload(path: str):
    """Only the app's own upload copies can be deleted; approved folders are read-only."""
    base = S.uploads_dir
    real = resolve_inside(base, base / path) if path else None
    if real is None or real == base.resolve():
        raise HTTPException(404, "not found in uploads")
    shutil.rmtree(real) if real.is_dir() else real.unlink()
    parent = real.parent
    while parent != base.resolve() and not any(parent.iterdir()):  # drop now-empty folders
        parent.rmdir()
        parent = parent.parent
    _wake.set()
    return {"deleted": path}


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    history: list[dict] = Field(default_factory=list, max_length=20)
    mode: str = "hybrid"
    root: str | None = None


@app.post("/api/chat")
def chat(body: ChatIn):
    def gen():
        t0 = time.time()
        first = None
        for ev in answer_stream(body.question, body.history, retriever, llm, S, mode=body.mode, root=body.root):
            if ev["type"] == "token" and first is None:
                first = time.time()
            if ev["type"] == "done":
                ev["timing"] = {"total_s": round(time.time() - t0, 2),
                                "first_token_s": None if first is None else round(first - t0, 2)}
                _timings.append(("answer", time.time() - t0, time.time()))
                if first is not None:
                    _timings.append(("first_token", first - t0, time.time()))
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


# ---- settings (tuning knobs only) and dashboard metrics ----
@app.get("/api/settings")
def get_settings():
    over = _overrides()
    return {k: {"value": getattr(S, k), "default": getattr(S_ENV, k), "overridden": k in over, "type": t.__name__,
                "min": lo, "max": hi, "help": h} for k, (t, lo, hi, h) in KNOBS.items()}


@app.put("/api/settings")
def put_settings(body: dict):
    """Body: {knob: value} to set, {knob: null} to go back to the .env value."""
    over = {k: v for k, v in {**_overrides(), **body}.items() if v is not None}
    try:
        over = validate_knobs(over, S_ENV)
    except ValueError as e:
        raise HTTPException(422, str(e))
    store.set_meta("settings", json.dumps(over))
    _apply_settings()
    if "scan_interval_s" in body:
        _wake.set()  # restart the wait with the new interval
    return get_settings()


_cpu_prev: list = []


def _read(p: str) -> str | None:
    try:
        return Path(p).read_text().strip()
    except OSError:
        return None


def _container() -> dict:
    """cgroup v2 view of this container: what Docker actually limits, not the host."""
    mem, mem_max = _read("/sys/fs/cgroup/memory.current"), _read("/sys/fs/cgroup/memory.max")
    cpu_max = (_read("/sys/fs/cgroup/cpu.max") or "max").split()
    usage = next((int(l.split()[1]) for l in (_read("/sys/fs/cgroup/cpu.stat") or "").splitlines() if l.startswith("usage_usec")), None)
    cpus = int(cpu_max[0]) / int(cpu_max[1]) if cpu_max[0] != "max" else os.cpu_count()
    cpu_pct = None
    now = time.monotonic()
    if usage is not None and _cpu_prev:
        du, dt = usage - _cpu_prev[0], now - _cpu_prev[1]
        cpu_pct = round(100 * du / 1e6 / dt / cpus, 1) if dt > 0 else None
    if usage is not None:
        _cpu_prev[:] = [usage, now]
    rss = next((int(l.split()[1]) * 1024 for l in (_read("/proc/self/status") or "").splitlines() if l.startswith("VmRSS")), None)
    return {"memory_bytes": int(mem) if mem else None, "memory_limit_bytes": int(mem_max) if mem_max and mem_max != "max" else None,
            "cpus": cpus, "cpu_percent": cpu_pct, "app_rss_bytes": rss}


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    vals = sorted(vals)
    return round(vals[min(len(vals) - 1, int(len(vals) * p))], 3)


@app.get("/api/metrics")
def metrics():
    db = S.data_dir / "rag.sqlite3"
    db_bytes = sum(f.stat().st_size for f in db.parent.glob(db.name + "*") if f.is_file())
    du = shutil.disk_usage(S.data_dir)
    lat = {}
    for kind in ("search", "answer", "first_token"):
        v = [t for k, t, _ in _timings if k == kind]
        lat[kind] = {"n": len(v), "p50_s": _pct(v, 0.5), "p95_s": _pct(v, 0.95)}
    return {"container": _container(), "storage": {"db_bytes": db_bytes, "late_vector_bytes": store.late_bytes(),
                                                   "uploads_bytes": sum(f.stat().st_size for f in S.uploads_dir.rglob("*") if f.is_file()) if S.uploads_dir.is_dir() else 0,
                                                   "volume_free_bytes": du.free, "volume_total_bytes": du.total},
            "index": {**store.stats(), "vectors": vectors.size, "by_parser": store.parser_counts(),
                      "chunks_by_method": store.chunk_methods()},
            "reranker": {**reranker.state, "vectors": store.late_progress(), "enabled": S.rerank_enabled} if reranker else {"status": "off"},
            "scan": indexer.status, "latency": lat, "model_server": llm.health()}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
