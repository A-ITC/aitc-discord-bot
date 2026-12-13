#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$temporaryDirectory = Join-Path $PSScriptRoot ('tmp-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temporaryDirectory | Out-Null
$config = @{AwsProfile='test';AwsRegion='ap-northeast-1';StackName='bot-prod';ArtifactBucket='bucket';BotTokenParameterName='/bot/token';DiscordApplicationId='111111111111111111';DiscordPublicKey=('a'*64);AllowedGuildIds=@('222222222222222222')}
$config.GatchaSourceGuildId = '222222222222222222'
$config.WebProfileBaseUrl = 'https://a-i-t-c.com'
$configPath = Join-Path $temporaryDirectory 'config.json'
[IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json))
$global:aitcDeployTestState = @{
    Status='REVIEW_IN_PROGRESS';StatefulStatus='CREATE_COMPLETE';Requests=@();WrongApplication=$false;FailExecute=$false
    StatefulOutputs=@{
        MasterTableName='aitc-discord-bot-master-prod'
        MasterTableArn='arn:aws:dynamodb:ap-northeast-1:123456789012:table/aitc-discord-bot-master-prod'
        GatchaTableName='aitc-discord-bot-object-prod'
        GatchaTableArn='arn:aws:dynamodb:ap-northeast-1:123456789012:table/aitc-discord-bot-object-prod'
        GatchaQueueUrl='https://sqs.ap-northeast-1.amazonaws.com/123456789012/gatcha'
        GatchaQueueArn='arn:aws:sqs:ap-northeast-1:123456789012:gatcha'
        GatchaDeadLetterQueueUrl='https://sqs.ap-northeast-1.amazonaws.com/123456789012/gatcha-dlq'
    }
    WrongStatefulOutput=$false;ReviewedEnvironment='prod';Existing=$false;LintCalls=0;TestCalls=0;BuildCalls=0;FailLint=$false;NoChanges=$false
    CreatedParameters=@();CreatedArguments=@();DescribeErrorCode=$null
}
function aws {
    $state = $global:aitcDeployTestState
    $state.Requests += ($args -join ' ')
    $global:LASTEXITCODE = 0
    $value = switch ("$($args[0]) $($args[1])") {
        'sts get-caller-identity' { @{Account='123456789012'} }
        'cloudformation describe-change-set' {
            if ($state.DescribeErrorCode) {
                $global:LASTEXITCODE = 254
                return "An error occurred ($($state.DescribeErrorCode)) when calling the DescribeChangeSet operation: private stderr must not be printed"
            }
            $parameters = if ($args[3] -eq 'bot-prod-stateful') { @(@{ParameterKey='Environment';ParameterValue=$state.ReviewedEnvironment}) } else { @(
                @{ParameterKey='DiscordApplicationId';ParameterValue=$(if ($state.WrongApplication) {'999999999999999999'} else {'111111111111111111'})},
                @{ParameterKey='DiscordPublicKey';ParameterValue=('a'*64)},
                @{ParameterKey='AllowedGuildIds';ParameterValue='222222222222222222'},
                @{ParameterKey='GatchaSourceGuildId';ParameterValue='222222222222222222'},
                @{ParameterKey='BotTokenParameterName';ParameterValue='/bot/token'},
                @{ParameterKey='WebProfileBaseUrl';ParameterValue='https://a-i-t-c.com'}
            ) + @($state.StatefulOutputs.GetEnumerator() | ForEach-Object {
                @{ParameterKey=$_.Key;ParameterValue=$(if ($state.WrongStatefulOutput -and $_.Key -eq 'GatchaQueueArn') {'wrong-queue'} else {$_.Value})}
            }) }
            @{Status=$(if ($state.NoChanges) {'FAILED'} else {'CREATE_COMPLETE'});ExecutionStatus='AVAILABLE';Changes=@();Parameters=$parameters;StatusReason="The submitted information didn't contain changes"}
        }
        'cloudformation describe-stacks' {
            if ($args[3] -eq 'bot-prod-stateful') {
                @{Stacks=@(@{StackStatus=$state.StatefulStatus;Outputs=@($state.StatefulOutputs.GetEnumerator() | ForEach-Object { @{OutputKey=$_.Key;OutputValue=$_.Value} })})}
            } else {
                @{Stacks=@(@{StackStatus=$state.Status;Outputs=@();Parameters=@(@{ParameterKey='ThrottlingRateLimit';ParameterValue='7'})})}
            }
        }
        'cloudformation execute-change-set' { if ($state.FailExecute) {$global:LASTEXITCODE=255; 'private stderr must not be printed'} else {@{}} }
        'cloudformation wait' { if ($state.NoChanges -and $args[2] -eq 'change-set-create-complete') {$global:LASTEXITCODE=255; 'no change set'} else {@{}} }
        's3api get-bucket-location' { @{LocationConstraint='ap-northeast-1'} }
        's3api put-object' { @{} }
        'cloudformation list-stacks' { if ($state.Existing) { @(@{StackName='bot-prod'}) } else { '[]' } }
        'cloudformation get-template' { @{TemplateBody='previous template'} }
        'cloudformation validate-template' { @{} }
        'cloudformation create-change-set' {
            $state.CreatedArguments = @($args)
            $parameterIndex = [Array]::IndexOf($args, '--parameters')
            $state.CreatedParameters = @(if ($parameterIndex -ge 0) {
                Get-Content -LiteralPath $args[$parameterIndex + 1].Substring(7) -Raw | ConvertFrom-Json -AsHashtable
            })
            @{}
        }
        default { throw 'Unexpected native command in execution test' }
    }
    if ($value -is [string]) { return $value }
    return ConvertTo-Json -InputObject $value -Depth 20 -Compress
}
function uv {
    $global:aitcDeployTestState.LintCalls++
    if ($args[-1] -notlike '*stateful.template.yaml') { throw 'Stateful deploy must lint its template' }
    $global:LASTEXITCODE = if ($global:aitcDeployTestState.FailLint) { 1 } else { 0 }
}
try {
    foreach ($errorCode in 'ChangeSetNotFound','ValidationError','AccessDenied') {
        $global:aitcDeployTestState.DescribeErrorCode = $errorCode
        $global:aitcDeployTestState.Requests = @()
        $caught = $null
        try { & (Join-Path $projectRoot 'scripts/deploy-stateful.ps1') -ConfigPath $configPath -ExecuteChangeSet 'missing-stateful' } catch { $caught = $_ }
        if ($null -eq $caught -or $caught.ToString() -notmatch "exit 254; AWS error: $errorCode" -or $caught.ToString() -match 'private stderr') { throw 'Describe failure must report the service code without disclosing output' }
        if (@($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation execute*' -or $_ -like 'cloudformation wait *' }).Count) { throw 'Describe failure must prevent execution and waiting' }
    }
    $global:aitcDeployTestState.DescribeErrorCode = $null
    foreach ($status in 'REVIEW_IN_PROGRESS','CREATE_COMPLETE','UPDATE_ROLLBACK_COMPLETE') {
        $global:aitcDeployTestState.Status = $status
        $global:aitcDeployTestState.Requests = @()
        & (Join-Path $projectRoot 'scripts/deploy.ps1') -ConfigPath $configPath -ExecuteChangeSet 'reviewed-test'
        $waiter = if ($status -eq 'REVIEW_IN_PROGRESS') { 'stack-create-complete' } else { 'stack-update-complete' }
        if (@($global:aitcDeployTestState.Requests | Where-Object { $_ -like "cloudformation wait $waiter *" }).Count -ne 1) { throw "Incorrect waiter for $status" }
    }
    foreach ($status in 'REVIEW_IN_PROGRESS','CREATE_COMPLETE','UPDATE_ROLLBACK_COMPLETE') {
        $global:aitcDeployTestState.StatefulStatus = $status
        $global:aitcDeployTestState.Requests = @()
        & (Join-Path $projectRoot 'scripts/deploy-stateful.ps1') -ConfigPath $configPath -ExecuteChangeSet 'reviewed-stateful'
        $waiter = if ($status -eq 'REVIEW_IN_PROGRESS') { 'stack-create-complete' } else { 'stack-update-complete' }
        if (@($global:aitcDeployTestState.Requests | Where-Object { $_ -like "cloudformation wait $waiter --stack-name bot-prod-stateful *" }).Count -ne 1) { throw "Incorrect stateful waiter for $status" }
        if (@($global:aitcDeployTestState.Requests | Where-Object { $_ -like 's3api *' -or $_ -like '*--stack-name bot-prod --*' }).Count) { throw 'Stateful execution touched the application stack or artifacts' }
    }
    $global:aitcDeployTestState.StatefulStatus = 'CREATE_COMPLETE'
    $config.Environment = 'dev'
    [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json))
    $global:aitcDeployTestState.Requests = @()
    $caught = $false
    try { & (Join-Path $projectRoot 'scripts/deploy-stateful.ps1') -ConfigPath $configPath -ExecuteChangeSet 'wrong-environment' } catch { $caught = $true }
    if (-not $caught -or @($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation execute*' }).Count) { throw 'Mismatched stateful environment must stop execution' }
    $global:aitcDeployTestState.ReviewedEnvironment = 'dev'
    & (Join-Path $projectRoot 'scripts/deploy-stateful.ps1') -ConfigPath $configPath -ExecuteChangeSet 'reviewed-dev'
    $global:aitcDeployTestState.ReviewedEnvironment = 'prod'
    $config.Remove('Environment')
    [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json))
    foreach ($failure in 'WrongStatefulOutput','MissingStatefulOutput','StatefulNotReady') {
        $global:aitcDeployTestState.Requests = @()
        if ($failure -eq 'WrongStatefulOutput') { $global:aitcDeployTestState.WrongStatefulOutput = $true }
        if ($failure -eq 'MissingStatefulOutput') { $global:aitcDeployTestState.StatefulOutputs.Remove('GatchaQueueArn') }
        if ($failure -eq 'StatefulNotReady') { $global:aitcDeployTestState.StatefulStatus = 'UPDATE_IN_PROGRESS' }
        $caught = $false
        try { & (Join-Path $projectRoot 'scripts/deploy.ps1') -ConfigPath $configPath -ExecuteChangeSet 'bad-stateful' } catch { $caught = $true }
        if (-not $caught -or @($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation execute*' }).Count) { throw "Invalid stateful dependency must stop execution: $failure" }
        $global:aitcDeployTestState.WrongStatefulOutput = $false
        $global:aitcDeployTestState.StatefulStatus = 'CREATE_COMPLETE'
        $global:aitcDeployTestState.StatefulOutputs.GatchaQueueArn = 'arn:aws:sqs:ap-northeast-1:123456789012:gatcha'
    }
    $global:aitcDeployTestState.WrongApplication = $true
    $global:aitcDeployTestState.Requests = @()
    $caught = $false
    try { & (Join-Path $projectRoot 'scripts/deploy.ps1') -ConfigPath $configPath -ExecuteChangeSet 'wrong-app' } catch { $caught = $true }
    if (-not $caught -or @($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation execute*' }).Count) { throw 'Mismatched configuration must stop execution' }
    $global:aitcDeployTestState.WrongApplication = $false
    $global:aitcDeployTestState.FailExecute = $true
    $global:aitcDeployTestState.Requests = @()
    $caught = $null
    try { & (Join-Path $projectRoot 'scripts/deploy.ps1') -ConfigPath $configPath -ExecuteChangeSet 'failed' } catch { $caught = $_ }
    if ($null -eq $caught -or $caught.ToString() -match 'private stderr' -or @($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation wait *' }).Count) { throw 'Native failure must stop without disclosing output' }
    $global:aitcDeployTestState.FailExecute = $false

    # Exercise preparation with fixture build/test scripts; never invoke real AWS or a real build.
    $fixtureScripts = Join-Path $temporaryDirectory 'fixture project/scripts'
    New-Item -ItemType Directory -Path $fixtureScripts -Force | Out-Null
    foreach ($name in 'deploy.ps1','deploy-stateful.ps1','common.ps1') { Copy-Item -LiteralPath (Join-Path $projectRoot "scripts/$name") -Destination $fixtureScripts }
    foreach ($name in 'template.yaml','stateful.template.yaml','requirements-dev.txt') { Copy-Item -LiteralPath (Join-Path $projectRoot $name) -Destination (Split-Path -Parent $fixtureScripts) }
    [IO.File]::WriteAllText((Join-Path $fixtureScripts 'test.ps1'), '$global:aitcDeployTestState.TestCalls++')
    [IO.File]::WriteAllText((Join-Path $fixtureScripts 'build.ps1'), '$global:aitcDeployTestState.BuildCalls++; Write-Output $global:aitcDeployTestState.Artifact')
    $global:aitcDeployTestState.Artifact = Join-Path $temporaryDirectory 'lambda-test.zip'
    [IO.File]::WriteAllText($global:aitcDeployTestState.Artifact, 'mock ZIP')
    foreach ($environment in 'prod','dev') {
      $config.Environment = $environment
      [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json))
      foreach ($existing in $false,$true) {
        $global:aitcDeployTestState.Existing = $existing
        $global:aitcDeployTestState.Requests = @()
        & (Join-Path $fixtureScripts 'deploy-stateful.ps1') -ConfigPath $configPath
        $arguments = $global:aitcDeployTestState.CreatedArguments
        $expectedType = if ($existing) { 'UPDATE' } else { 'CREATE' }
        if ($arguments[[Array]::IndexOf($arguments, '--change-set-type') + 1] -ne $expectedType -or $arguments[3] -ne 'bot-prod-stateful') { throw "Stateful change set has wrong type or stack (expected $expectedType): $($arguments -join ' ')" }
        $prepared = $global:aitcDeployTestState.CreatedParameters
        if ($prepared.Count -ne 1 -or $prepared[0].ParameterKey -cne 'Environment' -or $prepared[0].ParameterValue -cne $environment) { throw 'Stateful preparation must pass the configured environment' }
        if ('--capabilities' -in $arguments -or @($global:aitcDeployTestState.Requests | Where-Object { $_ -like 's3api *' -or $_ -like 'cloudformation execute*' }).Count) { throw 'Stateful preparation must only prepare infrastructure' }
        if ($global:aitcDeployTestState.BuildCalls -or $global:aitcDeployTestState.TestCalls) { throw 'Stateful preparation must not build Lambda or run the application pipeline' }
      }
    }
    $config.Remove('Environment')
    [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json))
    foreach ($existing in $false,$true) {
        $global:aitcDeployTestState.Existing = $existing
        $global:aitcDeployTestState.Requests = @()
        & (Join-Path $fixtureScripts 'deploy.ps1') -ConfigPath $configPath
        $prepared = $global:aitcDeployTestState.CreatedParameters
        foreach ($name in $global:aitcDeployTestState.StatefulOutputs.Keys) {
            $parameter = @($prepared | Where-Object ParameterKey -CEQ $name)
            if ($parameter.Count -ne 1 -or $parameter[0].ParameterValue -cne $global:aitcDeployTestState.StatefulOutputs[$name]) { throw "Application preparation lost stateful output: $name" }
        }
        $arguments = $global:aitcDeployTestState.CreatedArguments
        $expectedType = if ($existing) { 'UPDATE' } else { 'CREATE' }
        if ($arguments[[Array]::IndexOf($arguments, '--change-set-type') + 1] -ne $expectedType -or $arguments[3] -ne 'bot-prod' -or 'CAPABILITY_IAM' -notin $arguments) { throw 'Application change set has wrong type, stack or capabilities' }
        if (@($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation execute*' }).Count) { throw 'Application preparation must not execute changes' }
        if ($existing -and @($prepared | Where-Object { $_.ParameterKey -eq 'ThrottlingRateLimit' -and $_.UsePreviousValue }).Count -ne 1) { throw 'Application update must preserve throttling configuration' }
    }
    if ($global:aitcDeployTestState.BuildCalls -ne 2 -or $global:aitcDeployTestState.TestCalls -ne 2) { throw 'Application preparation skipped its own pipeline' }
    $global:aitcDeployTestState.FailLint = $true
    $global:aitcDeployTestState.Requests = @()
    $caught = $false
    try { & (Join-Path $fixtureScripts 'deploy-stateful.ps1') -ConfigPath $configPath } catch { $caught = $true }
    if (-not $caught -or @($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation create-change-set *' }).Count) { throw 'Lint failure must prevent stateful preparation' }
    $global:aitcDeployTestState.FailLint = $false
    $global:aitcDeployTestState.NoChanges = $true
    & (Join-Path $fixtureScripts 'deploy-stateful.ps1') -ConfigPath $configPath
    Write-Host 'Deployment tests passed: application/stateful preparation, outputs, waiters, reviewed parameters, failures'
} finally {
    Remove-Variable -Name aitcDeployTestState -Scope Global -ErrorAction SilentlyContinue
    if ((Split-Path -Parent ([IO.Path]::GetFullPath($temporaryDirectory))) -ne [IO.Path]::GetFullPath($PSScriptRoot)) { throw 'Unsafe test cleanup path' }
    Remove-Item -LiteralPath $temporaryDirectory -Recurse -Force
}
