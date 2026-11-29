# Local RAG — private, offline knowledge agent

Ask questions about files on your own PC. Answers come from a local LLM in LM Studio and cite the exact
file, page and line range. Nothing leaves the machine: the app container has no network route except
a fixed forward to LM Studio on `127.0.0.1`.

Status: feature-complete; target-laptop acceptance is pending. Measured numbers come from the development machine. What is verified and what is not: [docs/STATUS.md](docs/STATUS.md).

## Highlights
- **Private by construction.** The app container has no route to the internet; it reaches only a fixed forward to the local LLM. Source folders are mounted read-only. A network-boundary test script checks egress, ports and mounts.
- **Hybrid retrieval + CPU reranker.** Keyword (SQLite FTS5) and semantic (FAISS) results are fused with RRF, then reranked by mLateOn (late interaction, int8 ONNX, no GPU needed). On a 55-query benchmark (English, Arabic, French, code, cross-lingual) Hit@1 rises from 0.78 (hybrid) to **0.945** with the reranker, MRR 0.97.
- **Grounded answers.** Every answer cites file, page and line range, and a citation check rejects references to evidence that was not retrieved.
- **Multilingual documents.** Scanned PDFs and images are OCR'd (Arabic, English, French); DOCX, XLSX, PPTX and source code are parsed with structure-aware chunking.
- **Hostile-file hardening.** Parsers run in a sandbox with time and memory limits, zip-bomb and XML-entity guards, and the whole process group is killed on timeout.
- **Reproducible and offline-installable.** Hash-pinned dependencies, base images pinned by digest, an offline bundle for air-gapped installs, 68 tests, and an acceptance harness.
- **Runs on modest hardware.** Runs on a laptop with a 6 GB GPU and 16 GB RAM (with a 4B model). All numbers in this repo were measured on a development machine with more headroom (p50 search with rerank 83 ms, first answer token ~1.3 s).

Design decisions and trade-offs: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## How it works
```
Browser -> 127.0.0.1:8765 -> gateway (socat) -> rag (FastAPI, internal network, no internet)
                                                  rag -> gateway:1234 -> LM Studio on Windows 127.0.0.1:1234 (token auth)
Approved folders -> mounted READ-ONLY at /sources/<name> -> scanned every 5 min (+ "Rescan now")
SQLite (documents, chunks, FTS5, embeddings) = source of truth; FAISS = in-memory index rebuilt from it
Question -> keyword (FTS5) + semantic (FAISS) -> RRF fusion -> mLateOn rerank (CPU) -> evidence [S1..Sn] -> LLM -> citation check
Scanned PDFs / images -> Tesseract OCR (Arabic, English, French) in the parser sandbox
```

## Requirements
- Windows 10 22H2 or 11, with PowerShell 5.1 or later (all scripts are PowerShell).
- Docker Desktop (WSL2 backend).
- LM Studio with `lms` on the PATH, a chat model and an embedding model. 16 GB RAM; a GPU with 6 GB or more is recommended.

## One-time setup (PowerShell)
1. LM Studio: Developer tab -> Server Settings -> keep **Require Authentication** ON -> create an API token.
   Save it (token text only) to `secrets\lm_api_token.txt`.
2. Load models with fixed context (do not rely on JIT loading):
   ```powershell
   lms server start --port 1234          # binds 127.0.0.1 by default. Never use --bind 0.0.0.0
   lms load text-embedding-qwen3-embedding-0.6b --gpu max -y
   lms load qwen/qwen3.5-9b --gpu max -c 4096 --parallel 1 -y
   ```
   On a 6 GB GPU use a 4B model instead and set `LLM_MODEL` in `.env`.
3. `Copy-Item .env.example .env`, then download the reranker (once, needs internet; SHA-256 checked):
   ```powershell
   .\scripts\setup\get-models.ps1        # mLateOn int8 ONNX (~350 MB) -> .\models\mlateon (mounted read-only)
   docker compose build
   ```
4. Approve a folder (mounted read-only, container restarts, indexing starts by itself):
   ```powershell
   .\scripts\setup\add-source.ps1 -Name notes -Path "C:\Users\me\Documents\Notes"
   ```
   Tip: approve one broad parent folder once, then pick subfolders/files in the UI (step 5).
5. Open http://127.0.0.1:8765 → **Documents**:
   - **Choose what to index…** on a folder card: tick subfolders/files (nothing ticked = whole folder). No restart.
   - **Upload files / Upload a folder** or drag-and-drop: copies stored in the app (folder `uploads`). They do not follow later edits of the original.

## Daily use
- `docker compose up -d` / `docker compose down` (data persists in the `local-rag_ragdata` volume).
- Edit, add, rename or delete files normally. Changes are picked up on the next scan (default 300 s, `SCAN_INTERVAL_S`) or with **Rescan now**.
- `.\scripts\setup\add-source.ps1 -List`, `-Remove -Name notes`.

## Supported formats
- Markdown (heading-aware), plain text, HTML/XML (read as text, never parsed as markup).
- Source code and config, split at top-level definitions/sections with exact line numbers: Python, JS/TS, Go, Rust,
  Java/C#, C/C++, Ruby, PHP, shell, PowerShell, SQL, YAML, TOML/INI, JSON; CSV/TSV keep their header as context.
- PDF: text layer per page; pages that are scans are OCR'd (Tesseract, Arabic + English + French). Images
  (PNG, JPG, TIFF incl. multi-page, BMP, WebP) are OCR'd. Citations say "OCR" so you know the text was read from pixels.
- Word .docx (heading sections, tables, foot/endnotes), Excel .xlsx (each sheet, rows as "column: value", dates kept),
  PowerPoint .pptx (per slide: title, text, tables, speaker notes). Legacy .doc/.xls/.ppt are not supported.

## Answers and ranking
Keyword + semantic results are fused, then reranked by **mLateOn** (LightOn, multilingual late interaction, CPU,
int8 ONNX). Each chunk's token vectors are computed once in the background after indexing and stored in SQLite, so
a question costs ~50-100 ms extra. While the first backfill runs, searches say "reranker still preparing" and use the
fused order. Settings page: turn reranking off, change candidate counts, top-k, answer length, scan interval.

## Verify
```powershell
docker build -f docker/Dockerfile --target test -t local-rag-test .
docker run --rm --network none --read-only --tmpfs /tmp local-rag-test      # unit + security tests, offline
.\scripts\verification\net-boundary-test.ps1                              # egress, ports, read-only mounts
.\scripts\verification\discover.ps1                                       # environment report (run on target laptop)
.\scripts\verification\retrieval-bench.ps1                                # quality: keyword/semantic/hybrid/rerank, 55 queries
.\scripts\verification\profile.ps1                                        # this machine: OCR, reranker, answer latency, memory
.\scripts\verification\acceptance.ps1 -Role target                        # all of the above -> docs\acceptance\ report
```
Criteria: [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md). Run `offline-smoke.ps1` with Wi-Fi off before the acceptance run.

## Backup / restore (stop the app first so the SQLite WAL is checkpointed)
```powershell
docker compose stop rag
docker run --rm -v local-rag_ragdata:/d -v ${PWD}:/b alpine:3.20 tar czf /b/ragdata-backup.tgz -C /d .
docker compose start rag
# restore:
docker compose stop rag
docker run --rm -v local-rag_ragdata:/d -v ${PWD}:/b alpine:3.20 sh -c "rm -rf /d/* && tar xzf /b/ragdata-backup.tgz -C /d"
docker compose start rag
```
The index is fully rebuildable from the source folders; the backup only saves re-indexing time.

## Repository layout
| Path | Contents |
|---|---|
| `backend/app/` | FastAPI app, indexer, retrieval, reranker, answer pipeline, web UI (`static/`) |
| `docker/`, `compose.yaml` | Images (app, test, gateway) and the isolated network setup |
| `scripts/setup/` | Model download, source approval, offline bundle export/import |
| `scripts/verification/` | Network-boundary test, offline smoke, benchmark, profile, acceptance |
| `tests/` | Unit and security tests, plus fixture corpora (English, Arabic, French) |
| `docs/` | Architecture and threat model, acceptance criteria, status |

## License
[MIT](LICENSE)
