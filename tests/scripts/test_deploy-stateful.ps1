#requires -Version 7.4
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../support/deployment.ps1')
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
    $fixtureScripts = New-DeploymentProject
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
    $global:aitcDeployTestState.FailLint = $true
    $global:aitcDeployTestState.Requests = @()
    $caught = $false
    try { & (Join-Path $fixtureScripts 'deploy-stateful.ps1') -ConfigPath $configPath } catch { $caught = $true }
    if (-not $caught -or @($global:aitcDeployTestState.Requests | Where-Object { $_ -like 'cloudformation create-change-set *' }).Count) { throw 'Lint failure must prevent stateful preparation' }
    $global:aitcDeployTestState.FailLint = $false
    $global:aitcDeployTestState.NoChanges = $true
    & (Join-Path $fixtureScripts 'deploy-stateful.ps1') -ConfigPath $configPath
    Write-Host 'deploy-stateful tests passed'
} finally { Remove-DeploymentFixture }
