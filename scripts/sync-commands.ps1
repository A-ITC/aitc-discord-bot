#requires -Version 7.4
[CmdletBinding(SupportsShouldProcess)]
param([string]$ConfigPath = (Join-Path $PSScriptRoot '../config/prod.json'))
. (Join-Path $PSScriptRoot 'common.ps1')
$config = Read-BotConfig $ConfigPath
Assert-GatchaConfig $config
if ($WhatIfPreference) { Write-Host "Would upsert /ping, /zako, /homeru, /mail and /gatcha in: $($config.AllowedGuildIds -join ', ')"; return }
$session = New-DiscordSession $config
try {
    if ($PSCmdlet.ShouldProcess(($config.AllowedGuildIds -join ', '), 'Register /ping, /zako, /homeru, /mail and /gatcha')) {
        foreach ($name in 'ping','zako','homeru','mail') {
            $definition = Get-Content -LiteralPath (Join-Path $PSScriptRoot "../commands/$name.json") -Raw | ConvertFrom-Json -AsHashtable
            Sync-GuildCommand $config $session $definition
        }
        Sync-GatchaCommands $config $session (Join-Path $PSScriptRoot '../commands')
    }
} finally { $session.Token = $null }
