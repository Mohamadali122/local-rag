# Project status

**Feature-complete (phases 1–6), not yet formally accepted.** The deciding acceptance run has to happen on the target
laptop (`acceptance.ps1 -Role target`); criteria are in [ACCEPTANCE.md](ACCEPTANCE.md).

| Item | State |
|---|---|
| Target laptop (6 GB GPU) | Stack installed and ran there (author-reported). No acceptance report was recorded, so nothing is measured on it yet. |
| Dev-machine acceptance run, 2026-11-24 | 7/8 pass; A3 failed because it still saw the older 11/12 smoke run. Report: [acceptance/ACCEPTANCE-dev-2026-11-24.md](acceptance/ACCEPTANCE-dev-2026-11-24.md) |
| Offline smoke (Wi-Fi off), dev machine, 2026-11-24 12:39 | **13/13 pass** (offline indexing, reranker vectors, keyword + semantic search, cited answer, deletion), so A3 now passes on the dev machine. Repeat on the target before its acceptance run. |

Dev machine: 8 GB GPU, 16 GB RAM, Docker Desktop 4.98, WSL2 capped at 4 GB / 4 CPUs, LM Studio
with `qwen/qwen3.5-9b` Q4_K_M and `Qwen3-Embedding-0.6B` Q8_0. All numbers below are from this machine unless stated.

## What was built (phases 2–6, verified on the dev machine, 2026-11-24)
| Phase | What | Evidence |
|---|---|---|
| P2 reranker | mLateOn (LightOn, Apache-2.0) as **int8 ONNX on CPU** (onnxruntime + tokenizers, no torch). Token vectors stored per chunk in SQLite (int8 x127), filled by a background backfill, reused for unchanged chunks on edit, cleared when the model/settings change | 50+ unit tests; token counts match the model card (10/20 tokens) and the ranking matches its fp32 scores |
| P2 benchmark | `retrieval-bench.ps1`: 55 queries (EN, AR, FR, code, cross-lingual) on 3 roots incl. hard negatives, long docs, and the Arabic Office/OCR set | Hit@1 keyword 0.800, semantic 0.855, hybrid 0.782, **hybrid + rerank (20) 0.945**, MRR 0.970; English/French questions over Arabic docs 1/6 -> 6/6 |
| P3 formats | OCR (Tesseract 5.5, tessdata_best ara/eng/fra, pinned + SHA-256) for scanned PDF pages and images; DOCX/XLSX/PPTX (stdlib zip + defusedxml, openpyxl); structure-aware code/config splitting | Arabic fixture set (`tests/fixtures/corpus-ar`) parsed with the expected facts; OCR'd Arabic scan near-verbatim |
| P3 sandbox | progress heartbeat (idle timeout per page) + total cap (`PARSE_MAX_S`), RLIMIT_AS 1.5 GB for parser + OCR, zip-bomb guard, XML entities refused; a timeout kills the whole process group (a security review on 2026-11-24 found tesseract was orphaned before) | tests: bomb, entity, not-a-zip, total cap, no orphaned tesseract (fails on the old code) |
| P4 UI | Settings page (tuning knobs only, validated, stored in SQLite, applied live); Status dashboard (container memory/CPU from cgroup, storage, index by parser, reranker progress, scanner, latency p50/p95, LM Studio loaded models). UI files sent with `Cache-Control: no-cache` | tests + browser screenshots |
| P5 hardening | pip `--require-hashes` (app + test deps), base images pinned by digest, onnxruntime telemetry off, parser memory limit; offline bundle `export-bundle.ps1` / `import-bundle.ps1` with SHA-256 manifest; `profile.ps1` for the target | builds with hashes; 68 tests pass |
| P6 acceptance | criteria in [ACCEPTANCE.md](ACCEPTANCE.md); `acceptance.ps1` runs everything and writes `docs/acceptance/ACCEPTANCE-<role>-<date>.md` | dev run done (procedure check) |

## Verified (with evidence)
| Area | Result | How |
|---|---|---|
| Unit + security tests | 68 passed | `docker run --network none ... local-rag-test` (offline, read-only rootfs) |
| Container egress | blocked (raw IP, DNS, direct host) | `net-boundary-test.ps1`, 11/11 pass |
| LM Studio path | only via gateway; LM Studio bound to 127.0.0.1, token auth on | `net-boundary-test.ps1` |
| UI / LM Studio ports | loopback only; refused on all 5 non-loopback IPv4 addresses incl. Wi-Fi | `net-boundary-test.ps1` |
| Source mounts | read-only (write denied inside container) | `net-boundary-test.ps1` |
| App process | uid 10001, read-only rootfs, cap_drop ALL, no-new-privileges | `net-boundary-test.ps1` / `compose.yaml` |
| CSRF / DNS-rebinding guard | POST without header 403; foreign Host 400 | tests + boundary script |
| Auto-sync via Windows bind mount | add, edit, rename (no re-embed), delete all reflected after a scan | live test |
| Timer-driven scan (no manual trigger) | new file searchable 17 s after write, deletion gone in 30 s (interval set to 30 s for the test) | live test |
| Restart persistence | index reloaded from SQLite after container recreate; files unchanged | live |
| Backup / restore | stop, tar, restore into scratch volume, integrity_check ok, 8 docs / 9 embedded chunks | live round-trip |
| Broken files | recorded once, skipped until the file or pipeline changes | tests |
| Search queries not logged | access log off; marker query absent from logs | live |
| Version-stamp reindex | a parser change triggered an automatic reindex of all files | live (8 files in 3.3 s) |
| Hybrid retrieval | exact identifier, Arabic, French, filename queries rank the right file first | live + tests |
| Grounded answers | correct, cited answers in EN / AR / FR and over code | live, 6 questions |
| Prompt injection | injected instructions reported, not obeyed; fake `[S42]` citation stripped | live + tests |
| Missing evidence | model said "could not find" for an off-corpus question | live |
| Embedding sanity | paraphrase 0.73 vs unrelated 0.22; Arabic to English 0.71 | live probe |
| Health check reports *loaded* models | uses LM Studio `/api/v0/models` state; live result matched `lms ps` | tests + live |
| UI: choose what to index | ticked 1 folder, 8 files became 2; reset, back to 8 | live (browser) + tests |
| UI: upload + remove | uploaded file indexed and found by keyword search; removed, gone from index | live + tests |
| Offline smoke (Wi-Fi off) | 13/13 pass on 2026-11-24 (an earlier run was 11/12: the embedding model was not loaded at check time and LM Studio loaded it on demand) | `offline-smoke.ps1` |

## Measured performance (dev machine)
- **Search:** hybrid + rerank p50 83 ms / p95 115 ms; keyword-only about 1–10 ms; plain hybrid 30–170 ms.
- **Reranker:** 0.39 s per 518-token chunk at index time (single sequence, see [ARCHITECTURE.md](ARCHITECTURE.md)); query encode about 11 ms. First scan of a large folder costs about 6.6 min of background reranker work per 1,000 chunks; search keeps working in the meantime, without rerank until ready.
- **OCR:** about 2.4–2.8 s per scanned A4 page at 300 dpi; a screenshot-size image about 1 s.
- **Answers (9B model, warm):** first token about 1.3 s, total about 2.3 s; 6/6 correct with valid citations (EN + AR, from OCR'd PDF, PNG, DOCX, XLSX, PPTX). Generation about 42 tok/s; prefill of a ~4k-token prompt about 5.5 s.
- **Memory:** app container peak 653–758 MiB of 2 GiB during profile + backfill.
- **Idle latency spike:** the first request after about a minute idle took 17–21 s (3–5 s warm) with 8 evidence blocks and about 940 prompt tokens. The cause is not the app or model reasoning (0 reasoning tokens measured). VRAM was 7.7 / 8.1 GB with both models loaded; most likely Windows (WDDM) paging GPU memory or a GPU power-state ramp. A smaller model (4B) should leave headroom (unverified).
- Indexing the 8-file demo corpus took 3.3–19.8 s (the first run includes warm-up).

## Known limitations and open items

**Target hardware**
- Target-laptop acceptance has never been run. The A6/A7 latency thresholds are provisional (set from dev numbers); confirm them after the first target run.
- Hardware, 4B model choice and VRAM budget on 6 GB are unverified. Run `scripts\verification\discover.ps1` there.
- Repeat the offline smoke run on the target before its acceptance run.

**Retrieval and answer quality**
- Plain hybrid (RRF) ranks worse than semantic alone on cross-lingual questions (0.782 vs 0.855 Hit@1): weak keyword matches crowd out a rank-1 semantic hit. The reranker recovers it (0.945), but with reranking off the fusion itself is the weak point. Candidate fixes: weighted RRF or stopword filtering; needs its own benchmarked change.
- Two Arabic questions on the OCR'd scan rank the right chunk 2nd after reranking (the XLSX row "صيانة الخوادم" wins); answers are still correct because both are in the evidence.
- The benchmark set is synthetic and written by the developer: a smoke-level comparison, not a quality guarantee. Add real questions over real files (`retrieval-bench.ps1 -Queries ... -Extra <folder>`).
- The no-evidence gate before the LLM is weak: stopwords produce keyword hits, so the model (not the app) decides "not found".
- Multi-turn: stale `[S#]` labels are stripped from history (tested), but follow-up questions retrieve on the current question only ("what about the second one?" may retrieve poorly). Multi-turn quality has not been evaluated.

**Formats**
- OCR is good on clean print; handwriting, low-resolution photos and complex layouts are not tested. Tesseract occasionally confuses ي/ب (ريال read as ربال) and reads Arabic commas as ؛.
- TIFF (incl. multi-page) and WebP: libtiff 4.7 / libwebp 1.5 are linked into Tesseract in the image, but no real TIFF/WebP file was tested end to end.
- XLSX formulas are indexed by their cached value only; a sheet saved by a tool that writes no cached values shows empty totals.

**Operations**
- **LM Studio port 1234 was found bound to 0.0.0.0** (reachable on the LAN, token still required) on 2026-11-23 after a server restart. Turn "Serve on Local Network" off; `net-boundary-test.ps1` flags it.
- "Upload files" was tested in a browser with the real file chooser. "Upload a folder", drag-and-drop and the "Index whole folder" button were not browser-tested (they share code paths with tested ones).
- Ticking a folder that was previously unticked re-embeds all its files (slow on big folders).
- If a ticked folder is renamed or moved on disk, its selection points nowhere and its files drop out of the index on the next scan (source files untouched). Re-tick it under the new name.
- OneDrive-backed folders: online-only files are downloaded when read and fail offline (`add-source.ps1` warns).
- The first scan of a large tree hashes and embeds everything through Docker Desktop file sharing and shares the GPU with chat; expect it to take a while. Not yet measured on a real folder.
- One unexplained HTTP 400 from LM Studio embeddings during first use; not reproduced since.
- Host-side telemetry and update traffic of LM Studio and Docker Desktop was not inspected (the container side is isolated).
- Supply chain: Python deps are hash-pinned and base images digest-pinned; Debian packages (tesseract) and alpine socat come from the distro at build time (the offline bundle freezes the built result).

## Not built (deliberately)
- GPU/VRAM in the dashboard: the container cannot see the GPU by design; VRAM stays in `discover.ps1` on the host.
- Model names, endpoints and limits in the Settings page: `.env`-only by design (a browser page must not redirect traffic or loosen limits).
- Legacy .doc/.xls/.ppt, handwriting OCR, LM Studio-side reranking.
