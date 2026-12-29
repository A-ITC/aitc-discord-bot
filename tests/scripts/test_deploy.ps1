#requires -Version 7.4
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../support/deployment.ps1')
try {
    foreach ($status in 'REVIEW_IN_PROGRESS','CREATE_COMPLETE','UPDATE_ROLLBACK_COMPLETE') {
        $global:aitcDeployTestState.Status = $status
        $global:aitcDeployTestState.Requests = @()
        & (Join-Path $projectRoot 'scripts/deploy.ps1') -ConfigPath $configPath -ExecuteChangeSet 'reviewed-test'
        $waiter = if ($status -eq 'REVIEW_IN_PROGRESS') { 'stack-create-complete' } else { 'stack-update-complete' }
        if (@($global:aitcDeployTestState.Requests | Where-Object { $_ -like "cloudformation wait $waiter *" }).Count -ne 1) { throw "Incorrect waiter for $status" }
    }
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
    $fixtureScripts = New-DeploymentProject
    foreach ($existing in $false,$true) {
        if ($existing) {
            $config.AnnouncementChannelId = '333333333333333333'
            [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json))
        }
        $global:aitcDeployTestState.Existing = $existing
        $global:aitcDeployTestState.Requests = @()
        & (Join-Path $fixtureScripts 'deploy.ps1') -ConfigPath $configPath
        $prepared = $global:aitcDeployTestState.CreatedParameters
        foreach ($name in $global:aitcDeployTestState.StatefulOutputs.Keys) {
            $parameter = @($prepared | Where-Object ParameterKey -CEQ $name)
            if ($parameter.Count -ne 1 -or $parameter[0].ParameterValue -cne $global:aitcDeployTestState.StatefulOutputs[$name]) { throw "Application preparation lost stateful output: $name" }
        }
        $announcement = @($prepared | Where-Object ParameterKey -CEQ 'AnnouncementChannelId')
        if ($announcement.Count -ne 1 -or $announcement[0].ParameterValue -cne ($config['AnnouncementChannelId'] ?? '')) { throw 'Application preparation lost the announcement channel setting' }
        $arguments = $global:aitcDeployTestState.CreatedArguments
        $expectedType = if ($existing) { 'UPDATE' } else { 'CREATE' }
        if ($arguments[[Array]::IndexOf($arguments, '--change-set-type') + 1] -ne $expectedType -or $arguments[3] -ne 'bot-prod' -or 'CAPABILITY_IAM' -notin $arguments) { throw 'Application change set has wrong type, stack or capabilities' }
        if (@($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation execute*' }).Count) { throw 'Application preparation must not execute changes' }
        if ($existing -and @($prepared | Where-Object { $_.ParameterKey -eq 'ThrottlingRateLimit' -and $_.UsePreviousValue }).Count -ne 1) { throw 'Application update must preserve throttling configuration' }
    }
    if ($global:aitcDeployTestState.BuildCalls -ne 2 -or $global:aitcDeployTestState.TestCalls -ne 2) { throw 'Application preparation skipped its own pipeline' }
    Write-Host 'deploy tests passed'
} finally { Remove-DeploymentFixture }
