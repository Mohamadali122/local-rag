"""Retrieval benchmark: keyword / semantic / hybrid / hybrid + mLateOn rerank on a labelled query set.

Runs inside the app image (see retrieval-bench.ps1) against a throwaway index in /tmp, so the real index is
never touched. Needs LM Studio embeddings through the gateway and the mLateOn files in /models/mlateon.
Exits non-zero if indexing fails or any search returns a warning (a silent fallback would fake the comparison).
A hit is relevant when its file matches and its chunk text contains the expected snippet."""
import json
import statistics
import sys
import time
from dataclasses import replace

sys.path.insert(0, "/srv")
from app.config import Settings  # noqa: E402
from app.indexer import Indexer  # noqa: E402
from app.llm import LLMClient  # noqa: E402
from app.rerank import MLateOnReranker  # noqa: E402
from app.retrieval import Retriever  # noqa: E402
from app.store import Store  # noqa: E402
from app.textnorm import normalize  # noqa: E402
from app.vectors import VectorIndex  # noqa: E402


def relevant(h, expect) -> bool:
    return any(f"{h.root}/{h.rel_path}" == e["path"] and normalize(e["contains"]) in normalize(h.text) for e in expect)


def main(queries_path: str, out_path: str | None) -> int:
    s = Settings()
    store, vec, llm = Store(s.data_dir / "bench.sqlite3"), VectorIndex(), LLMClient(s)
    rep = Indexer(s, store, vec, llm.embed).scan()
    print("index:", {k: rep[k] for k in ("indexed", "errors", "aborted", "seconds")}, "chunks:", vec.size, flush=True)
    if rep["aborted"] or rep["errors"]:
        print("FAIL: indexing incomplete; is the embedding model loaded in LM Studio?")
        return 2
    queries = json.load(open(queries_path, encoding="utf-8"))

    rr = MLateOnReranker(s.rerank_model_dir, s.rerank_model_file, s.rerank_doc_tokens, s.rerank_threads, store=store)
    t0 = time.time()
    n = rr.backfill(lambda: False)  # index-time token vectors, as the app does in the background
    dt = time.time() - t0
    blob_mb = store._q("SELECT COALESCE(SUM(LENGTH(vecs)), 0) b FROM late_vectors")[0]["b"] / 1e6
    print(f"backfill: {n} chunks in {dt:.1f}s ({dt / max(n, 1):.2f} s/chunk, {s.rerank_threads} threads), "
          f"{blob_mb:.1f} MB stored ({blob_mb * 1000 / max(n, 1):.0f} KB/chunk)", flush=True)
    configs = [("keyword", "keyword", None, 0), ("semantic", "semantic", None, 0), ("hybrid", "hybrid", None, 0),
               ("hybrid+rerank c10", "hybrid", rr, 10), ("hybrid+rerank c20", "hybrid", rr, 20),
               ("hybrid+rerank c30", "hybrid", rr, 30)]
    results, per_query = {}, {}
    for name, mode, reranker, cand in configs:
        ret = Retriever(replace(s, rerank_candidates=cand or s.rerank_candidates), store, vec, llm, reranker)
        hit1, rr10, rec8, ms = [], [], [], []
        for q in queries:
            t0 = time.perf_counter()
            hits, warnings = ret.search(q["q"], mode=mode, k=10)
            ms.append((time.perf_counter() - t0) * 1000)
            if warnings:
                print(f"FAIL: warning in {name}: {warnings}")
                return 3
            rel = [relevant(h, q["expect"]) for h in hits]
            first = rel.index(True) + 1 if True in rel else None
            hit1.append(first == 1)
            rr10.append(1 / first if first else 0.0)
            rec8.append(bool(first and first <= 8))
            per_query.setdefault(q["q"], {})[name] = first
        ms.sort()
        results[name] = {"hit@1": round(sum(hit1) / len(hit1), 3), "mrr@10": round(statistics.mean(rr10), 3),
                         "recall@8": round(sum(rec8) / len(rec8), 3), "p50_ms": round(ms[len(ms) // 2]),
                         "p95_ms": round(ms[int(len(ms) * 0.95) - 1])}
        langs = {}
        for q, h in zip(queries, hit1):
            langs.setdefault(q["lang"], []).append(h)
        results[name]["hit@1_by_lang"] = {k: f"{sum(v)}/{len(v)}" for k, v in sorted(langs.items())}

    print(f"\n{len(queries)} queries, {vec.size} chunks (dev machine numbers; latency = whole search call)")
    print(f"{'config':26} {'hit@1':>6} {'mrr@10':>7} {'rec@8':>6} {'p50ms':>6} {'p95ms':>6}  hit@1 by language")
    for name, r in results.items():
        print(f"{name:26} {r['hit@1']:6.3f} {r['mrr@10']:7.3f} {r['recall@8']:6.3f} {r['p50_ms']:6d} {r['p95_ms']:6d}  {r['hit@1_by_lang']}")
    print("\nqueries where the configs disagree (rank of first relevant hit, - = not in top 10):")
    for q, ranks in per_query.items():
        if len(set(ranks.values())) > 1:
            print("  " + " | ".join(f"{n.replace('hybrid+rerank ', 'rr ')}={r or '-'}" for n, r in ranks.items()) + f"  :: {q}")
    if out_path:
        json.dump({"results": results, "per_query": per_query}, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
