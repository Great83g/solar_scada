#requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = '\\FILE_SERVER\ftp'
$folder = Join-Path $root 'ASKUE_JezSolar'
if (-not (Test-Path -LiteralPath $root -PathType Container)) { throw 'Нет доступа к общей папке ftp.' }
if (-not (Test-Path -LiteralPath $folder)) {
    New-Item -Path $folder -ItemType Directory | Out-Null
}
$dir = Get-Item -LiteralPath $folder
if (-not $dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Нужна обычная папка.'
}
$verify = Join-Path $folder ('.test-' + [guid]::NewGuid().ToString('N'))
$handle = [IO.File]::Open($verify,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
try {
    $handle.WriteByte(42)
    $handle.Flush()
    $handle.Position = 0
    if ($handle.ReadByte() -ne 42) { throw 'Не удалось проверить запись.' }
} finally {
    $handle.Dispose()
    [IO.File]::Delete($verify)
}
Write-Host "FOLDER OK   $folder" -ForegroundColor Green
Write-Host 'Для Outlook, Kutools и InTech используется одна и та же папка. Проверьте, кому она доступна, прежде чем сохранять отчёты.'
