import os
import time

from app.llm import LLMUnavailable


def write(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    # make mtime change observable even on coarse filesystems
    t = time.time() + (hash(text) % 1000) / 1000
    os.utime(p, (t, t))


def paths(e):
    return sorted(d["rel_path"] for d in e.store.documents())


def test_new_modified_deleted(env):
    write(env.root / "a.md", "# Kubernetes\nCNI plugins handle pod networking.")
    write(env.root / "sub/b.txt", "database replication uses WAL shipping")
    rep = env.idx.scan()
    assert rep["indexed"] == 2 and paths(env) == ["a.md", "sub/b.txt"]
    assert env.idx.scan()["unchanged"] == 2

    write(env.root / "sub/b.txt", "database replication now uses logical decoding")
    assert env.idx.scan()["indexed"] == 1
    hits, _ = env.ret.search("logical decoding", mode="keyword")
    assert hits and hits[0].rel_path == "sub/b.txt"
    hits, _ = env.ret.search("WAL shipping", mode="keyword")
    assert not any("WAL shipping" in h.text for h in hits)  # stale text gone

    (env.root / "a.md").unlink()
    assert env.idx.scan()["deleted"] == 1
    hits, _ = env.ret.search("pod networking")
    assert all(h.rel_path != "a.md" for h in hits)
    assert env.vec.size == sum(d["n_chunks"] for d in env.store.documents())


def test_rename_keeps_chunks_and_copy_is_duplicate(env):
    write(env.root / "old.txt", "the quarterly invoice 9931 was paid")
    env.idx.scan()
    before = env.store._q("SELECT id FROM chunks")
    (env.root / "old.txt").rename(env.root / "new.txt")
    rep = env.idx.scan()
    assert rep["renamed"] == 1 and rep["indexed"] == 0
    assert paths(env) == ["new.txt"]
    assert [r[0] for r in env.store._q("SELECT id FROM chunks")] == [r[0] for r in before]
    hits, _ = env.ret.search("new.txt", mode="keyword")  # filename search follows the rename
    assert hits and hits[0].rel_path == "new.txt"

    (env.root / "copy.txt").write_bytes((env.root / "new.txt").read_bytes())
    rep = env.idx.scan()
    assert rep["indexed"] == 1 and paths(env) == ["copy.txt", "new.txt"]
    hits, _ = env.ret.search("invoice 9931", mode="keyword")
    assert len(hits) == 1  # identical chunk text deduplicated in results


def test_symlink_escape_and_unsupported_files_skipped(env, tmp_path):
    secret = tmp_path / "outside_secret.txt"
    secret.write_text("TOP SECRET outside approved root")
    (env.root / "link.txt").symlink_to(secret)
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "x.md").write_text("also secret")
    (env.root / "dirlink").symlink_to(outside_dir, target_is_directory=True)
    (env.root / "program.exe").write_bytes(b"MZ")
    write(env.root / "ok.md", "fine content")
    env.idx.scan()
    assert paths(env) == ["ok.md"]
    hits, _ = env.ret.search("SECRET")
    assert not any("SECRET" in h.text or "secret" in h.text for h in hits)


def test_oversized_and_binary_files_reported_as_errors(env):
    (env.root / "big.txt").write_bytes(b"a" * (2 * 1024 * 1024))
    (env.root / "bin.txt").write_bytes(b"\x00\x01\x02binary")
    rep = env.idx.scan()
    assert rep["errors"] == 2
    errs = {d["rel_path"]: d["error"] for d in env.store.documents() if d["status"] == "error"}
    assert "larger than" in errs["big.txt"] and "binary" in errs["bin.txt"]
    rep = env.idx.scan()  # unchanged broken files are not re-parsed every scan
    assert rep["errors"] == 0 and rep["known_failures"] == 2
    write(env.root / "bin.txt", "fixed now")
    rep = env.idx.scan()
    assert rep["indexed"] == 1 and rep["known_failures"] == 1


def test_outage_mid_scan_keeps_previous_index_and_recovers(env):
    for i in range(3):
        write(env.root / f"f{i}.txt", f"document number {i} about topic{i}")
    env.idx.scan()
    for i in range(3):
        write(env.root / f"f{i}.txt", f"revised document {i} about newtopic{i}")
    env.llm.fail_embed_after = env.llm.embed_calls + 1  # one file succeeds, then provider dies
    rep = env.idx.scan()
    assert rep["aborted"] and rep["indexed"] == 1
    assert rep["deleted"] == 0
    # every file still searchable (old or new version), nothing dangling
    assert len(env.store.documents()) == 3
    assert env.vec.size == sum(d["n_chunks"] for d in env.store.documents())
    env.llm.fail_embed_after = None
    rep = env.idx.scan()
    assert rep["indexed"] == 2
    for i in range(3):
        hits, _ = env.ret.search(f"newtopic{i}", mode="keyword")
        assert hits


def test_parse_failure_keeps_old_version_searchable(env):
    write(env.root / "doc.txt", "stable fact: port 5432")
    env.idx.scan()
    (env.root / "doc.txt").write_bytes(b"\x00\x00 now binary garbage")
    rep = env.idx.scan()
    assert rep["errors"] == 1
    hits, _ = env.ret.search("port 5432", mode="keyword")
    assert hits  # previous valid version still served
    assert env.store.documents()[0]["status"] == "error"


def test_pipeline_change_forces_reindex(env):
    write(env.root / "a.txt", "alpha")
    env.idx.scan()
    env.idx.pipeline = "changed"
    assert env.idx.scan()["indexed"] == 1
