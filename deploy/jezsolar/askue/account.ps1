$ErrorActionPreference = 'Stop'
Get-Item -LiteralPath '\\FILE_SERVER\ftp' | Out-Null
Get-SmbConnection -ServerName 'FILE_SERVER' | Where-Object ShareName -eq 'ftp' | Format-List ServerName,ShareName,Credential
