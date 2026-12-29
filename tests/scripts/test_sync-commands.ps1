#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$testParent = [IO.Path]::GetFullPath($PSScriptRoot)
$testRoot = Join-Path $testParent ('tmp-' + [guid]::NewGuid().ToString('N'))
$global:aitcSyncCommandTestState = @{Requests=@();Definitions=@{};AwsCalls=0}
function aws {
    $global:aitcSyncCommandTestState.AwsCalls++
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'configure') { return 'disabled' }
    if ($args[0] -eq 'ssm' -and $args[1] -eq 'get-parameter') { return '{"Parameter":{"Type":"SecureString","Value":"test-secret"}}' }
    throw 'Unexpected AWS call'
}
function Invoke-WebRequest {
    param($Uri,$Method,$Headers,$SkipHttpErrorCheck,$MaximumRedirection,$TimeoutSec,$ContentType,$Body)
    $global:aitcSyncCommandTestState.Requests += @{Uri=$Uri;Method=$Method}
    if ($Method -eq 'GET' -and $Uri -eq 'https://discord.com/api/v10/applications/@me') {
        return @{StatusCode=200;Content='{"id":"111111111111111111"}'}
    }
    if ($Method -eq 'POST' -and $Uri -match '/guilds/[0-9]+/commands$') {
        $definition = [Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json -AsHashtable
        $definition.id = [string](333333333333333333L + $global:aitcSyncCommandTestState.Definitions.Count)
        $global:aitcSyncCommandTestState.Definitions["$Uri/$($definition.id)"] = $definition
        return @{StatusCode=200;Content=($definition | ConvertTo-Json -Depth 100)}
    }
    if ($Method -eq 'GET' -and $global:aitcSyncCommandTestState.Definitions.ContainsKey($Uri)) {
        return @{StatusCode=200;Content=($global:aitcSyncCommandTestState.Definitions[$Uri] | ConvertTo-Json -Depth 100)}
    }
    throw 'Unexpected Discord call'
}
try {
    New-Item -ItemType Directory -Path $testRoot -Force | Out-Null
    $configPath = Join-Path $testRoot 'config.json'
    $config = @{
        AwsProfile='test';AwsRegion='ap-northeast-1';StackName='bot-prod';ArtifactBucket='bucket'
        BotTokenParameterName='/bot/token';DiscordApplicationId='111111111111111111';DiscordPublicKey=('a'*64)
        AllowedGuildIds=@('222222222222222222','222222222222222223')
        GatchaSourceGuildId='222222222222222222';WebProfileBaseUrl='https://a-i-t-c.com'
    }
    [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json))
    & (Join-Path $root 'scripts/sync-commands.ps1') -ConfigPath $configPath -WhatIf
    if ($global:aitcSyncCommandTestState.Requests.Count -or $global:aitcSyncCommandTestState.AwsCalls) { throw 'WhatIf must not contact AWS or Discord' }
    & (Join-Path $root 'scripts/sync-commands.ps1') -ConfigPath $configPath -Confirm:$false
    $posts = @($global:aitcSyncCommandTestState.Requests | Where-Object Method -CEQ 'POST')
    if ($posts.Count -ne 12) { throw 'Must upsert ping/zako/homeru/mail in both guilds and preserve gatcha registration' }
    foreach ($guild in $config.AllowedGuildIds) {
        $definitions = @($global:aitcSyncCommandTestState.Definitions.GetEnumerator() | Where-Object { $_.Key -like "*/guilds/$guild/commands/*" })
        foreach ($name in 'zako','homeru','mail') {
            $expected = Get-Content -LiteralPath (Join-Path $root "commands/$name.json") -Raw | ConvertFrom-Json -AsHashtable
            $command = @($definitions | Where-Object { $_.Value.name -ceq $name })
            if ($command.Count -ne 1) { throw "Each allowed guild must have exactly one $name command" }
            foreach ($key in $expected.Keys) {
                if (($command[0].Value[$key] | ConvertTo-Json -Depth 100 -Compress) -cne ($expected[$key] | ConvertTo-Json -Depth 100 -Compress)) { throw "Incorrect $name command field: $key" }
            }
        }
    }
    if (@($global:aitcSyncCommandTestState.Requests | Where-Object { $_.Method -eq 'GET' -and $_.Uri -match '/commands/' }).Count -ne 12) { throw 'Every upsert must be verified' }
    Write-Host 'Command sync tests passed: WhatIf, zako/homeru registration and verification in all allowed guilds'
} finally {
    Remove-Variable -Name aitcSyncCommandTestState -Scope Global -ErrorAction SilentlyContinue
    $resolvedTestRoot = [IO.Path]::GetFullPath($testRoot)
    if ((Split-Path -Parent $resolvedTestRoot) -ne $testParent) { throw 'Unsafe sync test cleanup path' }
    if (Test-Path -LiteralPath $resolvedTestRoot) { Remove-Item -LiteralPath $resolvedTestRoot -Recurse -Force }
}
