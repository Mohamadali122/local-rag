<#
.SYNOPSIS
  Performance profile of THIS machine (run it on the target laptop). Needs: stack up, LM Studio running with the
  chat and embedding models loaded, models\mlateon present. Takes about 5-10 minutes.
  Measures: engine costs (reranker per chunk, OCR per page, Office parsing), retrieval quality + search latency
  (retrieval-bench.ps1), and end-to-end answer latency (cold + warm, EN + AR) through the real API.
  For the answer test it uploads the Arabic test files to uploads/zz-profile and removes them afterwards.
  PowerShell 5.1:  .\scripts\verification\profile.ps1
#>
$ErrorActionPreference = 'Continue'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$base = 'http://127.0.0.1:8765'
$hdr = @{ 'X-RAG-Client' = '1' }
function Get-Json($path) { Invoke-RestMethod -UseBasicParsing -Uri ($base + $path) -TimeoutSec 60 }
$peak = 0
function Sample-Mem {
  $m = docker stats --no-stream --format '{{.MemUsage}}' local-rag-rag-1 2>$null
  if ($m -match '^([\d.]+)(MiB|GiB)') { $v = [double]$Matches[1]; if ($Matches[2] -eq 'GiB') { $v *= 1024 }; if ($v -gt $script:peak) { $script:peak = $v } }
}
$prof = [ordered]@{ time = (Get-Date -Format s); computer = $env:COMPUTERNAME }
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$prof.cpu = "$($cpu.Name.Trim()) ($($cpu.NumberOfCores) cores / $($cpu.NumberOfLogicalProcessors) threads)"
$prof.ram_gb = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) { $prof.gpu = (nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv,noheader) -join '; ' }

Write-Host '1/3 engine profile (reranker, OCR, Office) ...'
Push-Location $repo
$eng = docker compose run --rm --no-deps -v "$repo\tests\fixtures\corpus-ar:/bench/arabic:ro" -v "$repo\scripts\verification\profile_engine.py:/bench/profile_engine.py:ro" rag python /bench/profile_engine.py 2>$null | Select-Object -Last 1
Pop-Location
try { $prof.engine = $eng | ConvertFrom-Json } catch { $prof.engine = "failed: $eng" }

Write-Host '2/3 retrieval benchmark ...'
& (Join-Path $PSScriptRoot 'retrieval-bench.ps1') | Out-Host
$benchFile = Join-Path $PSScriptRoot 'last-retrieval-bench.json'
if (Test-Path $benchFile) { $prof.retrieval = (Get-Content -Raw -Encoding UTF8 $benchFile | ConvertFrom-Json).results }

Write-Host '3/3 answer latency (uploads test files, asks 6 questions, removes them) ...'
$h = Get-Json '/api/health'
if (-not ($h.model_server.llm_available -and $h.model_server.embed_available)) {
  $prof.answers = 'skipped: chat or embedding model not loaded in LM Studio'
} else {
  foreach ($f in Get-ChildItem -File (Join-Path $repo 'tests\fixtures\corpus-ar') | Where-Object { $_.Name -ne 'README.md' }) {
    $u = "$base/api/uploads?path=" + [uri]::EscapeDataString("zz-profile/" + $f.Name)
    Invoke-WebRequest -UseBasicParsing -Method Put -Uri $u -Headers $hdr -InFile $f.FullName -ContentType 'application/octet-stream' | Out-Null
  }
  Invoke-RestMethod -UseBasicParsing -Method Post -Uri "$base/api/scan" -Headers $hdr | Out-Null
  for ($i = 0; $i -lt 900; $i++) {   # wait (max 30 min) for indexing + reranker vectors, so answers are not measured against a backfill
    Start-Sleep -Seconds 2; Sample-Mem
    $h = Get-Json '/api/health'
    $rv = $h.reranker.vectors
    if (-not $h.scan.running -and ($h.roots -contains 'uploads') -and (-not $rv -or $rv.done -eq $rv.total)) { break }
  }
  if ($rv -and $rv.done -lt $rv.total) { $prof.backfill_incomplete = "$($rv.done)/$($rv.total) reranker vectors after 30 min: latency below is measured during the backfill" }
  $qs = @(
    @{ q = 'What is the internal phone extension for support during the employee portal outage?'; expect = '4455' },
    @{ q = 'ما هو رقم نموذج طلب العمل عن بعد؟'; expect = 'HR-12' },
    @{ q = 'كم تبلغ التكلفة السنوية لتراخيص البرمجيات المكتبية؟'; expect = '48' },
    @{ q = 'When will the email be migrated to the new server?'; expect = '15' },
    @{ q = 'متى يعقد الاجتماع القادم للجنة تقنية المعلومات؟'; expect = 'ديسمبر' },
    @{ q = 'How much is the one-time home office setup allowance?'; expect = '1500' })
  Write-Host '  idling 70 s first, so question 1 measures a cold start ...'
  Start-Sleep -Seconds 70
  $rows = @()
  foreach ($x in $qs) {
    $body = [Text.Encoding]::UTF8.GetBytes((@{ question = $x.q; history = @() } | ConvertTo-Json))
    $raw = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$base/api/chat" -Headers $hdr -ContentType 'application/json; charset=utf-8' -Body $body -TimeoutSec 600
    $text = [Text.Encoding]::UTF8.GetString($raw.RawContentStream.ToArray())
    $answer = ''; $done = $null
    foreach ($line in ($text -split "`n")) {
      if ($line.StartsWith('data: ')) {
        $ev = $line.Substring(6) | ConvertFrom-Json
        if ($ev.type -eq 'token') { $answer += $ev.text }
        if ($ev.type -eq 'done') { $done = $ev }
      }
    }
    Sample-Mem
    $rows += [pscustomobject]@{ question = $x.q; correct = ($answer -match [regex]::Escape($x.expect));
      cited = @($done.cited).Count -gt 0; invalid = @($done.invalid).Count; first_token_s = $done.timing.first_token_s;
      total_s = $done.timing.total_s; answer = $answer.Substring(0, [Math]::Min(160, $answer.Length)) }
  }
  $prof.answers = $rows
  Invoke-WebRequest -UseBasicParsing -Method Delete -Uri ("$base/api/uploads?path=" + [uri]::EscapeDataString('zz-profile')) -Headers $hdr | Out-Null
}
Sample-Mem
$prof.rag_peak_mem_mib = $peak
$prof | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 (Join-Path $PSScriptRoot 'last-profile.json')
if ($prof.answers -is [array]) { $prof.answers | Format-Table question, correct, cited, invalid, first_token_s, total_s -AutoSize -Wrap }
$prof.engine | Format-List
Write-Host "rag container peak memory: $peak MiB.  Saved scripts\verification\last-profile.json"
