<#
.SYNOPSIS
  P6 acceptance run: unit/security tests, network boundary, last offline smoke, retrieval benchmark, profile
  (answers, latency, memory). Writes docs\acceptance\ACCEPTANCE-<role>-<date>.md. Criteria: docs\ACCEPTANCE.md.
  Run offline-smoke.ps1 with Wi-Fi off first (A3). PowerShell 5.1:  .\scripts\verification\acceptance.ps1 -Role target
#>
param([ValidateSet('target', 'dev')][string]$Role = 'target',
      [double]$MinHit1 = 0.90, [double]$MaxWarmFirstTokenS = 5, [double]$MaxColdFirstTokenS = 30,
      [double]$MaxSearchP95Ms = 1000, [double]$MaxMemFraction = 0.90, [int]$MaxSmokeAgeDays = 14)
$ErrorActionPreference = 'Continue'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$rows = @()
function Add-Row($id, $name, $pass, $detail) {
  $script:rows += [pscustomobject]@{ Id = $id; Criterion = $name; Result = $(if ($pass -eq $null) { 'NOT RUN' } elseif ($pass) { 'PASS' } else { 'FAIL' }); Detail = "$detail" }
}

Write-Host 'A1 tests ...'
$t = docker run --rm --network none --read-only --tmpfs /tmp local-rag-test 2>&1 | Out-String
$tl = ($t.Trim() -split "`n")[-1]
Add-Row 'A1' 'Unit + security tests (offline)' (($LASTEXITCODE -eq 0) -and ($tl -match 'passed') -and ($tl -notmatch 'failed')) $tl

Write-Host 'A2 network boundary ...'
& (Join-Path $PSScriptRoot 'net-boundary-test.ps1') | Out-Null
$b = Get-Content -Raw (Join-Path $PSScriptRoot 'last-boundary-test.json') | ConvertFrom-Json
$bf = @($b | Where-Object { $_.Result -ne 'PASS' })
Add-Row 'A2' 'Network boundary' ($bf.Count -eq 0) ("{0}/{1} pass{2}" -f (@($b).Count - $bf.Count), @($b).Count, $(if ($bf.Count) { '; failed: ' + (($bf | ForEach-Object { $_.Check }) -join '; ') } else { '' }))

$smokeFile = Join-Path $PSScriptRoot 'last-offline-smoke.json'
if (Test-Path $smokeFile) {
  $s = Get-Content -Raw $smokeFile | ConvertFrom-Json
  $age = ((Get-Date) - [datetime]$s.time).TotalDays
  $sf = @($s.results | Where-Object { $_.Result -ne 'PASS' })
  Add-Row 'A3' 'Genuine offline run (Wi-Fi off)' (($sf.Count -eq 0) -and ($age -le $MaxSmokeAgeDays)) ("{0}/{1} pass, {2:N1} days old{3}" -f (@($s.results).Count - $sf.Count), @($s.results).Count, $age, $(if ($sf.Count) { '; failed: ' + (($sf | ForEach-Object { $_.Check }) -join '; ') } else { '' }))
} else { Add-Row 'A3' 'Genuine offline run (Wi-Fi off)' $null 'run offline-smoke.ps1 with Wi-Fi off first' }

Write-Host 'profile (includes retrieval benchmark and answers) ...'
& (Join-Path $PSScriptRoot 'profile.ps1') | Out-Null
$p = Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot 'last-profile.json') | ConvertFrom-Json
$rr = $p.retrieval.'hybrid+rerank c20'; $hy = $p.retrieval.hybrid
if ($rr) { Add-Row 'A4' 'Retrieval quality' (($rr.'hit@1' -ge $MinHit1) -and ($rr.'hit@1' -ge $hy.'hit@1')) ("rerank Hit@1 {0} MRR {1}; hybrid Hit@1 {2}; threshold {3}" -f $rr.'hit@1', $rr.'mrr@10', $hy.'hit@1', $MinHit1) }
else { Add-Row 'A4' 'Retrieval quality' $false 'benchmark did not produce results' }
if ($p.answers -is [array]) {
  $a = @($p.answers)
  $ok = @($a | Where-Object { $_.correct -and $_.cited -and $_.invalid -eq 0 }).Count
  Add-Row 'A5' 'Grounded answers' ($ok -eq $a.Count) "$ok/$($a.Count) correct + cited + no invalid citations"
  $cold = [double]$a[0].first_token_s
  $warm = @($a | Select-Object -Skip 1 | ForEach-Object { [double]$_.first_token_s } | Sort-Object)
  $p50 = $warm[[int][math]::Floor($warm.Count / 2)]
  $tot = @($a | Select-Object -Skip 1 | ForEach-Object { [double]$_.total_s } | Sort-Object)
  Add-Row 'A6' 'Answer latency (provisional)' (($p50 -le $MaxWarmFirstTokenS) -and ($cold -le $MaxColdFirstTokenS)) ("warm first token p50 {0} s (<= {1}), cold {2} s (<= {3}); warm total p50 {4} s" -f $p50, $MaxWarmFirstTokenS, $cold, $MaxColdFirstTokenS, $tot[[int][math]::Floor($tot.Count / 2)])
} else { Add-Row 'A5' 'Grounded answers' $false "$($p.answers)"; Add-Row 'A6' 'Answer latency (provisional)' $null 'answers not run' }
if ($rr) { Add-Row 'A7' 'Search latency (provisional)' ($rr.p95_ms -le $MaxSearchP95Ms) ("hybrid+rerank p50 {0} ms, p95 {1} ms (<= {2})" -f $rr.p50_ms, $rr.p95_ms, $MaxSearchP95Ms) }
$limitMiB = 2048
Add-Row 'A8' 'Memory' ($p.rag_peak_mem_mib -gt 0 -and $p.rag_peak_mem_mib -lt $MaxMemFraction * $limitMiB) ("peak {0} MiB of {1} MiB" -f $p.rag_peak_mem_mib, $limitMiB)

$date = Get-Date -Format 'yyyy-MM-dd'
$dir = Join-Path $repo 'docs\acceptance'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$file = Join-Path $dir "ACCEPTANCE-$Role-$date.md"
$fail = @($rows | Where-Object { $_.Result -eq 'FAIL' }).Count
$notrun = @($rows | Where-Object { $_.Result -eq 'NOT RUN' }).Count
$verdict = if ($fail) { 'NOT ACCEPTED' } elseif ($notrun) { 'INCOMPLETE' } else { 'ACCEPTED' }
if ($Role -eq 'dev') { $verdict += ' (dev machine: procedure check only, not the target verdict)' }
$e = $p.engine
$md = @("# Acceptance report: $Role machine, $date", '',
  "**Verdict: $verdict**  ($($rows.Count) criteria, $fail failed, $notrun not run). Criteria: [../ACCEPTANCE.md](../ACCEPTANCE.md).", '',
  "Machine: $($p.ram_gb) GB RAM (hardware names and hostname are deliberately not recorded)", '',
  '| # | Criterion | Result | Detail |', '|---|---|---|---|')
$md += $rows | ForEach-Object { "| $($_.Id) | $($_.Criterion) | $($_.Result) | $($_.Detail -replace '\|', '/') |" }
$md += @('', '## Engine costs (not gated)',
  "- mLateOn: $($e.rerank_s_per_chunk) s per $($e.rerank_doc_tokens)-token chunk on $($e.threads) threads (index-time, background); query encode $($e.rerank_query_ms) ms",
  "- OCR: $($e.ocr_s_per_page) s per scanned page; image $($e.ocr_image_s) s",
  "- Office parse: docx $($e.docx_s) s, xlsx $($e.xlsx_s) s, pptx $($e.pptx_s) s (small test files)",
  "- First scan estimate: about $([math]::Round(1000 * $e.rerank_s_per_chunk / 60, 1)) min of reranker vectors per 1,000 chunks, plus OCR time for scans",
  '', '## Answers', '| question | correct | cited | invalid | first token s | total s |', '|---|---|---|---|---|---|')
if ($p.answers -is [array]) { $md += $p.answers | ForEach-Object { "| $($_.question) | $($_.correct) | $($_.cited) | $($_.invalid) | $($_.first_token_s) | $($_.total_s) |" } }
$md += @('', "Raw data: scripts\verification\last-profile.json, last-retrieval-bench.json, last-boundary-test.json, last-offline-smoke.json ($date).")
[IO.File]::WriteAllLines($file, $md, (New-Object Text.UTF8Encoding($false)))
$rows | Format-Table -AutoSize -Wrap
Write-Host "$verdict -> $file"
