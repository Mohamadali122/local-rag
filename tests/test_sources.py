"""Choose-what-to-index selections, browser uploads, and their path-safety checks."""
import dataclasses

from fastapi.testclient import TestClient

import app.main as main
from app.indexer import UPLOADS_ROOT

H = {"X-RAG-Client": "1"}


def write(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def paths(e):
    return sorted((d["root"], d["rel_path"]) for d in e.store.documents())


def test_selection_narrows_index_and_deselect_removes(env):
    write(env.root / "keep/a.md", "alpha notes")
    write(env.root / "skip/b.md", "beta notes")
    write(env.root / "top.txt", "gamma notes")
    env.idx.scan()
    assert len(paths(env)) == 3

    env.store.set_selections("docs", ["keep", "top.txt"])
    rep = env.idx.scan()
    assert rep["deleted"] == 1 and paths(env) == [("docs", "keep/a.md"), ("docs", "top.txt")]

    env.store.set_selections("docs", [])  # nothing ticked = whole folder again
    assert env.idx.scan()["indexed"] == 1 and len(paths(env)) == 3


def test_uploads_folder_is_a_root(env):
    write(env.s.uploads_dir / "Trip/plan.md", "the ferry leaves at 07:40")
    env.idx.scan()
    assert (UPLOADS_ROOT, "Trip/plan.md") in paths(env)
    hits, _ = env.ret.search("ferry", mode="keyword")
    assert hits and hits[0].root == UPLOADS_ROOT


client = TestClient(main.app)  # lifespan not started: no scanner thread


def test_upload_rejects_bad_paths_and_types():
    for bad in ["../evil.md", "/abs.md", "a/../../x.md", ".hidden/x.md", "a\\b.md", "c:x.md", "a\x00.md", "x.exe", ""]:
        r = client.put("/api/uploads", params={"path": bad}, content=b"x", headers=H)
        assert r.status_code in (400, 415, 422), (bad, r.status_code)
    assert client.put("/api/uploads", params={"path": "ok.md"}, content=b"x").status_code == 403  # CSRF header


def test_upload_roundtrip_and_delete():
    r = client.put("/api/uploads", params={"path": "Folder/Sub/note.md"}, content=b"# Hi\nbody", headers=H)
    assert r.status_code == 200, r.text
    f = main.S.uploads_dir / "Folder/Sub/note.md"
    assert f.read_bytes() == b"# Hi\nbody"
    assert not [p for p in f.parent.iterdir() if p.name.endswith(".part")]
    assert client.delete("/api/uploads", params={"path": "../../etc"}, headers=H).status_code == 404
    assert client.delete("/api/uploads", params={"path": "Folder/Sub/note.md"}, headers=H).status_code == 200
    assert not (main.S.uploads_dir / "Folder").exists()  # empty parents pruned


def test_upload_size_cap(monkeypatch):
    monkeypatch.setattr(main, "S", dataclasses.replace(main.S, max_file_mb=0.001))  # ~1 KB
    r = client.put("/api/uploads", params={"path": "big.txt"}, content=b"x" * 5000, headers=H)
    assert r.status_code == 413
    assert not (main.S.uploads_dir / "big.txt").exists()


def test_browse_and_selections_stay_inside_root():
    root = main.S.sources_dir / "lib"
    write(root / "a/doc.md", "x")
    write(root / "b.bin", "x")
    d = client.get("/api/browse", params={"root": "lib"}).json()
    assert {e["name"]: e["type"] for e in d["entries"]} == {"a": "dir", "b.bin": "file"}
    assert [e["supported"] for e in d["entries"] if e["type"] == "file"] == [False]
    for bad in ["..", "../..", "/etc", "a/../.."]:
        assert client.get("/api/browse", params={"root": "lib", "path": bad}).status_code == 404
    assert client.get("/api/browse", params={"root": "nope"}).status_code == 404
    assert client.put("/api/selections", json={"root": "lib", "paths": ["../.."]}, headers=H).status_code == 404
    r = client.put("/api/selections", json={"root": "lib", "paths": ["a", "a/doc.md"]}, headers=H)
    assert r.json()["paths"] == ["a"]  # parent covers child
    assert client.get("/api/selections").json()["lib"] == ["a"]
