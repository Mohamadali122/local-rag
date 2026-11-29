"""Reranker wiring and MaxSim maths. No model weights needed: fake reranker / fake ONNX session."""
import numpy as np

from app.rerank import MLateOnReranker, RerankUnavailable
from test_indexing_sync import write


class ReverseReranker:
    """Puts the fused last first, so a reorder is visible."""
    def rerank(self, q, hits):
        for i, h in enumerate(hits):
            h.rerank_score = float(i)
        return sorted(hits, key=lambda h: h.rerank_score, reverse=True)


class BrokenReranker:
    def rerank(self, q, hits):
        raise RerankUnavailable("model files missing")


def corpus(env):
    write(env.root / "a.md", "zebra zebra zebra stripes")
    write(env.root / "b.md", "zebra stripes")
    write(env.root / "c.md", "zebra")
    env.idx.scan()


def test_reranker_reorders_and_sets_score(env):
    corpus(env)
    plain, _ = env.ret.search("zebra stripes", mode="keyword")
    env.ret.reranker = ReverseReranker()
    hits, warnings = env.ret.search("zebra stripes", mode="keyword")
    assert [h.rel_path for h in hits] == [h.rel_path for h in reversed(plain)]
    assert all(h.rerank_score is not None for h in hits) and warnings == []
    off, _ = env.ret.search("zebra stripes", mode="keyword", rerank=False)
    assert [h.rel_path for h in off] == [h.rel_path for h in plain]


def test_rerank_window_is_bounded_and_tail_kept(env):
    from dataclasses import replace
    corpus(env)
    plain, _ = env.ret.search("zebra stripes", mode="keyword")
    env.ret.s = replace(env.ret.s, rerank_candidates=2)
    env.ret.reranker = ReverseReranker()
    hits, _ = env.ret.search("zebra stripes", mode="keyword", k=10)
    assert [h.rel_path for h in hits] == [plain[1].rel_path, plain[0].rel_path, plain[2].rel_path]
    assert hits[2].rerank_score is None


def test_broken_reranker_keeps_fused_order_with_warning(env):
    corpus(env)
    plain, _ = env.ret.search("zebra stripes", mode="keyword")
    env.ret.reranker = BrokenReranker()
    hits, warnings = env.ret.search("zebra stripes", mode="keyword")
    assert [h.rel_path for h in hits] == [h.rel_path for h in plain]
    assert warnings and "reranker unavailable" in warnings[0]


def test_missing_model_reports_error_state(tmp_path):
    r = MLateOnReranker(tmp_path / "nope")
    try:
        r.rerank("q", [])
        raise AssertionError("expected RerankUnavailable")
    except RerankUnavailable:
        pass
    assert r.state["status"] == "error" and r.state["error"]


class FakeTok:
    """bos=2, eos=1, one id per word; truncation like tokenizers (counts special tokens)."""
    def enable_truncation(self, max_length):
        self.max_length = max_length

    def encode(self, text):
        words = [10 + len(w) for w in text.split()][: self.max_length - 2]
        class E:
            pass
        e = E()
        e.ids = [2] + words + [1]
        return e


class FakeSession:
    """Token embedding = one-hot on (id % 8) in 8 dims; padding rows filled with garbage to prove masking."""
    def run(self, _, feeds):
        ids, mask = feeds["input_ids"], feeds["attention_mask"]
        out = np.zeros(ids.shape + (8,), np.float32)
        out[..., :] = 0
        for b in range(ids.shape[0]):
            for t in range(ids.shape[1]):
                out[b, t, ids[b, t] % 8] = 1.0 if mask[b, t] else 0.0
                if not mask[b, t]:
                    out[b, t, :] = 9.0
        return [out]


def fake_reranker(doc_tokens=1024, store=None):
    r = MLateOnReranker("unused", doc_tokens=doc_tokens, store=store)
    r.cfg = {"query_length": 8192, "document_length": 8192, "query_prefix_id": 100, "document_prefix_id": 101,
             "pad_token_id": 4, "embedding_dim": 8}
    r.tok, r.sess = FakeTok(), FakeSession()
    r.state["status"] = "loaded"
    return r


def test_prefix_inserted_after_bos_and_truncation_keeps_room_for_it():
    r = fake_reranker(doc_tokens=5)
    assert r.ids("aa bbb", is_query=True) == [2, 100, 12, 13, 1]
    d = r.ids("a bb ccc dddd eeeee", is_query=False)
    assert d[:2] == [2, 101] and len(d) == 5 and d[-1] == 1


def test_each_text_encoded_alone_and_maxsim_is_normalised():
    r = fake_reranker()
    r.sess = CountingSession()
    embs = r.encode(["a bb ccc dddd", "a"], is_query=False)
    assert [len(e) for e in embs] == [7, 4] and r.sess.rows == 2  # bos + prefix + words + eos; one run per text
    assert not (embs[1] == 9.0).any()
    q = r.encode(["a"], is_query=True)[0]
    assert 0.0 <= r.maxsim(q, embs[0]) <= 1.0


class H:
    def __init__(self, text, chunk_id=0):
        self.text, self.heading, self.rerank_score, self.chunk_id = text, None, None, chunk_id


def test_rerank_orders_by_maxsim():
    r = fake_reranker()
    hits = [H("zzzzzzz", 1), H("a bb", 2), H("a", 3)]
    out = r.rerank("a bb", hits)
    assert out[0].text == "a bb" and out[0].rerank_score >= out[1].rerank_score >= out[2].rerank_score


class CountingSession(FakeSession):
    def __init__(self):
        self.rows = 0

    def run(self, _, feeds):
        self.rows += feeds["input_ids"].shape[0]
        return super().run(_, feeds)


def test_pack_roundtrip_is_close():
    v = np.random.default_rng(0).normal(size=(5, 128)).astype(np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    back = MLateOnReranker.unpack(MLateOnReranker.pack(v), 128)
    assert back.shape == v.shape and np.abs(back - v).max() <= 0.5 / 127 + 1e-6


def test_backfill_then_rerank_uses_stored_vectors(env):
    corpus(env)
    r = fake_reranker(store=env.store)
    r.sess = CountingSession()
    assert env.store.late_progress() == {"done": 0, "total": 3}
    assert r.backfill(lambda: False) == 3
    assert env.store.late_progress() == {"done": 3, "total": 3}
    env.ret.reranker, r.sess.rows = r, 0
    hits, warnings = env.ret.search("zebra stripes", mode="keyword")
    assert warnings == [] and all(h.rerank_score is not None for h in hits)
    assert r.sess.rows == 1  # only the query was encoded


def test_missing_vectors_are_encoded_on_the_fly_not_stored(env):
    corpus(env)
    r = fake_reranker(store=env.store)
    r.sess = CountingSession()
    env.ret.reranker = r
    hits, _ = env.ret.search("zebra stripes", mode="keyword")
    assert r.sess.rows == 1 + len(hits) and env.store.late_progress()["done"] == 0


def test_too_many_missing_vectors_skips_rerank_with_progress(env):
    for i in range(6):
        write(env.root / f"z{i}.md", f"zebra stripes number {i}")
    env.idx.scan()
    r = fake_reranker(store=env.store)
    env.ret.reranker = r
    hits, warnings = env.ret.search("zebra stripes", mode="keyword")
    assert warnings and "still preparing: 0/6" in warnings[0] and all(h.rerank_score is None for h in hits)


def test_edit_keeps_vectors_of_unchanged_chunks_and_delete_cascades(env):
    write(env.root / "long.md", "# A\nalpha section text\n\n# B\nbeta section text\n")
    env.idx.scan()
    r = fake_reranker(store=env.store)
    r.backfill(lambda: False)
    assert env.store.late_progress() == {"done": 2, "total": 2}
    write(env.root / "long.md", "# A\nalpha section text\n\n# B\nbeta section CHANGED\n")
    env.idx.scan()
    assert env.store.late_progress() == {"done": 1, "total": 2}  # section A carried over, B needs a new encode
    (env.root / "long.md").unlink()
    env.idx.scan()
    assert env.store.late_progress() == {"done": 0, "total": 0}


def test_backfill_stops_when_asked(env):
    corpus(env)
    r = fake_reranker(store=env.store)
    assert r.backfill(lambda: True) == 0 and env.store.late_progress()["done"] == 0


def test_model_key_change_clears_vectors(env, tmp_path):
    import json
    corpus(env)
    r = fake_reranker(store=env.store)
    r.backfill(lambda: False)
    d = tmp_path / "m"
    d.mkdir()
    (d / "model.onnx").write_bytes(b"not a real model")
    r2 = MLateOnReranker(d, "model.onnx", store=env.store)
    r2.cfg = {"document_prefix_id": 101}
    r2._sync_store()
    assert env.store.late_progress()["done"] == 0 and env.store.get_meta("late_model").startswith("model.onnx|")
    env.store.put_late([(999999, b"x")])  # chunk that does not exist: skipped, no FK error
    assert env.store.late_progress()["done"] == 0
