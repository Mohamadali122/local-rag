<#
.SYNOPSIS
  Retrieval benchmark (keyword / semantic / hybrid / hybrid + mLateOn rerank) on a labelled query set.
  Runs in the app image on the internal network with a throwaway index in /tmp; your real index is untouched.
  Needs: app images built, LM Studio running with the embedding model loaded, models\mlateon present
  (scripts\setup\get-models.ps1). Default data = the synthetic set in tests\fixtures (corpus + bench).
.EXAMPLE
  .\scripts\verification\retrieval-bench.ps1
  .\scripts\verification\retrieval-bench.ps1 -Queries C:\eval\my-queries.json -Extra C:\Users\me\Documents\Notes
#>
param([string]$Queries, [string]$Extra)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $Queries) { $Queries = Join-Path $root "tests\fixtures\bench\queries.json" }
$out = Join-Path $PSScriptRoot "last-retrieval-bench.json"
New-Item -ItemType File -Force -Path $out | Out-Null
$vols = @(
  "-v", "$root\tests\fixtures\corpus:/bench/sources/corpus:ro",
  "-v", "$root\tests\fixtures\bench\bench:/bench/sources/bench:ro",
  "-v", "$root\tests\fixtures\corpus-ar:/bench/sources/arabic:ro",
  "-v", "$((Resolve-Path $Queries).Path):/bench/queries.json:ro",
  "-v", "$root\scripts\verification\retrieval_bench.py:/bench/retrieval_bench.py:ro",
  "-v", "$($out):/bench/out.json")
if ($Extra) { $vols += @("-v", "$((Resolve-Path $Extra).Path):/bench/sources/extra:ro") }   # paths in queries: extra/<rel>
docker compose run --rm --no-deps -e RAG_DATA_DIR=/tmp/bench -e RAG_SOURCES_DIR=/bench/sources @vols rag `
  python /bench/retrieval_bench.py /bench/queries.json /bench/out.json
exit $LASTEXITCODE
