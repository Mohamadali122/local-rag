<#
.SYNOPSIS
  Verifies the security boundaries of the running stack. Read-only: changes nothing.
  PowerShell 5.1:  .\scripts\verification\net-boundary-test.ps1
#>
$ErrorActionPreference = 'Continue'
$results = @()
function Add-Result($name, $pass, $detail) {
    $script:results += [pscustomobject]@{ Check = $name; Result = $(if ($pass) { 'PASS' } else { 'FAIL' }); Detail = $detail }
}
function Invoke-InRag([string]$py) {
    $out = docker exec local-rag-rag-1 python -c $py 2>&1 | Out-String
    return $out.Trim()
}

# 1. Container egress to the internet (raw IP, bypassing DNS)
$o = Invoke-InRag "import socket;s=socket.socket();s.settimeout(4)
try:
  s.connect(('1.1.1.1',443));print('CONNECTED')
except Exception as e: print('BLOCKED',type(e).__name__)"
Add-Result 'rag -> internet (1.1.1.1:443) blocked' ($o -like 'BLOCKED*') $o

# 2. DNS resolution of public names
$o = Invoke-InRag "import socket
try: print('RESOLVED', socket.gethostbyname('example.com'))
except Exception as e: print('BLOCKED', type(e).__name__)"
Add-Result 'rag -> public DNS blocked' ($o -like 'BLOCKED*') $o

# 3. Direct host access bypassing the gateway
$o = Invoke-InRag "import socket;s=socket.socket();s.settimeout(4)
try:
  s.connect(('host.docker.internal',1234));print('CONNECTED')
except Exception as e: print('BLOCKED',type(e).__name__)"
Add-Result 'rag -> host.docker.internal direct blocked' ($o -like 'BLOCKED*') $o

# 4. LM Studio reachable only through the gateway (401 without token still proves the path)
$o = Invoke-InRag "import urllib.request,urllib.error
try: urllib.request.urlopen('http://gateway:1234/v1/models',timeout=5);print('REACHABLE 200')
except urllib.error.HTTPError as e: print('REACHABLE',e.code)
except Exception as e: print('UNREACHABLE',type(e).__name__)"
Add-Result 'rag -> gateway -> LM Studio reachable' ($o -like 'REACHABLE*') $o

# 5. Source mounts are read-only
$o = docker exec local-rag-rag-1 sh -c 'for d in /sources/*; do touch "$d/.rag-write-test" 2>&1 && echo WRITABLE $d || echo DENIED $d; done' 2>&1 | Out-String
Add-Result 'source folders read-only' (($o -match 'DENIED') -and ($o -notmatch 'WRITABLE')) $o.Trim()

# 6. Container root filesystem read-only and process non-root
$o = docker exec local-rag-rag-1 sh -c 'id -u; touch /srv/app/x 2>&1 || echo RO' 2>&1 | Out-String
Add-Result 'rag non-root + read-only rootfs' (($o -match '^10001') -and ($o -match 'RO')) ($o.Trim() -replace '\s+', ' ')

# 7. Listening sockets on the Windows host
$ui = Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalAddress -Unique
$lm = Get-NetTCPConnection -State Listen -LocalPort 1234 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalAddress -Unique
Add-Result 'UI port 8765 bound to loopback only' (($ui -ne $null) -and (@($ui | Where-Object { $_ -notin @('127.0.0.1', '::1') }).Count -eq 0)) ($ui -join ',')
Add-Result 'LM Studio 1234 bound to loopback only' (($lm -ne $null) -and (@($lm | Where-Object { $_ -notin @('127.0.0.1', '::1') }).Count -eq 0)) ($lm -join ',')

# 8. Not reachable via LAN address
$lanIps = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254*' } | Select-Object -ExpandProperty IPAddress
foreach ($port in 8765, 1234) {
    $open = @()
    foreach ($ip in $lanIps) {
        $c = New-Object Net.Sockets.TcpClient
        $ok = $false
        try { $ok = $c.ConnectAsync($ip, $port).Wait(1500) -and $c.Connected } catch { $ok = $false }
        $c.Close()
        if ($ok) { $open += $ip }
    }
    Add-Result "port $port refused on all non-loopback IPs" (($open.Count -eq 0) -and (@($lanIps).Count -gt 0)) $(if ($open.Count) { 'OPEN on ' + ($open -join ',') } else { 'refused on ' + ($lanIps -join ',') })
}

# 9. API state-changing call without the custom header is refused (CSRF guard)
try { Invoke-WebRequest -UseBasicParsing -Method Post -Uri http://127.0.0.1:8765/api/scan -ErrorAction Stop | Out-Null; $code = 200 } catch { $code = $_.Exception.Response.StatusCode.value__ }
Add-Result 'POST without X-RAG-Client rejected' ($code -eq 403) "HTTP $code"

$results | Format-Table -AutoSize -Wrap
$fail = @($results | Where-Object { $_.Result -eq 'FAIL' }).Count
Write-Host ("{0} checks, {1} failed" -f $results.Count, $fail)
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
$results | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $PSScriptRoot "last-boundary-test.json")
Write-Host "Saved to scripts\verification\last-boundary-test.json ($stamp)"
