$ErrorActionPreference = 'Stop'
$folder = '\\FILE_SERVER\JezSolarASKUE'
$sample = @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'sample') -Filter '*.xlsx' -File)
if ($sample.Count -ne 1 -or (Get-FileHash -LiteralPath $sample[0].FullName).Hash -ne 'SAMPLE_HASH') { throw 'Sample missing or damaged.' }
$dest = Join-Path $folder $sample[0].Name
if (-not (Test-Path -LiteralPath $dest)) {
    [IO.File]::Copy($sample[0].FullName,$dest,$false)
}
if ((Get-FileHash -LiteralPath $dest).Hash -ne 'SAMPLE_HASH') { throw 'Different file already exists. No overwrite.' }
Write-Host "FOLDER OK   $folder" -ForegroundColor Green
Write-Host 'Use this path in Kutools. Wait 1 minute before step 03.'
