#requires -Version 5.1
# Run in the same interactive Windows session as classic Outlook.
$ErrorActionPreference = 'Stop'
$folder = '\\FILE_SERVER\ftp\ASKUE_JezSolar'
$mailbox = 'SOURCE_MAILBOX'
$sender = 'REPORT_SENDER'
$limitBytes = 2097152
if (-not (Test-Path -LiteralPath $folder -PathType Container)) { throw 'Запустите 01_FOLDER.cmd.' }
if ((Get-Item -LiteralPath $folder).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Нужна обычная папка.' }
try { $outlook = [Runtime.InteropServices.Marshal]::GetActiveObject('Outlook.Application') }
catch { throw 'Откройте классический Outlook и запустите файл с теми же правами.' }
$session = $outlook.Session
$matching = @($session.Accounts | Where-Object { $_.SmtpAddress -eq $mailbox })
if ($matching.Count -ne 1) { throw "В текущем Outlook нужна одна учётная запись $mailbox. Проверьте подключение и синхронизацию." }
$store = $matching[0].DeliveryStore
if (-not $store) { throw 'Нет доступа к папкам ящика.' }
# Never walk an unrelated mailbox if a local data file is shared by several accounts.
foreach ($account in $session.Accounts) {
    if ($account.SmtpAddress -ne $mailbox -and $account.DeliveryStore -and $account.DeliveryStore.StoreID -eq $store.StoreID) {
        throw 'Несколько аккаунтов используют общее хранилище. Выберите нужные письма и сохраните вложения через Kutools вручную.'
    }
}
$known = @{}
$stats = @{ Scanned=0; Matched=0; Saved=0; Duplicate=0; Errors=0; OtherExcel=0 }
foreach ($file in Get-ChildItem -LiteralPath $folder -File -Filter '*.xlsx') {
    if ($file.Name.StartsWith('~$') -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $file.Length -gt $limitBytes) { continue }
    $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
    $known[$hash] = $true
}
function Save-MeterReport($attachment) {
    $name = [IO.Path]::GetFileName([string]$attachment.FileName)
    if ($name -notmatch '(?i)\.xlsx$') { return }
    if ($name -notmatch '(?i)Жезказган[\s_-]+Солар') {
        $stats.OtherExcel++
        return
    }
    if ($attachment.Size -gt $limitBytes) { throw 'Вложение превышает 2 МБ.' }
    $tag = [guid]::NewGuid().ToString('N')
    $scratch = Join-Path ([IO.Path]::GetTempPath()) ("jez-$tag.xlsx")
    $part = Join-Path $folder (".jez-$tag.part")
    try {
        $attachment.SaveAsFile($scratch)
        $length = (Get-Item -LiteralPath $scratch).Length
        if ($length -lt 4 -or $length -gt $limitBytes) { throw 'Некорректный размер вложения.' }
        $hash = (Get-FileHash -LiteralPath $scratch -Algorithm SHA256).Hash
        if ($known.ContainsKey($hash)) { $stats.Duplicate++; return }
        $stem = 'ASKUE_JezSolar'
        if ($name -match '(?<!\d)(20\d{6})(?!\d)') { $stem += '_' + $Matches[1] }
        $dest = Join-Path $folder ($stem + '_' + $hash.Substring(0,16) + '.xlsx')
        [IO.File]::Copy($scratch,$part,$false)
        if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $hash) { throw 'Не совпадает контрольная сумма.' }
        [IO.File]::Move($part,$dest)
        $known[$hash] = $true
        $stats.Saved++
    } finally {
        if ([IO.File]::Exists($scratch)) { [IO.File]::Delete($scratch) }
        if ([IO.File]::Exists($part)) { [IO.File]::Delete($part) }
    }
}
function Read-ReportFolder($box) {
    if ($ignored.ContainsKey([string]$box.EntryID)) { return }
    if ($box.DefaultItemType -eq 0) {
        $items = $box.Items
        $total = $items.Count
        for ($i=$total; $i -ge 1; $i--) {
            $mail = $null
            try {
                $mail = $items.Item($i)
                $stats.Scanned++
                if ($i % 100 -eq 0) { Write-Progress -Activity "АСКУЭ  $mailbox" -Status ("Просмотрено " + $stats.Scanned + ", сохранено " + $stats.Saved) }
                if ($mail.Class -ne 43 -or $mail.SenderEmailAddress -ne $sender) { continue }
                $stats.Matched++
                for ($a=1; $a -le $mail.Attachments.Count; $a++) {
                    try { Save-MeterReport ($mail.Attachments.Item($a)) }
                    catch { $stats.Errors++; Write-Warning ("Вложение, письмо " + $mail.ReceivedTime + " — " + $_.Exception.Message) }
                }
            } catch { $stats.Errors++; Write-Warning ("Письмо " + $i + " — " + $_.Exception.Message) }
            finally {
                if ($mail -and [Runtime.InteropServices.Marshal]::IsComObject($mail)) {
                    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($mail)
                }
            }
        }
    }
    foreach ($child in $box.Folders) {
        try { Read-ReportFolder $child }
        catch { $stats.Errors++; Write-Warning $_.Exception.Message }
    }
}
$ignored = @{}
# Outlook folders for Deleted Items, Outbox, Sent Items, Drafts, Junk.
foreach ($kind in @(3,4,5,16,23)) {
    try { $f=$store.GetDefaultFolder($kind); if ($f) { $ignored[[string]$f.EntryID]=$true } } catch { }
}
Write-Host "Читаю локально синхронизированные письма $mailbox от $sender"
foreach ($box in $store.GetRootFolder().Folders) {
    try { Read-ReportFolder $box }
    catch { $stats.Errors++; Write-Warning $_.Exception.Message }
}
Write-Progress -Activity 'АСКУЭ' -Completed
Write-Host "Источник $mailbox   Назначение $folder"
Write-Host ("Просмотрено {0}, от отправителя {1}, сохранено {2}, дубликатов {3}, прочих XLSX {4}, ошибок {5}" -f $stats.Scanned,$stats.Matched,$stats.Saved,$stats.Duplicate,$stats.OtherExcel,$stats.Errors)
if ($stats.Errors -gt 0) { throw 'Часть писем или вложений не прочитана. Проверьте предупреждения и повторите запуск.' }
if (($stats.Saved + $stats.Duplicate) -eq 0) { throw 'Нет подходящих отчётов. Проверьте синхронизацию, адрес отправителя и имя файла.' }
if ($stats.OtherExcel) { Write-Warning 'У отправителя есть XLSX с другим именем. Сверьте их отдельно.' }
Write-Host 'ARCHIVE OK' -ForegroundColor Green
