<#
.SYNOPSIS
  Builds an offline install bundle for another PC: app images + reranker model + SHA-256 manifest.
  The new PC then needs no internet for Docker images or the reranker (LM Studio models are copied separately).
  PowerShell 5.1:  .\scripts\setup\export-bundle.ps1 -Out E:\local-rag-bundle
#>
param([string]$Out = (Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path "bundle"))
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
New-Item -ItemType Directory -Force -Path $Out, (Join-Path $Out "models\mlateon") | Out-Null
foreach ($img in "local-rag:latest", "local-rag-gateway:latest", "local-rag-test:latest") {
  docker image inspect $img *> $null
  if ($LASTEXITCODE -ne 0) { throw "image $img missing: run 'docker compose build' and build the test image first (README, Verify)" }
}
Write-Host "saving images ..."
docker save local-rag:latest local-rag-gateway:latest local-rag-test:latest -o (Join-Path $Out "images.tar")
if ($LASTEXITCODE -ne 0) { throw "docker save failed" }
foreach ($f in "model_int8.onnx", "tokenizer.json", "onnx_config.json") {
  $src = Join-Path $repo "models\mlateon\$f"
  if (-not (Test-Path $src)) { throw "missing $src : run scripts\setup\get-models.ps1 first" }
  Copy-Item -Force $src (Join-Path $Out "models\mlateon\$f")
}
$ids = docker image inspect --format "{{index .RepoTags 0}} {{.Id}}" local-rag:latest local-rag-gateway:latest local-rag-test:latest
$ids | Set-Content -Encoding ASCII (Join-Path $Out "IMAGES.txt")
$lines = Get-ChildItem -Recurse -File $Out | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | ForEach-Object {
  "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.FullName.Substring($Out.Length + 1).Replace("\", "/")
}
$lines | Set-Content -Encoding ASCII (Join-Path $Out "SHA256SUMS.txt")
Write-Host "bundle ready in $Out"
Write-Host "On the new PC (from the project folder):  .\scripts\setup\import-bundle.ps1 -Bundle <path to this folder>"
