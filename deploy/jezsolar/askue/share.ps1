#requires -Version 5.1
#requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$shareName = 'JezSolarASKUE'
$userName = 'JezAskueRO'
if (-not (Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -eq 'FILE_SERVER')) {
    throw 'Run this on FILE_SERVER, not inside the Outlook VM.'
}
$root = (Get-SmbShare -Name ftp).Path
if ($root -notmatch '^[A-Za-z]:\\' -or $root.TrimEnd('\').Length -le 2) {
    throw 'Expected ftp on a local folder. Ask the Windows administrator to create the separate share.'
}
# Keep mail out of the published FTP tree, on the same Windows volume.
$folder = Join-Path ([IO.Path]::GetDirectoryName($root.TrimEnd('\'))) $shareName
if ((Get-SmbShare -Name $shareName -ErrorAction SilentlyContinue) -or (Test-Path -LiteralPath $folder) -or (Get-LocalUser -Name $userName -ErrorAction SilentlyContinue)) {
    throw 'Folder, share or reader already exists. Nothing changed. If already installed, continue with 02.'
}
$writer = (Read-Host 'Account used by Outlook VM to access ftp (SERVER\user or DOMAIN\user)').Trim()
if ($writer -notmatch '^[^\\*?]+\\[^\\*?]+$') { throw 'Use SERVER\user or DOMAIN\user.' }
$nt = [Security.Principal.NTAccount]::new($writer)
$sid = $nt.Translate([Security.Principal.SecurityIdentifier])
if ($sid.Value -notmatch '^S-1-5-21-(\d+-){3}\d+$' -or $sid.Value -match '-501$') { throw 'Specify an individual Windows account.' }
$writer = $sid.Translate([Security.Principal.NTAccount]).Value
$admins = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$adminGroup = $admins.Translate([Security.Principal.NTAccount]).Value
Write-Host "New folder: $folder   Writer: $writer   Read only: $userName"
$pw = Read-Host 'New unique password for JezAskueRO (min 16 characters, also used at step 03)' -AsSecureString
if ($pw.Length -lt 16) { throw 'Password too short.' }
$created = $null
$dirCreated = $false
try {
    $created = New-LocalUser -Name $userName -Password $pw -Description 'Read JezSolar metering XLSX via SMB' -UserMayNotChangePassword
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true,$false)
    function Add-ReportPermission($who,$rights) {
        $rule = [Security.AccessControl.FileSystemAccessRule]::new($who,$rights,'ContainerInherit, ObjectInherit','None','Allow')
        $acl.AddAccessRule($rule)
    }
    Add-ReportPermission $admins 'FullControl'
    Add-ReportPermission $system 'FullControl'
    Add-ReportPermission $sid 'Modify'
    Add-ReportPermission $created.SID 'ReadAndExecute'
    if (Test-Path -LiteralPath $folder) { throw 'Folder appeared during installation.' }
    [IO.Directory]::CreateDirectory($folder,$acl) | Out-Null
    $dirCreated = $true
    $reader = $created.SID.Translate([Security.Principal.NTAccount]).Value
    New-SmbShare -Name $shareName -Path $folder -ReadAccess $reader -ChangeAccess $writer -FullAccess $adminGroup -EncryptData $true -CachingMode None | Out-Null
} catch {
    # Only clean up objects this run just created, and never remove a nonempty directory.
    if (-not (Get-SmbShare -Name $shareName -ErrorAction SilentlyContinue)) {
        if ($created) { Remove-LocalUser -SID $created.SID -ErrorAction SilentlyContinue }
        if ($dirCreated) { [IO.Directory]::Delete($folder,$false) }
    }
    throw
} finally { $pw.Dispose() }
Get-SmbShareAccess -Name $shareName | Format-Table
Write-Host 'SHARE OK   \\FILE_SERVER\JezSolarASKUE' -ForegroundColor Green
