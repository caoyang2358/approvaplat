#requires -Version 7.4
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Path)

$ErrorActionPreference = 'Stop'
$credentialData = [Console]::In.ReadToEnd() | ConvertFrom-Json
if (-not $credentialData.username -or -not $credentialData.password) {
    throw 'A demo username and password are required.'
}
$directory = Split-Path -Parent $Path
New-Item -ItemType Directory -Path $directory -Force | Out-Null
$securePassword = ConvertTo-SecureString $credentialData.password -AsPlainText -Force
[PSCredential]::new($credentialData.username, $securePassword) |
    Export-Clixml -LiteralPath $Path -Force
