#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$temporary = Join-Path $PSScriptRoot ('tmp-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temporary | Out-Null
$configPath = Join-Path $temporary 'config.json'
@{AwsProfile='test';AwsRegion='ap-northeast-1';StackName='bot';ArtifactBucket='bucket';
  BotTokenParameterName='/bot/token';DiscordApplicationId='111111111111111111';
  DiscordPublicKey=('a'*64);AllowedGuildIds=@('222222222222222222')} | ConvertTo-Json | Set-Content $configPath
$global:aitcMappingTestRequests = @()
$global:aitcMappingMissingMaster = $false
function aws {
    if ($args[0] -ne 'cloudformation' -or $args[1] -ne 'describe-stacks') { throw 'Unexpected AWS call' }
    $values = @{MasterTableName='master-table';MasterTableArn='master-arn';GatchaTableName='object-table';
                GatchaTableArn='object-arn';GatchaQueueUrl='queue';GatchaQueueArn='queue-arn';GatchaDeadLetterQueueUrl='dlq'}
    if ($global:aitcMappingMissingMaster) { $values.Remove('MasterTableName') }
    $global:LASTEXITCODE = 0
    return @{Stacks=@(@{StackStatus='CREATE_COMPLETE';Outputs=@($values.GetEnumerator() | ForEach-Object {
        @{OutputKey=$_.Key;OutputValue=$_.Value}
    })})} | ConvertTo-Json -Depth 10 -Compress
}
function uv {
    $global:aitcMappingTestRequests += ,@($args)
    $global:LASTEXITCODE = 0
}
try {
    $scriptPath = Join-Path $projectRoot 'scripts/manage-member-mappings.ps1'
    & $scriptPath -ConfigPath $configPath -CsvPath 'C:\test input\members.csv'
    $request = $global:aitcMappingTestRequests[-1]
    if ($request[0] -ne 'run' -or '--script' -notin $request -or
        (Join-Path $projectRoot 'scripts/manage-member-mappings.py') -notin $request -or
        '--with-requirements' -in $request -or 'python' -in $request) { throw 'uv must run the script with its inline dependencies' }
    if ('master-table' -notin $request -or 'object-table' -in $request -or '--apply' -in $request -or 'C:\test input\members.csv' -notin $request) { throw 'Preview must use master table and preserve CSV path' }
    & $scriptPath -ConfigPath $configPath -CsvPath 'C:\test input\members.csv' -Apply
    if ('--apply' -notin $global:aitcMappingTestRequests[-1]) { throw 'Apply switch was lost' }
    & $scriptPath -ConfigPath $configPath -DeleteDiscordId '555555555555555555'
    $request = $global:aitcMappingTestRequests[-1]
    if ('--delete-discord-id' -notin $request -or '--csv' -in $request -or '--apply' -in $request) { throw 'Delete must be explicit and previewed by default' }
    $global:aitcMappingMissingMaster = $true
    $before = $global:aitcMappingTestRequests.Count
    $caught = $false
    try { & $scriptPath -ConfigPath $configPath -CsvPath 'members.csv' } catch { $caught = $true }
    if (-not $caught -or $global:aitcMappingTestRequests.Count -ne $before) { throw 'Missing master output must stop before import' }
    Write-Host 'Member mapping management tests passed: master output, preview, apply, delete, argument forwarding'
} finally {
    $resolved = [IO.Path]::GetFullPath($temporary)
    if ((Split-Path -Parent $resolved) -ne $PSScriptRoot -or (Split-Path -Leaf $resolved) -notmatch '^tmp-[0-9a-f]{32}$') { throw 'Unsafe test cleanup path' }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
