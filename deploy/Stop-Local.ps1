#requires -Version 7.4
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$statePath = Join-Path $projectRoot '.local/processes.json'
if (Test-Path -LiteralPath $statePath) {
    $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json -AsHashtable
    foreach ($name in @('frontend', 'backend', 'assistant')) {
        $record = $state[$name]
        if (-not $record) { continue }
        $process = Get-Process -Id $record.id -ErrorAction SilentlyContinue
        $expectedName = @{ backend='java'; frontend='node'; assistant='python' }[$name]
        if (-not $process -or $process.ProcessName -ne $expectedName) { continue }
        try { $started = $process.StartTime } catch { continue }
        if ($started -and $started.ToUniversalTime().Ticks.ToString() -eq $record.started) {
            $process.Kill($true)
            if (!$process.WaitForExit(15000)) { throw "等待 $name 退出超时。" }
            Write-Host "已停止 $name"
        }
    }
    Remove-Item -LiteralPath $statePath
}
Push-Location $projectRoot
try {
    docker compose stop
    if ($LASTEXITCODE -ne 0) { throw '容器停止失败。' }
} finally { Pop-Location }
Write-Host 'ApprovaPlat 已停止，数据库卷及上传文件已保留。'
