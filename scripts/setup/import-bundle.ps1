<#
.SYNOPSIS
  Installs an offline bundle made by export-bundle.ps1: verifies every SHA-256, loads the images, copies the
  reranker model into .\models\mlateon. Works with no internet. PowerShell 5.1:
  .\scripts\setup\import-bundle.ps1 -Bundle E:\local-rag-bundle
#>
param([Parameter(Mandatory = $true)][string]$Bundle)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$sums = Join-Path $Bundle "SHA256SUMS.txt"
if (-not (Test-Path $sums)) { throw "not a bundle: $sums missing" }
$bad = 0
foreach ($line in Get-Content $sums) {
  $want, $rel = $line -split "  ", 2
  $p = Join-Path $Bundle $rel
  $got = if (Test-Path $p) { (Get-FileHash $p -Algorithm SHA256).Hash.ToLower() } else { "missing" }
  if ($got -ne $want) { Write-Warning "checksum mismatch: $rel ($got)"; $bad++ }
}
if ($bad) { throw "$bad file(s) failed verification; copy the bundle again" }
Write-Host "checksums ok"
docker load -i (Join-Path $Bundle "images.tar")
if ($LASTEXITCODE -ne 0) { throw "docker load failed (is Docker Desktop running?)" }
foreach ($l in Get-Content (Join-Path $Bundle "IMAGES.txt")) {
  $tag, $id = $l -split " ", 2
  $have = docker image inspect --format "{{.Id}}" $tag
  if ($have -ne $id) { throw "image $tag has id $have, expected $id" }
}
New-Item -ItemType Directory -Force -Path (Join-Path $repo "models\mlateon") | Out-Null
Copy-Item -Force (Join-Path $Bundle "models\mlateon\*") (Join-Path $repo "models\mlateon")
Write-Host "images loaded and verified; reranker model in models\mlateon. Next: configure LM Studio."
