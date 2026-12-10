#requires -Version 5.1
#requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$shareName = 'JezSolarASKUE'
$userName = 'JezAskueRO'
if (-not (Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -eq 'FILE_SERVER')) {
    throw 'Запустите на FILE_SERVER, где находится ftp, вне виртуальной машины Outlook.'
}
$root = (Get-SmbShare -Name ftp).Path
if ($root -notmatch '^[A-Za-z]:\\') { throw 'У папки ftp нет локального пути.' }
$folder = Join-Path $root 'ASKUE_JezSolar'
$dir = Get-Item -LiteralPath $folder
if (-not $dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Не найдена обычная подпапка АСКУЭ. Проверьте шаг 01.'
}
$current = Get-SmbShare -Name $shareName -ErrorAction SilentlyContinue
$user = Get-LocalUser -Name $userName -ErrorAction SilentlyContinue
if ($current -or $user) {
    if ($current -and $user -and $current.Path -eq $folder -and $current.EncryptData) {
        $grants = @(Get-SmbShareAccess -Name $shareName)
        if ($grants.Count -eq 1 -and $grants[0].AccountName -eq $user.SID.Translate([Security.Principal.NTAccount]).Value -and $grants[0].AccessRight -eq 'Read' -and $grants[0].AccessControlType -eq 'Allow') {
            Write-Host "SHARE OK  $folder  (уже подключено, изменений нет)" -ForegroundColor Green
            return
        }
    }
    throw 'Совпадение с существующим пользователем или ресурсом. Ничего не изменено. Проверьте пути и права.'
}
Write-Host "Доступ на чтение для SCADA к существующей папке $folder"
$pw = Read-Host 'Задайте новый отдельный пароль JezAskueRO, от 16 символов. Сохраните для шага 04' -AsSecureString
if ($pw.Length -lt 16) { throw 'Пароль слишком короткий.' }
$created = $null
$granted = $false
try {
    $created = New-LocalUser -Name $userName -Password $pw -Description 'Read JezSolar metering XLSX via SMB' -UserMayNotChangePassword
    $reader = $created.SID.Translate([Security.Principal.NTAccount]).Value
    $rule = [Security.AccessControl.FileSystemAccessRule]::new($created.SID,'ReadAndExecute','ContainerInherit, ObjectInherit','None','Allow')
    $acl = Get-Acl -LiteralPath $folder
    $acl.AddAccessRule($rule)
    Set-Acl -LiteralPath $folder -AclObject $acl
    $granted = $true
    New-SmbShare -Name $shareName -Path $folder -ReadAccess $reader -EncryptData $true -CachingMode None | Out-Null
} catch {
    if ($created -and -not (Get-SmbShare -Name $shareName -ErrorAction SilentlyContinue)) {
        if ($granted) {
            $acl = Get-Acl -LiteralPath $folder
            $acl.RemoveAccessRuleSpecific($rule)
            Set-Acl -LiteralPath $folder -AclObject $acl
        }
        Remove-LocalUser -SID $created.SID
    }
    throw
} finally { $pw.Dispose() }
Get-SmbShareAccess -Name $shareName | Format-Table
Write-Host 'SHARE OK   \\FILE_SERVER\JezSolarASKUE' -ForegroundColor Green
