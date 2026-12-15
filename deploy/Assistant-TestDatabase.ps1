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
