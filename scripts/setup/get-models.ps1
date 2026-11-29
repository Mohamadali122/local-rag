<#
.SYNOPSIS
  Downloads the mLateOn reranker (int8 ONNX + tokenizer) into .\models\mlateon and verifies SHA-256.
  Pinned to one Hugging Face commit so the bytes never change under you. Run once, with internet.
  The folder is mounted read-only into the app container (compose.yaml); the container itself stays offline.
#>
param([string]$Dest = (Join-Path $PSScriptRoot "..\..\models\mlateon"))
$ErrorActionPreference = "Stop"
$rev = "bbd883ae1fadb563056ff73b1061ae8172a3fcda"   # lightonai/mLateOn, 2026-10-05
$files = [ordered]@{
  "model_int8.onnx"  = "470c17cd1a6bc2fe2553126f23694ba4b9f76c8c811b863c6fbfa65445a70ac3"
  "tokenizer.json"   = "33b6ce1724e107a3298219a322b4c963fcfcb9c8661bd1f30189bdd0d36c4669"
  "onnx_config.json" = $null   # small git file, no LFS hash; checked by the app at load time
}
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
foreach ($name in $files.Keys) {
  $out = Join-Path $Dest $name
  $want = $files[$name]
  if ((Test-Path $out) -and $want -and ((Get-FileHash $out -Algorithm SHA256).Hash.ToLower() -eq $want)) {
    Write-Host "ok (cached) $name"; continue
  }
  Write-Host "downloading $name ..."
  & curl.exe -fL --retry 3 -o "$out.part" "https://huggingface.co/lightonai/mLateOn/resolve/$rev/$name"
  if ($LASTEXITCODE -ne 0) { throw "download failed: $name" }
  if ($want) {
    $got = (Get-FileHash "$out.part" -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $want) { Remove-Item "$out.part"; throw "SHA-256 mismatch for $name (got $got)" }
  }
  Move-Item -Force "$out.part" $out
  Write-Host "ok $name"
}
Write-Host "mLateOn ready in $((Resolve-Path $Dest).Path)"
