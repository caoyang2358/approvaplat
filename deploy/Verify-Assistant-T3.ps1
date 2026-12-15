#requires -Version 7.4
# Run in a dedicated pwsh process with the rebuilt local site and registered development database.
param([Parameter(Mandatory)][string]$StateFile, [switch]$Recovery)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$script:webPort = 1024
$captchaChanged = $false
. (Join-Path $PSScriptRoot 'Assistant-TestDatabase.ps1')
Push-Location $root
try {
    Set-ApprovedDatabaseEnvironment
    $env:WORKFLOW_VERIFICATION_STATE_PATH = (Resolve-Path $StateFile).Path
    ./bin/workflow-test-environment.ps1 -Action Load -StateFile $StateFile -EnableDevelopmentTests -UseApplicationEnvironment | Out-Null
    ./bin/workflow-test-environment.ps1 -Action Validate -StateFile $StateFile | Out-Null
    if (!$env:WORKFLOW_E2E_USERNAME -or !$env:WORKFLOW_E2E_PASSWORD) { throw 'Provide local browser test credentials.' }
    if ($Recovery) {
        if (Get-NetTCPConnection -State Listen -LocalPort 18444 -ErrorAction SilentlyContinue) {
            throw 'Stop the local Python listener first. Recovery uses its own test processes.'
        }
        if (!$env:ASSISTANT_PYTHON) { $env:ASSISTANT_PYTHON = (Resolve-Path .local/assistant/venv/Scripts/python.exe).Path }
    }
    $databaseIdentity = Invoke-ContainerSql 'SELECT CONCAT(@@server_uuid, "|", DATABASE())'
    if ($databaseIdentity -cne '1e14f985-e282-11f1-8c03-ee176c713462|approvaplat') {
        throw 'The T3 database identity differs from the signed T0 target.'
    }
    $captchaRow = Invoke-ContainerSql "SELECT CONCAT(config_id, '|', config_value) FROM sys_config WHERE config_key='sys.account.captchaEnabled'"
    if ($captchaRow -notmatch '^(\d+)\|(true|false)$') { throw 'The original CAPTCHA setting is unavailable or ambiguous.' }
    $script:captchaId = [int]$Matches[1]
    $captchaOriginal = $Matches[2]
    $expectedCaptcha = $captchaOriginal
    if ($captchaOriginal -eq 'true') {
        $captchaChanged = $true
        Set-CaptchaValue 'false'
        $expectedCaptcha = 'false'
    }
    Test-CaptchaValue $expectedCaptcha
    node bin/verify-assistant-t3.mjs $(if ($Recovery) { 'recovery' } else { 'browser' })
    if ($LASTEXITCODE -ne 0) { throw 'T3 verification failed' }
} finally {
    if ($captchaChanged) {
        Set-CaptchaValue $captchaOriginal
        Test-CaptchaValue $captchaOriginal
        Write-Host 'CAPTCHA restored'
    }
    Pop-Location
}
