$ErrorActionPreference = 'Stop'
$station = Read-Host 'Station SSH (user@host)'
if ($station -notmatch '^[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*$') {
    throw 'Enter the station SSH address as user@host.'
}
$remoteName = 'JezSolarCameraSettings-' + [Guid]::NewGuid().ToString('N') + '.pyz'
& scp (Join-Path $PSScriptRoot 'JezSolarCameraSettings.pyz') "${station}:$remoteName"
if ($LASTEXITCODE -ne 0) { throw 'Copy to station failed.' }
& ssh -t $station "sudo /usr/bin/python3 ./$remoteName"
if ($LASTEXITCODE -ne 0) { throw 'Setup incomplete. See the station message above.' }
