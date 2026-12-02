#requires -Version 7.4
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$localRoot = Join-Path $root '.local/assistant-t1'
$statePath = Join-Path $localRoot 'services.json'
if (-not (Test-Path -LiteralPath $statePath)) {
    Write-Host 'No T1 services are recorded.'
    return
}

$state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
$failures = [System.Collections.Generic.List[string]]::new()
foreach ($record in @($state.processes | Sort-Object started -Descending)) {
    $process = Get-Process -Id $record.id -ErrorAction SilentlyContinue
    if (-not $process) { continue }
    if ($process.StartTime.ToUniversalTime().Ticks.ToString() -cne $record.started) {
        $failures.Add("PID $($record.id) no longer matches its recorded T1 start time.")
        continue
    }
    if ([IO.Path]::GetFullPath($process.Path) -cne [IO.Path]::GetFullPath($record.executable)) {
        $failures.Add("PID $($record.id) no longer matches its recorded T1 executable.")
        continue
    }
    try {
        Stop-Process -Id $record.id -ErrorAction Stop
        Wait-Process -Id $record.id -Timeout 20 -ErrorAction Stop
    } catch {
        $remaining = Get-Process -Id $record.id -ErrorAction SilentlyContinue
        if ($remaining -and
                $remaining.StartTime.ToUniversalTime().Ticks.ToString() -ceq $record.started) {
            $failures.Add("Could not stop recorded $($record.name) process $($record.id).")
        }
    }
}
if ($failures.Count) { throw ($failures -join ' ') }

$workflow = Join-Path $root 'bin/workflow-test-environment.ps1'
& $workflow -Action Cleanup -StateFile $state.stateFile | Out-Null
Remove-Item -LiteralPath $statePath
Write-Host 'Stopped only the recorded T1 Java, Python, and web proxy processes. MySQL, Redis, employees, deployments, and data were preserved.'
