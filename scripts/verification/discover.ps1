<#
.SYNOPSIS
  Read-only environment report for the target laptop. Run it there and keep the output with the benchmarks.
  PowerShell 5.1:  .\scripts\verification\discover.ps1 | Tee-Object discover-report.txt
#>
$ErrorActionPreference = 'Continue'
function Section($t) { Write-Host ""; Write-Host "=== $t ===" }

Section 'Windows'
Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, @{n='TotalRAM_GB';e={[math]::Round($_.TotalVisibleMemorySize/1MB,1)}}, @{n='FreeRAM_GB';e={[math]::Round($_.FreePhysicalMemory/1MB,1)}} | Format-List

Section 'CPU'
Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors | Format-List

Section 'GPU (dedicated VRAM is what matters; shared memory is system RAM)'
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) { nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv } else { Write-Host 'nvidia-smi not found' }

Section 'Disk'
Get-PSDrive -PSProvider FileSystem | Select-Object Name, @{n='Free_GB';e={[math]::Round($_.Free/1GB,1)}}, @{n='Used_GB';e={[math]::Round($_.Used/1GB,1)}} | Format-Table -AutoSize

Section 'WSL'
$wslcfg = Join-Path $env:USERPROFILE '.wslconfig'
if (Test-Path $wslcfg) { Get-Content $wslcfg } else { Write-Host '.wslconfig not present (WSL default: 50% of RAM)' }
wsl --status 2>&1 | ForEach-Object { $_ -replace "`0", '' } | Where-Object { $_.Trim() }

Section 'Docker'
docker version --format 'client {{.Client.Version}} / server {{.Server.Version}}' 2>&1
docker info --format 'CPUs={{.NCPU}} Mem={{.MemTotal}} OS={{.OperatingSystem}}' 2>&1
docker ps --format '{{.Names}}  {{.Status}}' 2>&1

Section 'LM Studio'
$lms = Join-Path $env:USERPROFILE '.lmstudio\bin\lms.exe'
if (Test-Path $lms) {
    & $lms version 2>&1 | Select-Object -Last 3
    & $lms ls 2>&1
    & $lms ps 2>&1
    & $lms server status 2>&1
} else { Write-Host 'lms CLI not found (LM Studio not installed or CLI not bootstrapped)' }
Get-NetTCPConnection -State Listen -LocalPort 1234,8765 -ErrorAction SilentlyContinue | Select-Object LocalAddress, LocalPort | Format-Table -AutoSize
