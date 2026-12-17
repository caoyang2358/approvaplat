#requires -Version 7.4
param([Parameter(Mandatory)][string]$StateFile,[ValidateSet('browser','atomic')][string]$Mode='browser')
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'Assistant-TestDatabase.ps1')
Push-Location $root
$script:webPort=1024
try {
    Set-ApprovedDatabaseEnvironment
    $env:WORKFLOW_VERIFICATION_STATE_PATH=(Resolve-Path $StateFile).Path
    ./bin/workflow-test-environment.ps1 -Action Load -StateFile $StateFile -EnableDevelopmentTests -UseApplicationEnvironment | Out-Null
    ./bin/workflow-test-environment.ps1 -Action Validate -StateFile $StateFile | Out-Null
    if ((Invoke-ContainerSql 'select concat(@@server_uuid,"|",database())') -cne '1e14f985-e282-11f1-8c03-ee176c713462|approvaplat') {throw 'Wrong target'}
    if ((Invoke-ContainerSql "SELECT COUNT(*) FROM wf_notification_policy WHERE status='ENABLED' AND (channels<>'INBOX' OR recipient_rules NOT IN ('INITIATOR','TASK_RECIPIENT'))") -ne '0') {throw 'Uncontrolled notifications'}
    $hash=(Get-FileHash ruoyi-admin/target/ruoyi-admin.jar).Hash.ToLowerInvariant()
    $env:T5_LIB=(Resolve-Path ".local/applications/$hash/lib").Path
    $captcha=Invoke-ContainerSql "SELECT CONCAT(config_id,'|',config_value) FROM sys_config WHERE config_key='sys.account.captchaEnabled'"
    if ($captcha -notmatch '^(\d+)\|(true|false)$') {throw 'Missing CAPTCHA setting'}
    $script:captchaId=[int]$Matches[1]
    $restore=$Matches[2] -eq 'true'
    if ($restore) { Set-CaptchaValue 'false'; Test-CaptchaValue 'false' }
    node bin/verify-assistant-t5.mjs $Mode
    if ($LASTEXITCODE) {throw 'T5 fixture failed'}
} finally {
    if ($restore) { Set-CaptchaValue 'true'; Test-CaptchaValue 'true'; Write-Host 'CAPTCHA restored' }
    Pop-Location
}
