#requires -Version 7.4
[CmdletBinding()]
param([switch]$Conversation, [PSCredential]$BrowserCredential, [ValidateSet('Create','Cleanup','Access','Conversation')][string]$Demo)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$serviceStatePath = Join-Path $root '.local/assistant-t1/services.json'
$workflowScript = Join-Path $root 'bin/workflow-test-environment.ps1'
$environmentNames = @(
    'APPROVAPLAT_MYSQL_VOLUME', 'APPROVAPLAT_MYSQL_ROOT_PASSWORD',
    'RUOYI_DB_USERNAME', 'RUOYI_DB_PASSWORD', 'RUOYI_DB_URL',
    'WORKFLOW_VERIFICATION_STATE_PATH', 'WORKFLOW_MYSQL_TEST_URL',
    'WORKFLOW_MYSQL_TEST_USERNAME', 'WORKFLOW_MYSQL_TEST_PASSWORD',
    'WORKFLOW_DEVELOPMENT_TEST_OPT_IN', 'WORKFLOW_E2E_BASE_URL',
    'WORKFLOW_E2E_USERNAME','WORKFLOW_E2E_PASSWORD',
    'WORKFLOW_REDIS_TEST_HOST', 'WORKFLOW_REDIS_TEST_PORT',
    'WORKFLOW_REDIS_TEST_PASSWORD', 'WORKFLOW_E2E_REDIS_PORT',
    'PLAYWRIGHT_CHANNEL', 'T1_JAR_SHA256',
    'T0_A_USER', 'T0_A_PASSWORD', 'T0_B_USER', 'T0_B_PASSWORD', 'DEMO_USERNAME', 'DEMO_PASSWORD'
)
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
$captchaOriginal = $null
$captchaChanged = $false
$servicesStartedHere = $false
$firstFailure = $null

function Set-ApprovedDatabaseEnvironment {
    $envFile = Join-Path $root '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { throw 'The approved local database configuration is missing.' }
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^([A-Z][A-Z0-9_]*)=(.*)$') { $values[$Matches[1]] = $Matches[2] }
    }
    foreach ($name in @('APPROVAPLAT_MYSQL_VOLUME', 'APPROVAPLAT_MYSQL_ROOT_PASSWORD',
            'RUOYI_DB_USERNAME', 'RUOYI_DB_PASSWORD')) {
        if (-not $values[$name]) { throw "The local configuration is missing $name." }
        [Environment]::SetEnvironmentVariable($name, $values[$name], 'Process')
    }
    $env:RUOYI_DB_URL = 'jdbc:mysql://127.0.0.1:13306/approvaplat?useUnicode=true&characterEncoding=utf8&useSSL=false&allowPublicKeyRetrieval=true&serverTimezone=Asia%2FShanghai'
}

function Invoke-ContainerSql([string]$Sql) {
    $output = $Sql | docker compose exec -T mysql sh -lc 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --batch --skip-column-names -uroot "$MYSQL_DATABASE"'
    if ($LASTEXITCODE -ne 0) { throw 'The registered local database query failed.' }
    return ($output | Out-String).Trim()
}

function Set-CaptchaValue([string]$Value) {
    if ($Value -notin @('true', 'false')) { throw 'Unexpected CAPTCHA setting value.' }
    $null = Invoke-ContainerSql "UPDATE sys_config SET config_value='$Value' WHERE config_id=$($script:captchaId) AND config_key='sys.account.captchaEnabled'"
    $deleted = docker compose exec -T redis redis-cli DEL 'sys_config:sys.account.captchaEnabled' 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'Could not invalidate the CAPTCHA setting cache.' }
}

function Test-CaptchaValue([string]$Expected) {
    $response = Invoke-RestMethod -Uri "http://127.0.0.1:$($script:webPort)/prod-api/captchaImage" -TimeoutSec 10
    $actual = if ($response.captchaEnabled) { 'true' } else { 'false' }
    if ($actual -cne $Expected) {
        throw 'The CAPTCHA setting did not match after API reread.'
    }
}

try {
    Set-ApprovedDatabaseEnvironment

    if ($Demo) {
        if (!(Test-Path -LiteralPath $serviceStatePath)) { throw 'Start the local demo service first.' }
        if ($Demo -in @('Access','Conversation')) {
            $demoCredential = Import-Clixml -LiteralPath (Join-Path $root '.local/assistant-demo/employee.credential.xml')
            $env:DEMO_USERNAME = $demoCredential.UserName
            $env:DEMO_PASSWORD = $demoCredential.GetNetworkCredential().Password
        }
    }
    if ($Conversation -or $Demo) {
        if ($BrowserCredential) {
            $env:WORKFLOW_E2E_USERNAME = $BrowserCredential.UserName
            $env:WORKFLOW_E2E_PASSWORD = $BrowserCredential.GetNetworkCredential().Password
        }
        if (!$Demo -and (!$env:WORKFLOW_E2E_USERNAME -or !$env:WORKFLOW_E2E_PASSWORD)) { throw 'T2 fixture provisioning requires the approved browser administrator credential.' }
    }
    foreach ($label in $(if (!$Conversation -and !$Demo) { 'A','B' })) {
        $credentialPath = Join-Path $root ".local/t0-$label.credential.xml"
        $credential = Import-Clixml -LiteralPath $credentialPath
        if (-not ($credential -is [PSCredential])) { throw "T0 employee $label credential is unavailable." }
        [Environment]::SetEnvironmentVariable("T0_${label}_USER", $credential.UserName, 'Process')
        [Environment]::SetEnvironmentVariable("T0_${label}_PASSWORD",
            $credential.GetNetworkCredential().Password, 'Process')
        Remove-Variable credential
    }
    if (!$Conversation -and !$Demo -and $env:T0_A_USER -eq $env:T0_B_USER) { throw 'T0 employee credentials must identify two employees.' }

    if (-not (Test-Path -LiteralPath $serviceStatePath)) {
        Remove-Item Env:WORKFLOW_VERIFICATION_STATE_PATH -ErrorAction SilentlyContinue
        & (Join-Path $PSScriptRoot 'Start-Assistant-T1.ps1') -Conversation:$Conversation
        $servicesStartedHere = $true
    }
    $serviceState = Get-Content -LiteralPath $serviceStatePath -Raw | ConvertFrom-Json
    if ($serviceState.expectedServerUuid -ne '1e14f985-e282-11f1-8c03-ee176c713462') {
        throw 'T1 services target a different MySQL server UUID.'
    }
    $jarHash = (Get-FileHash -LiteralPath $serviceState.jar -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($jarHash -ne $serviceState.jarSha256) { throw 'The running Java artifact hash changed.' }
    $script:webPort = [int]$serviceState.webPort
    $env:WORKFLOW_VERIFICATION_STATE_PATH = $serviceState.stateFile
    $env:WORKFLOW_E2E_BASE_URL = "http://127.0.0.1:$($serviceState.webPort)"
    $env:PLAYWRIGHT_CHANNEL = 'msedge'
    $env:T1_JAR_SHA256 = $jarHash

    & $workflowScript -Action Load -StateFile $serviceState.stateFile `
        -EnableDevelopmentTests -UseApplicationEnvironment | Out-Null
    & $workflowScript -Action Validate -StateFile $serviceState.stateFile | Out-Null

    $databaseIdentity = Invoke-ContainerSql 'SELECT CONCAT(@@server_uuid, "|", DATABASE())'
    if ($databaseIdentity -cne '1e14f985-e282-11f1-8c03-ee176c713462|approvaplat') {
        throw 'The T1 database identity differs from the signed T0 target.'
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

    Push-Location $root
    try {
        if ($Demo -in @('Create','Cleanup')) { node bin/assistant-demo.mjs ($Demo.ToLowerInvariant()) }
        elseif ($Demo) { node bin/verify-assistant-demo.mjs $Demo }
        elseif ($Conversation) { node bin/verify-assistant-t2.mjs }
        else { node bin/verify-assistant-t1.cjs }
        if ($LASTEXITCODE -ne 0) { throw 'The real employee and MCP verification failed.' }
    } finally {
        Pop-Location
    }
} catch {
    $firstFailure = $_
} finally {
    if ($null -ne $captchaOriginal -and $captchaChanged) {
        try {
            Set-CaptchaValue $captchaOriginal
            $stored = Invoke-ContainerSql "SELECT config_value FROM sys_config WHERE config_id=$($script:captchaId) AND config_key='sys.account.captchaEnabled'"
            if ($stored -cne $captchaOriginal) { throw 'The original CAPTCHA value was not restored in MySQL.' }
            Test-CaptchaValue $captchaOriginal
            Write-Host 'CAPTCHA configuration restored and verified through MySQL and the web API.'
        } catch {
            if ($null -eq $firstFailure) { $firstFailure = $_ }
            else { Write-Warning 'CAPTCHA restoration verification also failed.' }
        }
    }

    foreach ($name in $environmentNames) {
        if ($null -eq $previousEnvironment[$name]) { Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue }
        else { [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process') }
    }

    if (!$Demo -and ($servicesStartedHere -or (Test-Path -LiteralPath $serviceStatePath))) {
        try {
            & (Join-Path $PSScriptRoot 'Stop-Assistant-T1.ps1')
        } catch {
            if ($null -eq $firstFailure) { $firstFailure = $_ }
            else { Write-Warning 'T1 service cleanup also failed. Keep the service state file for a cleanup retry.' }
        }
    }
}

if ($null -ne $firstFailure) { throw $firstFailure }
