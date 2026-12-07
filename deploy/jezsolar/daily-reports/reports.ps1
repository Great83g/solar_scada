param([Parameter(Mandatory=$true)][ValidateSet("install","smtp")][string]$Action)
$ErrorActionPreference = "Stop"
$station = Read-Host "SCADA SSH (user@host)"
if ($station -notmatch '^[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*$') {
    throw "Enter the station SSH address as user@host."
}
$fileName = "JezSolarDailyReports-" + [Guid]::NewGuid().ToString("N") + ".pyz"
& scp (Join-Path $PSScriptRoot "JezSolarDailyReports.pyz") "${station}:$fileName"
if ($LASTEXITCODE -ne 0) { throw "Copy failed." }
& ssh -t $station "sudo /usr/bin/python3 ./$fileName $Action"
if ($LASTEXITCODE -ne 0) { throw "See the station message above." }
