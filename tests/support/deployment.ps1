#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$deploymentFixtureRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$temporaryDirectory = Join-Path $deploymentFixtureRoot ('tmp-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temporaryDirectory | Out-Null
$config = @{AwsProfile='test';AwsRegion='ap-northeast-1';StackName='bot-prod';ArtifactBucket='bucket';BotTokenParameterName='/bot/token';DiscordApplicationId='111111111111111111';DiscordPublicKey=('a'*64);AllowedGuildIds=@('222222222222222222')}
$config.AITCGuildId = '222222222222222222'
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
                @{ParameterKey='AITCGuildId';ParameterValue='222222222222222222'},
                @{ParameterKey='AnnouncementChannelId';ParameterValue=''},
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

function New-DeploymentProject {
    $fixtureScripts = Join-Path $temporaryDirectory 'fixture project/scripts'
    New-Item -ItemType Directory -Path $fixtureScripts -Force | Out-Null
    foreach ($name in 'deploy.ps1','deploy-stateful.ps1','common.ps1') { Copy-Item -LiteralPath (Join-Path $projectRoot "scripts/$name") -Destination $fixtureScripts }
    foreach ($name in 'template.yaml','stateful.template.yaml','requirements-dev.txt') { Copy-Item -LiteralPath (Join-Path $projectRoot $name) -Destination (Split-Path -Parent $fixtureScripts) }
    [IO.File]::WriteAllText((Join-Path $fixtureScripts 'test.ps1'), '$global:aitcDeployTestState.TestCalls++')
    [IO.File]::WriteAllText((Join-Path $fixtureScripts 'build.ps1'), '$global:aitcDeployTestState.BuildCalls++; Write-Output $global:aitcDeployTestState.Artifact')
    $global:aitcDeployTestState.Artifact = Join-Path $temporaryDirectory 'lambda-test.zip'
    [IO.File]::WriteAllText($global:aitcDeployTestState.Artifact, 'mock ZIP')
    return $fixtureScripts
}

function Remove-DeploymentFixture {
    Remove-Variable -Name aitcDeployTestState -Scope Global -ErrorAction SilentlyContinue
    $resolvedTemporaryDirectory = [IO.Path]::GetFullPath($temporaryDirectory)
    if ((Split-Path -Parent $resolvedTemporaryDirectory) -ne $deploymentFixtureRoot) { throw 'Unsafe test cleanup path' }
    Remove-Item -LiteralPath $resolvedTemporaryDirectory -Recurse -Force
}
