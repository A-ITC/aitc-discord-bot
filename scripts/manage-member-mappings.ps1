#requires -Version 7.4
[CmdletBinding(DefaultParameterSetName='Import')]
param(
    [Parameter(Mandatory, ParameterSetName='Import')][string]$CsvPath,
    [Parameter(Mandatory, ParameterSetName='Delete')][string]$DeleteDiscordId,
    [string]$ConfigPath = (Join-Path $PSScriptRoot '../config/prod.json'),
    [switch]$Apply
)
. (Join-Path $PSScriptRoot 'common.ps1')
$config = Read-BotConfig $ConfigPath
$parameters = Get-StatefulParameters $config
$arguments = @('run', '--python', '3.13', '--script', (Join-Path $PSScriptRoot 'manage-member-mappings.py'),
    '--table-name', $parameters.MasterTableName, '--profile', $config.AwsProfile, '--region', $config.AwsRegion)
if ($PSCmdlet.ParameterSetName -eq 'Import') { $arguments += @('--csv', $CsvPath) }
else { $arguments += @('--delete-discord-id', $DeleteDiscordId) }
if ($Apply) { $arguments += '--apply' }
& uv @arguments
if ($LASTEXITCODE -ne 0) { throw 'Member mapping operation failed' }
