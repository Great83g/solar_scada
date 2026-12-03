param(
    [ValidatePattern('^[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*$')]
    [string]$Server,
    [switch]$CreateShortcut
)

$ErrorActionPreference = 'Stop'
$localPort = 18003
$url = "http://127.0.0.1:$localPort/"
$sshProcess = $null

function Test-ScadaPage {
    try {
        $request = [Net.HttpWebRequest]::Create("${url}admin/login/?next=/")
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 1500
        $request.ReadWriteTimeout = 1500
        $response = $request.GetResponse()
        try {
            # The deployed JezSolar site uses its own CSRF cookie on the login page.
            return ($response.StatusCode -eq [Net.HttpStatusCode]::OK -and
                $response.Headers['Set-Cookie'] -match '(?:^|,\s*)jezsolar_scada_csrf=')
        } finally {
            $response.Dispose()
        }
    } catch [Net.WebException] {
        if ($_.Exception.Response) { $_.Exception.Response.Dispose() }
        return $false
    } catch [IO.IOException] {
        return $false
    }
}

function Test-TcpPort([string]$TargetHost, [int]$Port, [int]$TimeoutMs) {
    $client = [Net.Sockets.TcpClient]::new()
    try {
        $connection = $client.ConnectAsync($TargetHost, $Port)
        return $connection.Wait($TimeoutMs) -and $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

try {
    if ($CreateShortcut) {
        if (!$Server) {
            $Server = (Read-Host 'Введите адрес подключения SSH в формате пользователь@сервер').Trim()
        }
        if ($Server -notmatch '^[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*$') {
            throw 'Укажите адрес SSH в формате пользователь@сервер.'
        }
        $desktop = [Environment]::GetFolderPath('DesktopDirectory')
        $shortcutPath = Join-Path $desktop 'Открыть SCADA.lnk'
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = Join-Path $PSHOME 'powershell.exe'
        $shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -Server "{1}"' -f $PSCommandPath, $Server
        $shortcut.WorkingDirectory = $PSScriptRoot
        $shortcut.Save()
        Write-Host "Ярлык создан: $shortcutPath"
        Read-Host 'Нажмите Enter, чтобы закрыть окно' | Out-Null
        exit 0
    }

    if (Test-ScadaPage) {
        Start-Process $url
        exit 0
    }
    if (Test-TcpPort '127.0.0.1' $localPort 500) {
        throw "Локальный порт $localPort занят, а страница JezSolar не отвечает. Закройте программу или старое окно SSH, использующее этот порт, и запустите ярлык снова."
    }
    if (!$Server) {
        throw 'Создайте ярлык с помощью файла create_scada_shortcut.cmd.'
    }
    $ssh = Get-Command ssh.exe -CommandType Application -ErrorAction SilentlyContinue
    if (!$ssh) {
        throw 'Windows OpenSSH Client не найден. Включите компонент «Клиент OpenSSH» в параметрах Windows.'
    }
    $serverHost = ($Server -split '@', 2)[1]
    if (!(Test-TcpPort $serverHost 22 5000)) {
        throw "Сервер $serverHost недоступен по SSH (порт 22). Подключите VPN станции, проверьте адрес сервера и запустите ярлык снова."
    }

    Write-Host 'Подключение к SCADA. Если SSH запросит пароль, введите его в этом окне.'
    $sshProcess = Start-Process -FilePath $ssh.Source -ArgumentList @(
        '-N', '-T', '-p', '22',
        '-o', 'ExitOnForwardFailure=yes',
        '-o', 'ConnectTimeout=10',
        '-o', 'ServerAliveInterval=15',
        '-o', 'ServerAliveCountMax=3',
        '-L', "127.0.0.1:${localPort}:127.0.0.1:8003",
        $Server
    ) -NoNewWindow -PassThru

    # Start the SCADA timeout only once SSH has authenticated and bound the port.
    while (!$sshProcess.HasExited -and !(Test-TcpPort '127.0.0.1' $localPort 500)) {
        Start-Sleep -Milliseconds 350
    }
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    while (!$sshProcess.HasExited -and $deadline.Elapsed.TotalSeconds -lt 20) {
        if (Test-ScadaPage) {
            Start-Process $url
            Write-Host 'SCADA открыта. Чтобы закрыть туннель, закройте это окно.'
            $sshProcess.WaitForExit()
            if ($sshProcess.ExitCode -ne 0) {
                throw 'SSH-туннель отключился. Проверьте VPN и снова запустите ярлык.'
            }
            exit 0
        }
        Start-Sleep -Milliseconds 500
    }
    if ($sshProcess.HasExited) {
        if (Test-ScadaPage) {
            Start-Process $url
            exit 0
        }
        if (Test-TcpPort '127.0.0.1' $localPort 500) {
            throw "Локальный порт $localPort занят. Закройте программу, использующую этот порт, и запустите ярлык снова."
        }
        throw 'SSH не открыл туннель. Причина указана в сообщении SSH выше.'
    }
    throw 'SSH подключён, но сервер SCADA не вернул страницу JezSolar. Проверьте службу jezsolar-dashboard на сервере.'
} catch {
    if ($sshProcess -and !$sshProcess.HasExited) {
        Stop-Process -InputObject $sshProcess -ErrorAction SilentlyContinue
    }
    Write-Host $_.Exception.Message -ForegroundColor Red
    Read-Host 'Нажмите Enter, чтобы закрыть окно' | Out-Null
    exit 1
} finally {
    if ($sshProcess) {
        if (!$sshProcess.HasExited) { Stop-Process -InputObject $sshProcess -ErrorAction SilentlyContinue }
        $sshProcess.Dispose()
    }
}
