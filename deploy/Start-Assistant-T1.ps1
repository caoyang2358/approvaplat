#requires -Version 7.4
[CmdletBinding()]
param(
    [string]$ExpectedServerUuid = '1e14f985-e282-11f1-8c03-ee176c713462',
    [int]$WebPort = 11024,
    [int]$JavaPort = 18443,
    [int]$AssistantPort = 18444,
    [switch]$Conversation,
    [switch]$AllowSyntheticModel,
    [ValidateSet('java','assistant')][string]$RestartComponent
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$localRoot = Join-Path $root '.local/assistant-t1'
$demoPolicyPath = Join-Path $root '.local/assistant-demo/policy.json'
$demoPolicy = $null
$useDefaultDemo = !$PSBoundParameters.ContainsKey('Conversation') -or $Conversation
if ($useDefaultDemo -and !$env:ASSISTANT_T2_GATE_DIR -and !$PSBoundParameters.ContainsKey('AllowSyntheticModel') -and (Test-Path -LiteralPath $demoPolicyPath)) {
    $demoPolicy = Get-Content -LiteralPath $demoPolicyPath -Raw | ConvertFrom-Json
    if ($demoPolicy.mode -cne 'synthetic-demo' -or $demoPolicy.employeeId -le 0 -or
        @($demoPolicy.deploymentIds).Count -lt 1 -or
        @($demoPolicy.deploymentIds | Where-Object { $_ -notmatch '^[0-9a-f-]{36}$' }).Count -gt 0) {
        throw 'The local synthetic assistant demo policy is invalid.'
    }
    $Conversation = $true
    $AllowSyntheticModel = $true
}
$syntheticEmployees = if ($demoPolicy) { [string]$demoPolicy.employeeId } else { $env:ASSISTANT_SYNTHETIC_EMPLOYEES }
$syntheticDeployments = if ($demoPolicy) { @($demoPolicy.deploymentIds) -join ',' } else { $env:ASSISTANT_MODEL_DEPLOYMENTS }
$logs = Join-Path $localRoot 'logs'
$statePath = Join-Path $localRoot 'services.json'
$workflowScript = Join-Path $root 'bin/workflow-test-environment.ps1'
$credentialNames = @('APPROVAPLAT_MYSQL_VOLUME', 'APPROVAPLAT_MYSQL_ROOT_PASSWORD', 'RUOYI_DB_USERNAME', 'RUOYI_DB_PASSWORD')
$priorEnvironment = @{}
$started = [System.Collections.Generic.List[object]]::new()

function Set-ApprovedApplicationEnvironment {
    $envFile = Join-Path $root '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { throw 'The existing approved local database configuration is missing.' }
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^([A-Z][A-Z0-9_]*)=(.*)$') { $values[$Matches[1]] = $Matches[2] }
    }
    foreach ($name in $credentialNames) {
        if (-not $values[$name]) { throw "The existing local configuration is missing $name." }
        $priorEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $values[$name], 'Process')
    }
    $priorEnvironment.RUOYI_DB_URL = [Environment]::GetEnvironmentVariable('RUOYI_DB_URL', 'Process')
    $env:RUOYI_DB_URL = 'jdbc:mysql://127.0.0.1:13306/approvaplat?useUnicode=true&characterEncoding=utf8&useSSL=false&allowPublicKeyRetrieval=true&serverTimezone=Asia%2FShanghai'
}

function Invoke-ContainerSql([string]$Sql) {
    $output = $Sql | docker compose exec -T mysql sh -lc 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --batch --skip-column-names -uroot "$MYSQL_DATABASE"'
    if ($LASTEXITCODE -ne 0) { throw 'The approved local MySQL query failed.' }
    return ($output | Out-String).Trim()
}

function Start-OwnedProcess([string]$Name, [string]$Executable, [string[]]$Arguments,
        [hashtable]$Environment, [string]$Directory) {
    $entry = Start-Process -FilePath $Executable -ArgumentList $Arguments -WorkingDirectory $Directory `
        -Environment $Environment -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs "$Name.stdout.log") `
        -RedirectStandardError (Join-Path $logs "$Name.stderr.log") -PassThru
    $entry.Refresh()
    $record = [ordered]@{
        name = $Name
        id = $entry.Id
        started = $entry.StartTime.ToUniversalTime().Ticks.ToString()
        executable = [IO.Path]::GetFullPath($Executable)
    }
    $started.Add($record)
    return $entry
}

function Wait-Url([string]$Name, [string]$Url, $Process, [int]$Seconds = 90) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        $Process.Refresh()
        if ($Process.HasExited) { throw "$Name exited before becoming ready. Inspect .local/assistant-t1/logs." }
        try {
            $response = Invoke-WebRequest -Uri $Url -NoProxy -SkipCertificateCheck -TimeoutSec 3
            if ($response.StatusCode -eq 200) { return }
        } catch { }
        Start-Sleep -Milliseconds 400
    }
    throw "$Name did not become ready at $Url. Inspect .local/assistant-t1/logs."
}

function Stop-StartedProcesses {
    foreach ($record in @($started | Sort-Object started -Descending)) {
        $process = Get-Process -Id $record.id -ErrorAction SilentlyContinue
        if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $record.started) {
            Stop-Process -Id $record.id -ErrorAction SilentlyContinue
            Wait-Process -Id $record.id -Timeout 15 -ErrorAction SilentlyContinue
        }
    }
}

$ports = @($WebPort,$JavaPort,$AssistantPort)
if ($RestartComponent) {
    $previous = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    $env:WORKFLOW_VERIFICATION_STATE_PATH = $previous.stateFile
    $owners = @($previous.processes | Where-Object name -eq $RestartComponent)
    if ($owners.Count -ne 1) { throw 'Cannot establish the current service owner.' }
    $record = $owners[0]
    $owner = Get-Process -Id $record.id -ErrorAction SilentlyContinue
    if ($owner) {
        if ($owner.StartTime.ToUniversalTime().Ticks.ToString() -cne $record.started -or
            [IO.Path]::GetFullPath($owner.Path) -cne $record.executable) { throw 'Service owner changed.' }
        Stop-Process -Id $owner.Id -ErrorAction Stop
        $owner.WaitForExit(15000) | Out-Null
        if (!$owner.HasExited) { throw 'Previous service has not exited.' }
    }
    $WebPort=$previous.webPort
    $JavaPort=$previous.javaPort
    $AssistantPort=$previous.assistantPort
    $ports = @(if ($RestartComponent -eq 'java') { $JavaPort } else { $AssistantPort })
} elseif (Test-Path -LiteralPath $statePath) { throw 'Services are already recorded. Stop them before starting another run.' }
foreach ($port in $ports) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "Port $port is already in use. Select another loopback port for this T1 run."
    }
}

New-Item -ItemType Directory -Path $logs -Force | Out-Null
Push-Location $root
try {
    Set-ApprovedApplicationEnvironment
    if (-not $env:WORKFLOW_VERIFICATION_STATE_PATH) {
        $active = Get-ChildItem (Join-Path $root 'output/verification-environments') -Filter state.json -Recurse |
            Where-Object { (Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json).status -eq 'active' }
        if ($active) { throw 'An unexpected active database registration exists. Close or select it explicitly.' }
        $null = & $workflowScript -Action Register -ServerUuid $ExpectedServerUuid
        $stateFile = Get-ChildItem (Join-Path $root 'output/verification-environments') -Filter state.json -Recurse |
            Where-Object { (Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json).serverUuid -eq $ExpectedServerUuid -and
                (Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json).status -eq 'active' } |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
    } else {
        $stateFile = $env:WORKFLOW_VERIFICATION_STATE_PATH
    }
    if (-not $stateFile) { throw 'The registered development database state could not be located.' }
    $env:WORKFLOW_VERIFICATION_STATE_PATH = $stateFile
    & $workflowScript -Action Load -StateFile $stateFile -EnableDevelopmentTests -UseApplicationEnvironment | Out-Null
    & $workflowScript -Action Validate -StateFile $stateFile | Out-Null

    $identity = Invoke-ContainerSql 'SELECT CONCAT(@@server_uuid, "|", DATABASE())'
    if ($identity -cne "$ExpectedServerUuid|approvaplat") { throw 'MySQL identity differs from the signed T0 target.' }
    if ((docker compose exec -T redis redis-cli ping).Trim() -cne 'PONG') { throw 'The registered Redis service is unavailable.' }

    $env:WORKFLOW_MYSQL_TEST_URL = 'jdbc:mysql://127.0.0.1:13306/approvaplat?useUnicode=true&characterEncoding=utf8&useSSL=false&allowPublicKeyRetrieval=true&serverTimezone=Asia%2FShanghai'
    $tables = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name IN ('wf_assistant_session','wf_assistant_event')"
    if ($tables -notin @('0','2')) { throw 'The assistant migration is partially applied. Stop for database review.' }
    if ($tables -eq '0') {
        Get-Content -LiteralPath (Join-Path $root 'sql/flowable/business/8.0.6__assistant_access.sql') -Raw |
            docker compose exec -T mysql sh -lc 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot "$MYSQL_DATABASE"'
        if ($LASTEXITCODE -ne 0) { throw 'The one-time assistant access migration failed.' }
    }
    $columns = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='wf_assistant_event' AND column_name IN ('session_seq','input_text','first_dispatch','result_ref','result_text')"
    if ($columns -eq '0') {
        Get-Content -LiteralPath (Join-Path $root 'sql/flowable/business/8.0.7__assistant_conversation.sql') -Raw |
            docker compose exec -T mysql sh -lc 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot "$MYSQL_DATABASE"'
        if ($LASTEXITCODE -ne 0) { throw 'Conversation migration failed.' }
    } elseif ($columns -ne '5') { throw 'Conversation migration is incomplete.' }
    $admission = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='wf_assistant_event' AND column_name='admitted_at'"
    $revocation = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='wf_assistant_session' AND column_name='revoked_at'"
    $admissionMigration = Get-Content -LiteralPath (Join-Path $root 'sql/flowable/business/8.0.8__assistant_admission.sql')
    foreach ($line in $admissionMigration) {
        if (!(($admission -eq '0' -and $line.StartsWith('ALTER TABLE wf_assistant_event ')) -or
              ($revocation -eq '0' -and $line.StartsWith('ALTER TABLE wf_assistant_session ')))) { continue }
        $line |
            docker compose exec -T mysql sh -lc 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot "$MYSQL_DATABASE"'
        if ($LASTEXITCODE -ne 0) { throw 'Admission migration failed.' }
    }

    $tlsDirectory = Join-Path $localRoot 'tls'
    if (-not (Test-Path -LiteralPath (Join-Path $tlsDirectory 'secrets.json'))) {
        & (Join-Path $root '.local/t1-venv/Scripts/python.exe') (Join-Path $root 'assistant/local_tls.py') $tlsDirectory
        if ($LASTEXITCODE -ne 0) { throw 'Local T1 TLS material generation failed.' }
    }
    $tls = Get-Content -LiteralPath (Join-Path $tlsDirectory 'secrets.json') -Raw | ConvertFrom-Json
    $python = Join-Path $root '.local/t1-venv/Scripts/python.exe'
    $java = (Get-Command java -ErrorAction Stop).Source
    $node = (Get-Command node -ErrorAction Stop).Source
    $jar = Join-Path $root 'ruoyi-admin/target/ruoyi-admin.jar'
    $jarHash = (Get-FileHash -LiteralPath $jar -Algorithm SHA256).Hash.ToLowerInvariant()
    $applicationRoot = Join-Path $root ".local/applications/$jarHash"
    $launchJar = Join-Path $applicationRoot 'ruoyi-admin.jar'
    $ready = Join-Path $applicationRoot '.schema-verified'
    if (-not (Test-Path -LiteralPath $launchJar) -or -not (Test-Path -LiteralPath $ready)) {
        & $java '-Djarmode=tools' '-jar' $jar 'extract' '--destination' $applicationRoot '--force'
        if ($LASTEXITCODE -ne 0) { throw 'The rebuilt Java application could not be extracted.' }
        & $java '--class-path' "$applicationRoot/lib/*" (Join-Path $PSScriptRoot 'VerifyBpmnSchema.java')
        if ($LASTEXITCODE -ne 0) { throw 'Flowable BPMN validation resources failed their runtime check.' }
        Set-Content -LiteralPath $ready -Value $jarHash -Encoding ascii
    }

    $ca = Join-Path $tlsDirectory 'ca.pem'
    $javaEnvironment = @{
        RUOYI_DB_URL = $env:WORKFLOW_MYSQL_TEST_URL
        RUOYI_DB_USERNAME = $env:WORKFLOW_MYSQL_TEST_USERNAME
        RUOYI_DB_PASSWORD = $env:WORKFLOW_MYSQL_TEST_PASSWORD
        RUOYI_PROFILE = (Join-Path $root '.local/uploads')
        RUOYI_TOKEN_SECRET_FILE = (Join-Path $root '.local/token-secret')
        SERVER_ADDRESS = '127.0.0.1'
        SERVER_PORT = "$JavaPort"
        ASSISTANT_ENABLED = 'true'
        ASSISTANT_TLS_ENABLED = 'true'
        ASSISTANT_TLS_KEYSTORE = (Join-Path $tlsDirectory 'java.p12')
        ASSISTANT_TLS_KEYSTORE_PASSWORD = $tls.keystorePassword
        ASSISTANT_RECEIVER = "https://127.0.0.1:$AssistantPort/internal/assistant/events"
        ASSISTANT_RECEIVER_CA_FILE = $ca
        ASSISTANT_JAVA_SERVICE_KEY = $tls.javaServiceKey
        ASSISTANT_DELIVERY_SERVICE_KEY = $tls.deliveryServiceKey
        ASSISTANT_HISTORY_ALLOWED = ($Conversation -and $AllowSyntheticModel).ToString().ToLowerInvariant()
        ASSISTANT_SYNTHETIC_ONLY = ($Conversation -and $AllowSyntheticModel).ToString().ToLowerInvariant()
        ASSISTANT_SYNTHETIC_EMPLOYEES = $syntheticEmployees
        SPRING_DATA_REDIS_HOST = '127.0.0.1'
        SPRING_DATA_REDIS_PORT = '6379'
        SPRING_DATA_REDIS_DATABASE = '0'
        SPRING_DATA_REDIS_PASSWORD = ''
        SPRING_DEVTOOLS_RESTART_ENABLED = 'false'
        FLOWABLE_SCHEDULING_ENABLED = 'false'
        APPROVAPLAT_NOTIFICATION_WORKER_ENABLED = 'false'
        LOGGING_LEVEL_COM_RUOYI = 'info'
    }
    $pythonEnvironment = @{
        PYTHONPATH = $root
        ASSISTANT_JAVA_URL = "https://127.0.0.1:$JavaPort"
        ASSISTANT_JAVA_CA_FILE = $ca
        ASSISTANT_JAVA_SERVICE_KEY = $tls.javaServiceKey
        ASSISTANT_DELIVERY_SERVICE_KEY = $tls.deliveryServiceKey
        ASSISTANT_TLS_CERTFILE = (Join-Path $tlsDirectory 'assistant-cert.pem')
        ASSISTANT_TLS_KEYFILE = (Join-Path $tlsDirectory 'assistant-key.pem')
        ASSISTANT_T1_GATE_DIR = (Join-Path $localRoot 'gates')
        ASSISTANT_T1_TRACE_FILE = (Join-Path $localRoot 'mcp-trace.jsonl')
        ASSISTANT_SERVER_PORT = "$AssistantPort"
        ASSISTANT_SYNTHETIC_ONLY = ($Conversation -and $AllowSyntheticModel).ToString().ToLowerInvariant()
        ASSISTANT_MODEL_DEPLOYMENTS = $syntheticDeployments
    }
    $webEnvironment = @{
        WEB_PORT = "$WebPort"
        BACKEND_PORT = "$JavaPort"
        BACKEND_TLS = 'true'
        BACKEND_CA_FILE = $ca
    }

    $serverModule = if ($Conversation) { 'assistant.server' } else { 'assistant.tests.run_t1_server' }
    if ($Conversation -and $env:ASSISTANT_T2_GATE_DIR) { $serverModule = 'assistant.tests.run_t2_server' }
    if (!$RestartComponent -or $RestartComponent -eq 'assistant') {
    $assistant = Start-OwnedProcess 'assistant' $python @('-m', $serverModule) $pythonEnvironment $root
    Wait-Url 'Python HTTPS event receiver' "https://127.0.0.1:$AssistantPort/health" $assistant
    }
    if (!$RestartComponent -or $RestartComponent -eq 'java') {
    $backend = Start-OwnedProcess 'java' $java @('-Xms256m', '-Xmx1536m', '-jar', ('"{0}"' -f $launchJar)) $javaEnvironment $root
    Wait-Url 'Java HTTPS application' "https://127.0.0.1:$JavaPort/captchaImage" $backend 150
    }
    if (!$RestartComponent) {
    $frontend = Start-OwnedProcess 'web-proxy' $node @(('"{0}"' -f (Join-Path $PSScriptRoot 'serve-local.mjs'))) $webEnvironment $root
    Wait-Url 'web application proxy' "http://127.0.0.1:$WebPort/" $frontend
    }

    $owners = @($started)
    if ($RestartComponent) { $owners += @($previous.processes | Where-Object name -ne $RestartComponent) }
    $state = [ordered]@{
        stateFile = $stateFile
        expectedServerUuid = $ExpectedServerUuid
        webPort = $WebPort
        javaPort = $JavaPort
        assistantPort = $AssistantPort
        jar = [IO.Path]::GetFullPath($jar)
        jarSha256 = $jarHash
        tlsDirectory = [IO.Path]::GetFullPath($tlsDirectory)
        processes = $owners
        startedAt = [DateTimeOffset]::Now.ToString('o')
    }
    $state | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $statePath -Encoding utf8
    Write-Host "T1 rebuilt services ready at http://127.0.0.1:$WebPort (Java HTTPS :$JavaPort, assistant HTTPS :$AssistantPort)."
    Write-Host "Run deploy/Verify-Assistant-T1.ps1. Database, test employees and deployments remain in place."
} catch {
    Stop-StartedProcesses
    if (!$RestartComponent -and $stateFile -and (Test-Path -LiteralPath $stateFile)) {
        try { & $workflowScript -Action Cleanup -StateFile $stateFile | Out-Null }
        catch { Write-Warning 'The T1 database registration remains open for a cleanup retry.' }
    }
    throw
} finally {
    foreach ($name in $priorEnvironment.Keys) {
        if ($null -eq $priorEnvironment[$name]) { Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue }
        else { [Environment]::SetEnvironmentVariable($name, $priorEnvironment[$name], 'Process') }
    }
    Pop-Location
}
