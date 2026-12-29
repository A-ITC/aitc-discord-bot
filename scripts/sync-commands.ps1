#requires -Version 7.4
[CmdletBinding(SupportsShouldProcess)]
param([string]$ConfigPath = (Join-Path $PSScriptRoot '../config/prod.json'))
. (Join-Path $PSScriptRoot 'common.ps1')
$config = Read-BotConfig $ConfigPath
Assert-GatchaConfig $config
if ($WhatIfPreference) {
    Write-Host "Would upsert /ping, /zako, /homeru, /omikuji, /mail and /gatcha in: $($config.AllowedGuildIds -join ', ')"
    Write-Host "Would upsert /scheduled_post in AITC guild: $($config.AITCGuildId)"
    return
}
$session = New-DiscordSession $config
try {
    if ($PSCmdlet.ShouldProcess(($config.AllowedGuildIds -join ', '), 'Register /ping, /zako, /homeru, /omikuji, /mail, /gatcha and /scheduled_post')) {
        foreach ($name in 'ping','zako','homeru','omikuji','mail') {
            $definition = Get-Content -LiteralPath (Join-Path $PSScriptRoot "../commands/$name.json") -Raw | ConvertFrom-Json -AsHashtable
            Sync-GuildCommand $config $session $definition
        }
        Sync-GatchaCommands $config $session (Join-Path $PSScriptRoot '../commands')
        $definition = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../commands/scheduled_post.json') -Raw | ConvertFrom-Json -AsHashtable
        Sync-GuildCommand $config $session $definition -GuildIds @($config.AITCGuildId)
    }
} finally { $session.Token = $null }
