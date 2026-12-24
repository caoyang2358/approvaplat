#requires -Version 7.4
[CmdletBinding()]
param([switch]$Build)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeRoot = Join-Path $projectRoot '.local'
$logRoot = Join-Path $runtimeRoot 'logs'
$statePath = Join-Path $runtimeRoot 'processes.json'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null

function Get-RecordedProcess($record) {
    if (-not $record) { return $null }
    $process = Get-Process -Id $record.id -ErrorAction SilentlyContinue
    # 旧 PID 可能已被系统进程复用，启动时间不可读时不能视为本项目的进程。
    if (-not $process -or $process.ProcessName -notin @('java', 'node', 'python')) { return $null }
    try { $started = $process.StartTime } catch { return $null }
    if ($started -and $started.ToUniversalTime().Ticks.ToString() -eq $record.started) { return $process }
    return $null
}

function Wait-Http([string]$Url, $Process, [int]$Seconds = 120) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($Process.HasExited) { throw "服务已退出。请查看 $logRoot" }
        try {
            $response = Invoke-WebRequest -Uri $Url -TimeoutSec 3 -NoProxy -SkipCertificateCheck
            if ($response.StatusCode -eq 200) { return }
        } catch { }
        Start-Sleep -Seconds 2
    }
    throw "等待服务超时：$Url。请查看 $logRoot"
}

$state = @{}
if (Test-Path -LiteralPath $statePath) { $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json -AsHashtable }
if ($Build -and ((Get-RecordedProcess $state.backend) -or (Get-RecordedProcess $state.frontend) -or (Get-RecordedProcess $state.assistant))) {
    throw '请先执行 deploy/Stop-Local.ps1，再使用 -Build 重新构建。'
}

Push-Location $projectRoot
$previousEnvironment = @{}
try {
    foreach ($tool in @('docker', 'java', 'node')) { Get-Command $tool -ErrorAction Stop | Out-Null }
    docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        $dockerDesktop = Join-Path $env:ProgramFiles 'Docker/Docker/Docker Desktop.exe'
        if (-not (Test-Path -LiteralPath $dockerDesktop)) { throw '请安装并启动 Docker Desktop。' }
        Start-Process -FilePath $dockerDesktop -WindowStyle Hidden
        $deadline = [DateTime]::UtcNow.AddSeconds(120)
        do {
            Start-Sleep -Seconds 3
            docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
        } until ($LASTEXITCODE -eq 0 -or [DateTime]::UtcNow -gt $deadline)
        if ($LASTEXITCODE -ne 0) { throw 'Docker Desktop 未就绪。' }
    }
    $envPath = Join-Path $projectRoot '.env'
    if (-not (Test-Path -LiteralPath $envPath)) {
        docker volume inspect approvaplat-local-mysql-data 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { throw '已有数据库卷，但 .env 缺失。请恢复原 .env，不能为已有数据库重新生成密码。' }
        $initial = [ordered]@{
            APPROVAPLAT_MYSQL_VOLUME = 'approvaplat-local-mysql-data'
            APPROVAPLAT_MYSQL_ROOT_PASSWORD = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
            RUOYI_DB_USERNAME = 'approvaplat_app'
            RUOYI_DB_PASSWORD = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
        }
        $lines = foreach ($key in $initial.Keys) { '{0}={1}' -f $key, $initial[$key] }
        [IO.File]::WriteAllLines($envPath, $lines, [Text.UTF8Encoding]::new($false))
    }
    $configuration = @{}
    foreach ($line in Get-Content -LiteralPath $envPath) {
        if ($line -match '^([A-Z][A-Z0-9_]*)=(.*)$') { $configuration[$Matches[1]] = $Matches[2] }
    }
    foreach ($key in @('APPROVAPLAT_MYSQL_VOLUME', 'APPROVAPLAT_MYSQL_ROOT_PASSWORD', 'RUOYI_DB_USERNAME', 'RUOYI_DB_PASSWORD')) {
        if (-not $configuration[$key]) { throw ".env 缺少 $key" }
    }
    $assistantRoot = Join-Path $runtimeRoot 'assistant'
    $python = $configuration['ASSISTANT_PYTHON']
    if (!$python) {
        $venv = Join-Path $assistantRoot 'venv'
        $python = Join-Path $venv 'Scripts/python.exe'
        $requirements = Join-Path $projectRoot 'assistant/requirements.txt'
        $stamp = Join-Path $venv '.requirements-sha256'
        $hash = (Get-FileHash -LiteralPath $requirements).Hash
        if (!(Test-Path -LiteralPath $python)) {
            & python -m venv $venv
            if ($LASTEXITCODE) { throw '助手 Python 环境创建失败。' }
        }
        if (!(Test-Path -LiteralPath $stamp) -or (Get-Content -LiteralPath $stamp -Raw).Trim() -ne $hash) {
            & $python -m pip install -r $requirements
            if ($LASTEXITCODE) { throw '助手依赖安装失败。' }
            Set-Content -LiteralPath $stamp -Value $hash
        }
    }
    $python = (Resolve-Path -LiteralPath $python).Path
    $assistant = Get-RecordedProcess $state.assistant
    $backend = Get-RecordedProcess $state.backend
    if (!$assistant) {
        $assistantListener = Get-NetTCPConnection -State Listen -LocalPort 18444 -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($assistantListener) {
            $candidate = Get-Process -Id $assistantListener.OwningProcess -ErrorAction SilentlyContinue
            if (!$candidate -or $candidate.ProcessName -ne 'python' -or
                [IO.Path]::GetFullPath($candidate.Path) -cne [IO.Path]::GetFullPath($python)) {
                throw '助手端口已由其他服务使用。请先停止已有助手实例。'
            }
            $assistant = $candidate
            $state.assistant = @{ id = $candidate.Id; started = $candidate.StartTime.ToUniversalTime().Ticks.ToString() }
            $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
        }
    }
    $tlsDirectory = Join-Path $assistantRoot 'tls'
    $ca = Join-Path $tlsDirectory 'ca.pem'
    $tlsFile = Join-Path $tlsDirectory 'secrets.json'
    if (!(Test-Path -LiteralPath $tlsFile) -or
        (!$assistant -and !$backend -and [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem(
            [IO.File]::ReadAllText($ca)).NotAfter -lt (Get-Date).AddDays(1))) {
        & $python -m assistant.local_tls $tlsDirectory --replace
        if ($LASTEXITCODE) { throw '助手私有 HTTPS 凭据生成失败。' }
    }
    $tls = Get-Content -LiteralPath $tlsFile -Raw | ConvertFrom-Json
    $policyAllowed = $configuration['ASSISTANT_HISTORY_ALLOWED'] -ceq 'true'
    $runtimeEnvironment = @{
        RUOYI_DB_URL = 'jdbc:mysql://127.0.0.1:13306/approvaplat?useUnicode=true&characterEncoding=utf8&zeroDateTimeBehavior=convertToNull&useSSL=false&allowPublicKeyRetrieval=true&serverTimezone=Asia%2FShanghai'
        RUOYI_PROFILE = (Join-Path $runtimeRoot 'uploads')
        RUOYI_TOKEN_SECRET_FILE = (Join-Path $runtimeRoot 'token-secret')
        RUOYI_LOG_PATH = $logRoot
        SERVER_PORT = '18080'
        SERVER_ADDRESS = '127.0.0.1'
        SPRING_DATA_REDIS_HOST = '127.0.0.1'
        SPRING_DATA_REDIS_PORT = '6379'
        SPRING_DEVTOOLS_RESTART_ENABLED = 'false'
        LOGGING_LEVEL_COM_RUOYI = 'info'
        WEB_PORT = '1024'
        BACKEND_PORT = '18080'
        BACKEND_TLS = 'true'
        BACKEND_CA_FILE = $ca
    }
    $javaEnvironment = @{
        SPRING_PROFILES_ACTIVE = 'druid'
        SPRING_PROFILES_INCLUDE = $null
        DEEPSEEK_API_KEY = $null
        APPROVAPLAT_MYSQL_ROOT_PASSWORD = $null
        ASSISTANT_ENABLED = 'true'
        ASSISTANT_TLS_ENABLED = 'true'
        ASSISTANT_TLS_KEYSTORE = (Join-Path $tlsDirectory 'java.p12')
        ASSISTANT_TLS_KEYSTORE_PASSWORD = $tls.keystorePassword
        ASSISTANT_RECEIVER = 'https://127.0.0.1:18444/internal/assistant/events'
        ASSISTANT_RECEIVER_CA_FILE = $ca
        ASSISTANT_JAVA_SERVICE_KEY = $tls.javaServiceKey
        ASSISTANT_DELIVERY_SERVICE_KEY = $tls.deliveryServiceKey
        ASSISTANT_HISTORY_ALLOWED = $policyAllowed.ToString().ToLowerInvariant()
    }
    foreach ($key in @('APPROVAPLAT_MYSQL_VOLUME', 'APPROVAPLAT_MYSQL_ROOT_PASSWORD', 'RUOYI_DB_USERNAME', 'RUOYI_DB_PASSWORD')) {
        $runtimeEnvironment[$key] = $configuration[$key]
    }
    foreach ($key in $runtimeEnvironment.Keys) {
        $previousEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $runtimeEnvironment[$key], 'Process')
    }

    docker compose up -d --wait --wait-timeout 180
    if ($LASTEXITCODE -ne 0) { throw 'MySQL/Redis 启动失败。请运行 docker compose logs。' }
    & (Join-Path $PSScriptRoot 'Initialize-AssistantSchema.ps1')

    $jarPath = Join-Path $projectRoot 'ruoyi-admin/target/ruoyi-admin.jar'
    if ($Build -or -not (Test-Path -LiteralPath $jarPath)) {
        Get-Command mvn.cmd -ErrorAction Stop | Out-Null
        mvn.cmd -B -ntp "-Dmaven.repo.local=$runtimeRoot/maven-repository" -DskipTests package
        if ($LASTEXITCODE -ne 0) { throw '后端构建失败。' }
    }
    if ($Build -or -not (Test-Path -LiteralPath 'ruoyi-ui/dist/index.html')) {
        Push-Location (Join-Path $projectRoot 'ruoyi-ui')
        try {
            Get-Command npm.cmd -ErrorAction Stop | Out-Null
            npm.cmd ci --cache (Join-Path $runtimeRoot 'npm-cache')
            if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败。' }
            npm.cmd run build:prod
            if ($LASTEXITCODE -ne 0) { throw '前端构建失败。' }
        } finally { Pop-Location }
    }

    if (!$assistant) {
        $assistantEnv = @{
            DEEPSEEK_API_KEY = $(if ($policyAllowed) { $env:DEEPSEEK_API_KEY })
            RUOYI_DB_PASSWORD = $null
            APPROVAPLAT_MYSQL_ROOT_PASSWORD = $null
            ASSISTANT_JAVA_SERVICE_KEY = $tls.javaServiceKey
            ASSISTANT_DELIVERY_SERVICE_KEY = $tls.deliveryServiceKey
            ASSISTANT_JAVA_URL = 'https://127.0.0.1:18080'
            ASSISTANT_JAVA_CA_FILE = $ca
            ASSISTANT_SERVER_PORT = '18444'
            ASSISTANT_TLS_CERTFILE = (Join-Path $tlsDirectory 'assistant-cert.pem')
            ASSISTANT_TLS_KEYFILE = (Join-Path $tlsDirectory 'assistant-key.pem')
            ASSISTANT_CHECKPOINT_FILE = (Join-Path $assistantRoot 'checkpoints.sqlite')
            PYTHONUTF8 = '1'
        }
        $savedKey = Join-Path $assistantRoot 'deepseek.dpapi'
        if ($policyAllowed -and (Test-Path -LiteralPath $savedKey)) {
            $protected = Get-Content -LiteralPath $savedKey -Raw | ConvertTo-SecureString
            $assistantEnv.DEEPSEEK_API_KEY = [PSCredential]::new('project', $protected).GetNetworkCredential().Password
        }
        $assistant = Start-Process -FilePath $python -ArgumentList @('-m', 'assistant.server') -WorkingDirectory $projectRoot -WindowStyle Hidden -Environment $assistantEnv -RedirectStandardOutput (Join-Path $logRoot 'assistant.out.log') -RedirectStandardError (Join-Path $logRoot 'assistant.err.log') -PassThru
        Wait-Http 'https://127.0.0.1:18444/health' $assistant
        $listener = Get-NetTCPConnection -State Listen -LocalPort 18444 -ErrorAction Stop |
            Select-Object -First 1
        $listenerProcess = Get-Process -Id $listener.OwningProcess -ErrorAction Stop
        $state.assistant = @{ id = $listenerProcess.Id; started = $listenerProcess.StartTime.ToUniversalTime().Ticks.ToString() }
        $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
    }
    Wait-Http 'https://127.0.0.1:18444/health' $assistant
    if (-not $backend) {
        # Flowable 的 BPMN XSD 使用相对 include；普通依赖 JAR 的 URL 能正确解析这些资源。
        # 使用 Boot 官方 extract 布局，避免在 jar:nested: URL 下加载 XSD。
        $packageHash = (Get-FileHash -LiteralPath $jarPath -Algorithm SHA256).Hash.ToLowerInvariant()
        $applicationRoot = Join-Path $runtimeRoot "applications/$packageHash"
        $launchJar = Join-Path $applicationRoot 'ruoyi-admin.jar'
        $readyPath = Join-Path $applicationRoot '.schema-verified'
        if (-not (Test-Path -LiteralPath $readyPath) -or -not (Test-Path -LiteralPath $launchJar)) {
            java '-Djarmode=tools' -jar $jarPath extract --destination $applicationRoot --force
            if ($LASTEXITCODE -ne 0) { throw '后端运行文件提取失败。' }
            java --class-path "$applicationRoot/lib/*" (Join-Path $PSScriptRoot 'VerifyBpmnSchema.java')
            if ($LASTEXITCODE -ne 0) { throw 'BPMN 校验资源检查失败，后端未启动。' }
            Set-Content -LiteralPath $readyPath -Value $packageHash -Encoding utf8
        }
        $backend = Start-Process -FilePath (Get-Command java).Source -ArgumentList @('-Xms256m', '-Xmx1536m', '-jar', ('"{0}"' -f $launchJar)) -WorkingDirectory $projectRoot -WindowStyle Hidden -Environment $javaEnvironment -RedirectStandardOutput (Join-Path $logRoot 'backend.out.log') -RedirectStandardError (Join-Path $logRoot 'backend.err.log') -PassThru
        $state.backend = @{ id = $backend.Id; started = $backend.StartTime.ToUniversalTime().Ticks.ToString() }
        $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
    }
    Wait-Http 'https://127.0.0.1:18080/captchaImage' $backend

    $frontend = Get-RecordedProcess $state.frontend
    if (-not $frontend) {
        $serverPath = Join-Path $PSScriptRoot 'serve-local.mjs'
        $webEnvironment = @{ DEEPSEEK_API_KEY=$null; RUOYI_DB_PASSWORD=$null; APPROVAPLAT_MYSQL_ROOT_PASSWORD=$null }
        $frontend = Start-Process -FilePath (Get-Command node).Source -ArgumentList ('"{0}"' -f $serverPath) -WorkingDirectory $projectRoot -WindowStyle Hidden -Environment $webEnvironment -RedirectStandardOutput (Join-Path $logRoot 'frontend.out.log') -RedirectStandardError (Join-Path $logRoot 'frontend.err.log') -PassThru
        $state.frontend = @{ id = $frontend.Id; started = $frontend.StartTime.ToUniversalTime().Ticks.ToString() }
        $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
    }
    Wait-Http 'http://127.0.0.1:1024/' $frontend 20
    $captcha = Invoke-RestMethod -Uri 'http://127.0.0.1:1024/prod-api/captchaImage' -NoProxy
    if ($captcha.code -ne 200) { throw '前后端代理校验失败。' }
    Write-Host 'ApprovaPlat 已启动：http://127.0.0.1:1024'
    Write-Host '审批助手：http://127.0.0.1:1024/assistant，使用原平台账号登录。'
    Write-Host "日志：$logRoot"
} finally {
    foreach ($key in $previousEnvironment.Keys) { [Environment]::SetEnvironmentVariable($key, $previousEnvironment[$key], 'Process') }
    Pop-Location
}
