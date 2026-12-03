param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{40}$')][string]$Revision,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.-]+$')][string]$Server,
    [ipaddress]$Logger,
    [switch]$DashboardOnly,
    [string]$Archive
)
$ErrorActionPreference = 'Stop'
$slug = 'JezSolar_6_inverters_2026-06-28_2026-12-02'
if (!$DashboardOnly -and !$Logger) { throw "Для установки сборщика укажите Logger." }
if (!$DashboardOnly -and !$Archive) {
    $candidate = Join-Path "$env:USERPROFILE\Downloads" "$slug.zip"
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        $Archive = $candidate
    } else {
        Add-Type -AssemblyName System.Windows.Forms
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = 'Выберите объединённый архив всех шести инверторов'
        $dialog.Filter = 'ZIP (*.zip)|*.zip'
        if ($dialog.ShowDialog() -ne 'OK') { throw 'Архив не выбран.' }
        $Archive = $dialog.FileName
        $dialog.Dispose()
    }
}
foreach ($cmd in @('ssh.exe','scp.exe')) { Get-Command $cmd -ErrorAction Stop | Out-Null }
$token = 'jezsolar-' + [guid]::NewGuid().ToString('N')
$work = Join-Path $env:TEMP $token
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $zip = Join-Path $work "$token-code.zip"
    Invoke-WebRequest -UseBasicParsing -Uri "https://codeload.github.com/Great83g/solar_scada/zip/$Revision" -OutFile $zip
    $files = @($zip)
    if (!$DashboardOnly) {
        $localHistory = Join-Path $work "$token-history.zip"
        Copy-Item -LiteralPath $Archive -Destination $localHistory
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $reader = [IO.Compression.ZipFile]::OpenRead($localHistory)
        try {
            foreach ($csv in @('all_inverters_5min.csv','station_10min.csv','station_hourly.csv')) {
                if (@($reader.Entries | Where-Object Name -eq $csv).Count -ne 1) { throw "В ZIP нужен файл $csv" }
            }
        } finally { $reader.Dispose() }
        $files += $localHistory
    }
    & scp.exe -o ConnectTimeout=12 @files "${Server}:./"
    if ($LASTEXITCODE -ne 0) { throw 'Ошибка передачи. Проверь SSH и VPN.' }
    $prepare = "set -e; umask 077; mkdir $token; python3 -m zipfile -e $token-code.zip $token"
    $installer = "$token/solar_scada-$Revision/deploy/jezsolar/install.sh"
    if ($DashboardOnly) {
        & ssh.exe -t $Server "$prepare; sudo bash $installer --dashboard-only $Revision; rm -rf -- $token $token-code.zip"
    } else {
        $addr = $Logger.IPAddressToString
        $setup = "$prepare; sudo bash $installer $token-history.zip $addr $Revision; rm -rf -- $token $token-code.zip $token-history.zip; echo 'http://127.0.0.1:18003/'; exec sleep infinity"
        & ssh.exe -t -o ExitOnForwardFailure=yes -L 127.0.0.1:18003:127.0.0.1:8003 $Server $setup
    }
    if ($LASTEXITCODE -ne 0) { throw "Сеанс завершён. Проверь сообщение выше." }
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force
}
