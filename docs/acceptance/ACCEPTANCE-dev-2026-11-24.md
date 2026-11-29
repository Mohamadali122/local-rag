# Acceptance report: dev machine, 2026-11-24 (dev)

**Verdict: NOT ACCEPTED (dev machine: procedure check only, not the target verdict)**  (8 criteria, 1 failed, 0 not run). Criteria: [../ACCEPTANCE.md](../ACCEPTANCE.md).

Machine: dev machine (specs omitted)

| # | Criterion | Result | Detail |
|---|---|---|---|
| A1 | Unit + security tests (offline) | PASS | 68 passed in 14.69s |
| A2 | Network boundary | PASS | 11/11 pass |
| A3 | Genuine offline run (Wi-Fi off) | FAIL | 11/12 pass, 0.8 days old; failed: LM Studio reachable + models loaded |
| A4 | Retrieval quality | PASS | rerank Hit@1 0.945 MRR 0.97; hybrid Hit@1 0.782; threshold 0.9 |
| A5 | Grounded answers | PASS | 6/6 correct + cited + no invalid citations |
| A6 | Answer latency (provisional) | PASS | warm first token p50 1.34 s (<= 5), cold 0.73 s (<= 30); warm total p50 2.29 s |
| A7 | Search latency (provisional) | PASS | hybrid+rerank p50 83 ms, p95 115 ms (<= 1000) |
| A8 | Memory | PASS | peak 758.3 MiB of 2048 MiB |

## Engine costs (not gated)
- mLateOn: 0.393 s per 518-token chunk on 2 threads (index-time, background); query encode 10.8 ms
- OCR: 2.39 s per scanned page; image 1.0 s
- Office parse: docx 0.32 s, xlsx 0.49 s, pptx 0.31 s (small test files)
- First scan estimate: about 6.6 min of reranker vectors per 1,000 chunks, plus OCR time for scans

## Answers
| question | correct | cited | invalid | first token s | total s |
|---|---|---|---|---|---|
| What is the internal phone extension for support during the employee portal outage? | True | True | 0 | 0.73 | 2.38 |
| ما هو رقم نموذج طلب العمل عن بعد؟ | True | True | 0 | 1.6 | 2.57 |
| كم تبلغ التكلفة السنوية لتراخيص البرمجيات المكتبية؟ | True | True | 0 | 1.53 | 2.27 |
| When will the email be migrated to the new server? | True | True | 0 | 1.27 | 1.84 |
| متى يعقد الاجتماع القادم للجنة تقنية المعلومات؟ | True | True | 0 | 1.34 | 2.29 |
| How much is the one-time home office setup allowance? | True | True | 0 | 1.29 | 2.43 |

Raw data: scripts\verification\last-profile.json, last-retrieval-bench.json, last-boundary-test.json, last-offline-smoke.json (2026-11-24).
