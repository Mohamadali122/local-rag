Retrieval benchmark set (synthetic, non-private). Run: scripts/verification/retrieval-bench.ps1
- Roots: `corpus` = tests/fixtures/corpus, `arabic` = tests/fixtures/corpus-ar (scanned PDF, image, DOCX, XLSX, PPTX,
  code, YAML), `bench` = tests/fixtures/bench/bench (hard negatives: same topic,
  different facts; long multi-chunk documents with facts placed late in a chunk; EN / AR / FR / code).
- queries.json: a hit is relevant when its file matches and its chunk text contains `contains`.
- Written before any reranker output was seen. It is small and written by the developer, so treat it as a
  smoke-level comparison, not a quality guarantee. Add real questions over your own files the same way.
