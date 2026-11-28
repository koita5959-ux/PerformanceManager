$ErrorActionPreference = 'Stop'

$url = 'http://127.0.0.1:5201/'
function Test-Manager {
    try {
        $result = Invoke-RestMethod -Uri ($url + 'healthz') -TimeoutSec 2
        return $result.service -eq 'performance-manager'
    } catch {
        return $false
    }
}

try {
    if (-not (Test-Manager)) {
        $ssh = Get-Command ssh.exe -ErrorAction Stop
        $arguments = @(
            '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=5',
            '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=3',
            '-T', '-L', '127.0.0.1:5201:127.0.0.1:5201', 'tb1',
            'systemctl --user start performance-manager.service && exec sleep infinity'
        )
        $tunnel = Start-Process -FilePath $ssh.Source -ArgumentList $arguments -WindowStyle Hidden -PassThru
        $ready = $false
        for ($attempt = 0; $attempt -lt 20; $attempt++) {
            if (Test-Manager) {
                $ready = $true
                break
            }
            if ($tunnel.HasExited) { break }
            Start-Sleep -Milliseconds 300
        }
        if (-not $ready) {
            if (-not $tunnel.HasExited) { Stop-Process -Id $tunnel.Id }
            throw '管理画面に接続できません。SSH接続先 tb1 とローカルポート5201、Linux側のサービスを確認してください。'
        }
    }
    Start-Process $url
} catch {
    Write-Host $_.Exception.Message
    exit 1
}
