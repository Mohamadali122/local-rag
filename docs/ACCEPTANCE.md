# Acceptance criteria

`scripts\verification\acceptance.ps1` runs every check below on the machine it runs on and writes
`docs\acceptance\ACCEPTANCE-<role>-<date>.md`. **The deciding run is the one on the target laptop**
(6 GB GPU, 16 GB RAM). A run on the dev machine proves the procedure, not the target numbers.

| # | Criterion | Threshold | Source |
|---|---|---|---|
| A1 | Unit + security tests | all pass, offline (`--network none`, read-only rootfs) | test image |
| A2 | Network boundary | all checks pass (no egress, no DNS, loopback-only ports, read-only mounts, CSRF) | net-boundary-test.ps1 |
| A3 | Genuine offline run | all checks pass (13, incl. reranker vectors ready), run with Wi-Fi off, not older than 14 days | offline-smoke.ps1 (run separately) |
| A4 | Retrieval quality | hybrid + mLateOn (20 candidates) Hit@1 >= 0.90 and >= plain hybrid | retrieval-bench.ps1 (55 queries, EN/AR/FR/code, scanned PDF, image, Office) |
| A5 | Grounded answers | 6/6 correct, every answer cited, 0 invalid citations (EN + AR, OCR and Office sources) | profile.ps1 |
| A6 | Answer latency | warm first token p50 <= 5 s, cold first token <= 30 s | profile.ps1 |
| A7 | Search latency | hybrid + rerank p95 <= 1000 ms | retrieval-bench.ps1 |
| A8 | Memory | app container peak < 90 % of its 2 GiB limit during the profile | profile.ps1 |

A6 and A7 are **provisional**: set from dev-machine numbers (warm first token about 2 s, search p95 about 120 ms) with
headroom for the slower target. Confirm or change them after the first target run; the thresholds are parameters at
the top of acceptance.ps1.

Not gated, reported for planning: reranker seconds per chunk and OCR seconds per page (first-scan time of a large
folder is roughly chunks x reranker s/chunk in the background, plus pages x OCR s/page for scans).
