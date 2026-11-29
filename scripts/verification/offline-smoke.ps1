<#
.SYNOPSIS
  Offline acceptance smoke test. Run with Wi-Fi/Ethernet DISABLED, LM Studio running with models loaded,
  and the demo folder approved (add-source.ps1 -Name demo -Path <repo>\tests\fixtures\corpus).
  PowerShell 5.1:  .\scripts\verification\offline-smoke.ps1
  Writes one probe file into tests\fixtures\corpus, then removes it.
#>
$ErrorActionPreference = 'Continue'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$base = 'http://127.0.0.1:8765'
$hdr = @{ 'X-RAG-Client' = '1' }
$results = @()
function Add-Result($name, $pass, $detail) {
    $script:results += [pscustomobject]@{ Check = $name; Result = $(if ($pass) { 'PASS' } else { 'FAIL' }); Detail = "$detail" }
}
function Get-Json($path) { Invoke-RestMethod -UseBasicParsing -Uri ($base + $path) -TimeoutSec 60 }
function Wait-Scan($since) {
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 2
        $h = Get-Json '/api/health'
        if (-not $h.scan.running -and $h.scan.last_finished -gt $since) { return $h.scan.last_report }
    }
    return $null
}
function Get-UnixNow { [double]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) / 1000 }

# 1. Host has no internet
$net = $false
try { $c = New-Object Net.Sockets.TcpClient; $net = $c.ConnectAsync('1.1.1.1', 443).Wait(3000) -and $c.Connected; $c.Close() } catch { }
$dns = $true
try { [Net.Dns]::GetHostAddresses('example.com') | Out-Null } catch { $dns = $false }
Add-Result 'host internet disconnected' ((-not $net) -and (-not $dns)) "tcp1.1.1.1=$net dns=$dns"

# 2. Images are local; stack starts without pulling
$imgs = docker image ls --format '{{.Repository}}:{{.Tag}}' 2>&1 | Out-String
Add-Result 'images present locally' (($imgs -match 'local-rag:latest') -and ($imgs -match 'local-rag-gateway:latest')) ''
Push-Location $repo
$up = docker compose up -d --pull never 2>&1 | Out-String
Pop-Location
Add-Result 'compose up --pull never' ($LASTEXITCODE -eq 0) ($up.Trim() -split "`n" | Select-Object -Last 1)
Start-Sleep -Seconds 10

# 3. App + LM Studio health
try { $h = Get-Json '/api/health' } catch { $h = $null }
Add-Result 'web app responds' ($h -ne $null) ''
Add-Result 'LM Studio reachable + models loaded' ($h -and $h.model_server.ok -and $h.model_server.llm_available -and $h.model_server.embed_available) ($h.model_server | ConvertTo-Json -Compress)
Add-Result 'demo folder approved' ($h -and ($h.roots -contains 'demo')) ($h.roots -join ',')

# 4. Index a NEW document offline
$probe = Join-Path $repo 'tests\fixtures\corpus\offline-probe.md'
$token = 'OFFLINE' + (Get-Random -Minimum 100000 -Maximum 999999)
$since = Get-UnixNow
[IO.File]::WriteAllText($probe, "# Offline probe`nThe offline verification code is $token and the backup window is 02:00 to 03:00.`n", (New-Object Text.UTF8Encoding($false)))
Invoke-RestMethod -UseBasicParsing -Method Post -Uri "$base/api/scan" -Headers $hdr | Out-Null
$rep = Wait-Scan $since
Add-Result 'new document indexed offline (embeddings generated)' ($rep -and $rep.indexed -ge 1 -and -not $rep.aborted) ($rep | ConvertTo-Json -Compress)

# 4b. Reranker vectors. A big folder's first backfill can take hours; until it is done searches skip reranking with a
#     warning, which is not a defect but would fail the warning-free checks below. Wait (max 30 min) and say so.
$rv = $null
for ($i = 0; $i -lt 900; $i++) {
    $h = Get-Json '/api/health'; $rv = $h.reranker.vectors
    if (-not $rv -or $rv.done -ge $rv.total) { break }
    Start-Sleep -Seconds 2
}
Add-Result 'reranker vectors ready' ((-not $rv) -or ($rv.done -ge $rv.total)) $(if ($rv) { "$($rv.done)/$($rv.total) chunks; if incomplete, wait until the Status page shows them done, then re-run" } else { 'reranker off' })

# 5. Retrieval modes
$kw = Get-Json "/api/search?mode=keyword&q=$token"
Add-Result 'keyword search finds probe' ($kw.results.Count -ge 1 -and $kw.results[0].path -eq 'offline-probe.md') "$($kw.ms) ms"
$sem = Get-Json ('/api/search?mode=semantic&q=' + [uri]::EscapeDataString('when does the backup window run'))
Add-Result 'semantic search works' (($sem.results | Where-Object { $_.path -eq 'offline-probe.md' }) -ne $null -and $sem.warnings.Count -eq 0) "$($sem.ms) ms"

# 6. Grounded answer with valid citations
$body = @{ question = "What is the offline verification code?"; history = @() } | ConvertTo-Json
$raw = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$base/api/chat" -Headers $hdr -ContentType 'application/json' -Body $body -TimeoutSec 600
$text = [Text.Encoding]::UTF8.GetString($raw.RawContentStream.ToArray())
$answer = ''; $done = $null; $sources = @()
foreach ($line in ($text -split "`n")) {
    if ($line.StartsWith('data: ')) {
        $ev = $line.Substring(6) | ConvertFrom-Json
        if ($ev.type -eq 'token') { $answer += $ev.text }
        if ($ev.type -eq 'sources') { $sources = $ev.sources }
        if ($ev.type -eq 'done') { $done = $ev }
    }
}
$probeLabels = @($sources | Where-Object { $_.path -eq 'offline-probe.md' } | ForEach-Object { [int]$_.label.Substring(1) })
$citedProbe = @($done.cited | Where-Object { $probeLabels -contains $_ }).Count -gt 0
Add-Result 'LM Studio answered offline' ($answer -match $token) ($answer.Substring(0, [Math]::Min(160, $answer.Length)))
Add-Result 'citation points to indexed probe file' ($citedProbe -and $done.invalid.Count -eq 0) "cited=$($done.cited -join ',') invalid=$($done.invalid -join ',')"

# 7. Clean up probe, deletion sync
$since = Get-UnixNow
Remove-Item -LiteralPath $probe
Invoke-RestMethod -UseBasicParsing -Method Post -Uri "$base/api/scan" -Headers $hdr | Out-Null
$rep = Wait-Scan $since
$kw2 = Get-Json "/api/search?mode=keyword&q=$token"
Add-Result 'deleted file disappears from search' ($kw2.results.Count -eq 0) ($rep | ConvertTo-Json -Compress)

$results | Format-Table -AutoSize -Wrap
$fail = @($results | Where-Object { $_.Result -eq 'FAIL' }).Count
Write-Host ("{0} checks, {1} failed. Also run net-boundary-test.ps1 (egress, read-only mounts, ports)." -f $results.Count, $fail)
$out = [pscustomobject]@{ time = (Get-Date -Format s); results = $results }
$out | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 (Join-Path $PSScriptRoot 'last-offline-smoke.json')
