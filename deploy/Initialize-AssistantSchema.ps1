#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
function Invoke-ContainerSql([string]$Sql) {
    $output = $Sql | docker compose exec -T mysql sh -lc 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --batch --skip-column-names -uroot "$MYSQL_DATABASE"'
    if ($LASTEXITCODE -ne 0) { throw 'The approved local MySQL query failed.' }
    return ($output | Out-String).Trim()
}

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

$scope = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='wf_assistant_event' AND column_name='tool_scope'"
$receipts = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='wf_assistant_write_receipt'"
if ($scope -eq '0' -or $receipts -eq '0') {
    $migration = Get-Content -LiteralPath (Join-Path $root 'sql/flowable/business/8.0.9__assistant_draft.sql')
    if ($scope -eq '1') { $migration = $migration | Where-Object { !$_.StartsWith('ALTER TABLE ') } }
    Invoke-ContainerSql ($migration -join "`n") | Out-Null
}

$history = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='wf_assistant_session' AND column_name IN ('title','first_input_id')"
if ($history -eq '0') {
    Invoke-ContainerSql (Get-Content -LiteralPath (Join-Path $root 'sql/flowable/business/8.0.10__assistant_history.sql') -Raw) | Out-Null
} elseif ($history -ne '2') { throw 'Assistant history migration is incomplete.' }

$review = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name='wf_assistant_event' AND column_name IN ('presentation_id','click_feedback')"
if ($review -eq '0') {
    Invoke-ContainerSql (Get-Content -LiteralPath (Join-Path $root 'sql/flowable/business/8.0.11__assistant_review.sql') -Raw) | Out-Null
} elseif ($review -ne '2') { throw 'Assistant review migration is incomplete.' }
$reviewTables = Invoke-ContainerSql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name IN ('wf_assistant_review','wf_assistant_review_presentation','wf_assistant_submission_operation')"
if ($reviewTables -ne '3') { throw 'Review data tables are incomplete. Restore authoritative records before enabling submission.' }
