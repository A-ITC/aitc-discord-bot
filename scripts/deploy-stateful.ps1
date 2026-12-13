#requires -Version 7.4
[CmdletBinding()]
param(
    [string]$ConfigPath = (Join-Path $PSScriptRoot '../config/prod.json'),
    [string]$ExecuteChangeSet
)
& (Join-Path $PSScriptRoot 'deploy.ps1') -ConfigPath $ConfigPath -ExecuteChangeSet $ExecuteChangeSet -Stateful
