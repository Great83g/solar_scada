$ErrorActionPreference = 'Stop'
$pkg = Join-Path $PSScriptRoot 'JezSolarHistory.pyz'
$digest = 'PACKAGE_DIGEST'
if ((Get-FileHash -LiteralPath $pkg -Algorithm SHA256).Hash -ne $digest) { throw 'Package checksum error.' }
$station = (Read-Host 'SCADA SSH (user@host)').Trim()
if ($station -notmatch '^[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*$') { throw 'Enter user@host.' }
$name = 'JezSolarHistory-' + [Guid]::NewGuid().ToString('N') + '.pyz'
& scp -o ConnectTimeout=15 $pkg "${station}:$name"
if ($LASTEXITCODE -ne 0) { throw 'Copy failed. Check VPN and station address.' }
$command = "trap 'rm -f ./$name' EXIT; echo '$digest  ./$name' | sha256sum -c - && sudo /usr/bin/python3 ./$name"
& ssh -o ConnectTimeout=15 -t $station $command
if ($LASTEXITCODE -ne 0) { throw 'Station did not confirm installation.' }
Write-Host 'Open Forecast > 07.12.2026 > General forecast.' -ForegroundColor Green
