#requires -Version 7.4
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Read-BotConfig {
    param([Parameter(Mandatory)][string]$Path)
    $config = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json -AsHashtable
    foreach ($name in 'AwsProfile', 'AwsRegion', 'StackName', 'ArtifactBucket', 'BotTokenParameterName') {
        if (-not $config.ContainsKey($name) -or $config[$name] -isnot [string] -or [string]::IsNullOrWhiteSpace($config[$name])) {
            throw "Missing configuration: $name"
        }
    }
    if ($config.DiscordApplicationId -isnot [string] -or $config.DiscordApplicationId -cnotmatch '^[0-9]{17,20}$') { throw 'Invalid DiscordApplicationId' }
    if ($config.DiscordPublicKey -isnot [string] -or $config.DiscordPublicKey -cnotmatch '^[0-9a-fA-F]{64}$') { throw 'Invalid DiscordPublicKey' }
    if ($config.AllowedGuildIds -isnot [array] -or $config.AllowedGuildIds.Count -eq 0) { throw 'AllowedGuildIds must be a nonempty array' }
    foreach ($id in @($config.AllowedGuildIds) + @($config['LegacyGuildIds'] ?? @())) {
        if ($id -isnot [string] -or $id -cnotmatch '^[0-9]{17,20}$') { throw 'Guild IDs must be snowflake strings' }
    }
    $config.AllowedGuildIds = @($config.AllowedGuildIds | Sort-Object -Unique)
    if ($config.AwsRegion -notmatch '^[a-z]{2}(-[a-z]+)+-[0-9]+$') { throw 'Invalid AwsRegion' }
    if ($config.StackName -notmatch '^[A-Za-z][A-Za-z0-9-]{0,127}$') { throw 'Invalid StackName' }
    if (-not $config.ContainsKey('Environment')) { $config.Environment = 'prod' }
    if ($config.Environment -isnot [string] -or $config.Environment -cnotin 'dev','prod') { throw 'Environment must be dev or prod' }
    if (-not $config.ContainsKey('StatefulStackName')) { $config.StatefulStackName = "$($config.StackName)-stateful" }
    if ($config.StatefulStackName -isnot [string] -or $config.StatefulStackName -cnotmatch '^[A-Za-z][A-Za-z0-9-]{0,127}$' -or $config.StatefulStackName -ceq $config.StackName) { throw 'StatefulStackName must be a valid stack name different from StackName' }
    if ($config.BotTokenParameterName -notmatch '^/[A-Za-z0-9_./-]+$') { throw 'Invalid BotTokenParameterName' }
    if ($config.ContainsKey('AnnouncementChannelId') -and ($config.AnnouncementChannelId -isnot [string] -or $config.AnnouncementChannelId -cnotmatch '^([0-9]{17,20})?$')) { throw 'Invalid AnnouncementChannelId' }
    return $config
}

function Invoke-AwsJson {
    param([hashtable]$Config, [string[]]$Arguments)
    $output = & aws @Arguments --profile $Config.AwsProfile --region $Config.AwsRegion --no-cli-pager --output json 2>&1
    if ($LASTEXITCODE -ne 0) {
        $exitCode = $LASTEXITCODE
        # Keep service error codes for diagnosis without exposing response bodies or secrets.
        $errorCode = [regex]::Match(($output -join "`n"), 'An error occurred \(([A-Za-z][A-Za-z0-9_.-]*)\) when calling ')
        $detail = if ($errorCode.Success) { "; AWS error: $($errorCode.Groups[1].Value)" } else { '' }
        throw "AWS operation failed: $($Arguments[0]) $($Arguments[1]) (exit $exitCode$detail)"
    }
    $text = $output -join "`n"
    if (-not [string]::IsNullOrWhiteSpace($text)) {
        return ConvertFrom-Json -InputObject $text -AsHashtable -Depth 100
    }
}

function Get-StatefulParameters {
    param([hashtable]$Config)
    $response = Invoke-AwsJson $Config @('cloudformation','describe-stacks','--stack-name',$Config.StatefulStackName)
    if (@($response.Stacks).Count -ne 1 -or $response.Stacks[0].StackStatus -notin 'CREATE_COMPLETE','UPDATE_COMPLETE','UPDATE_ROLLBACK_COMPLETE','IMPORT_COMPLETE','IMPORT_ROLLBACK_COMPLETE') {
        throw 'Stateful stack is not ready; deploy or import it before deploying the application'
    }
    $parameters = @{}
    foreach ($name in 'MasterTableName','MasterTableArn','GatchaTableName','GatchaTableArn','GatchaQueueUrl','GatchaQueueArn','GatchaDeadLetterQueueUrl') {
        $output = @($response.Stacks[0].Outputs | Where-Object OutputKey -CEQ $name)
        if ($output.Count -ne 1 -or $output[0].OutputValue -isnot [string] -or [string]::IsNullOrWhiteSpace($output[0].OutputValue)) { throw "Missing stateful stack output: $name" }
        $parameters[$name] = $output[0].OutputValue
    }
    return $parameters
}

function Assert-AwsHistoryDisabled {
    param([hashtable]$Config)
    $history = & aws configure get cli_history --profile $Config.AwsProfile 2>&1
    if ($LASTEXITCODE -gt 1 -or ($LASTEXITCODE -eq 0 -and ($history -join '').Trim() -ne 'disabled')) {
        throw 'Disable AWS CLI history for this profile before handling the Bot Token'
    }
}

function Invoke-Discord {
    param([hashtable]$Session, [ValidateSet('GET','POST','DELETE')][string]$Method, [string]$Path, $Body)
    if ($Path -notmatch '^/(applications|users)/' -or $Path.Contains('..')) { throw 'Invalid Discord API path' }
    $elapsed = 0.0
    for ($attempt = 0; $attempt -lt 5; $attempt++) {
        $parameters = @{
            Uri = "https://discord.com/api/v10$Path"; Method = $Method
            Headers = @{ Authorization = "Bot $($Session.Token)"; 'User-Agent' = 'DiscordBot (https://github.com/A-ITC/aitc-discord-bot, 1.0)' }
            SkipHttpErrorCheck = $true; MaximumRedirection = 0; TimeoutSec = 20
        }
        if ($null -ne $Body) {
            $parameters.ContentType = 'application/json; charset=utf-8'
            $parameters.Body = [Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Depth 100 -Compress))
        }
        try { $response = Invoke-WebRequest @parameters }
        catch { throw "Discord transport failed: $Method $Path" }
        $content = $null
        if (-not [string]::IsNullOrWhiteSpace($response.Content)) {
            try { $content = ConvertFrom-Json -InputObject $response.Content -AsHashtable -Depth 100 }
            catch { throw "Discord returned invalid JSON: $Method $Path" }
        }
        if ($response.StatusCode -eq 429) {
            $delay = if ($content -is [hashtable] -and $content.ContainsKey('retry_after')) { [double]$content.retry_after } else { -1 }
            if (-not [double]::IsFinite($delay) -or $delay -lt 0 -or ($elapsed + $delay) -gt 30 -or $attempt -eq 4) {
                throw 'Discord rate limit retry budget exhausted'
            }
            $elapsed += $delay
            Start-Sleep -Milliseconds ([int][Math]::Ceiling($delay * 1000))
            continue
        }
        if ($response.StatusCode -lt 200 -or $response.StatusCode -ge 300) {
            throw "Discord request failed: $Method $Path (HTTP $($response.StatusCode))"
        }
        return $content
    }
}

function New-DiscordSession {
    param([hashtable]$Config)
    Assert-AwsHistoryDisabled $Config
    $parameter = Invoke-AwsJson $Config @('ssm','get-parameter','--name',$Config.BotTokenParameterName,'--with-decryption')
    if ($parameter.Parameter.Type -ne 'SecureString' -or [string]::IsNullOrWhiteSpace($parameter.Parameter.Value)) { throw 'Bot token must be a nonempty SecureString' }
    $session = @{ Token = $parameter.Parameter.Value }
    $app = Invoke-Discord $session GET '/applications/@me'
    if ($app.id -cne $Config.DiscordApplicationId) { throw 'Bot token belongs to another Discord application' }
    $session.ApplicationId = $app.id
    $session.EndpointUrl = $app['interactions_endpoint_url']
    return $session
}

function Get-InstalledGuildIds {
    param([hashtable]$Session)
    $ids = [Collections.Generic.List[string]]::new()
    $after = '0'
    do {
        $page = @(Invoke-Discord $Session GET "/users/@me/guilds?limit=200&after=$after")
        foreach ($guild in $page) {
            if ($guild.id -isnot [string] -or $guild.id -notmatch '^[0-9]{17,20}$') { throw 'Invalid guild inventory response' }
            $ids.Add($guild.id)
        }
        if ($page.Count -gt 0) {
            $last = ($page.id | Sort-Object { [decimal]$_ } | Select-Object -Last 1)
            if ([decimal]$last -le [decimal]$after) { throw 'Guild inventory pagination did not advance' }
            $after = $last
        }
    } while ($page.Count -eq 200)
    return @($ids | Sort-Object -Unique)
}

function ConvertTo-CanonicalJson {
    param($Value)
    if ($Value -is [Collections.IDictionary]) {
        $pairs = foreach ($key in ($Value.Keys | Sort-Object -CaseSensitive)) {
            (ConvertTo-Json -InputObject ([string]$key) -Compress) + ':' + (ConvertTo-CanonicalJson $Value[$key])
        }
        return '{' + ($pairs -join ',') + '}'
    }
    if ($Value -is [array]) {
        $items = foreach ($item in $Value) { ConvertTo-CanonicalJson $item }
        return '[' + ($items -join ',') + ']'
    }
    return ConvertTo-Json -InputObject $Value -Depth 100 -Compress
}

function Write-AtomicJson {
    param([string]$Path, $Value)
    $fullPath = [IO.Path]::GetFullPath($Path)
    $parent = Split-Path -Parent $fullPath
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    $temporary = Join-Path $parent ([guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($temporary, (ConvertTo-Json -InputObject $Value -Depth 100), [Text.UTF8Encoding]::new($false))
        [IO.File]::Move($temporary, $fullPath, $true)
    } finally {
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
    }
}

function Get-CommandDefinition {
    param([hashtable]$Command, [string]$Scope)
    $fields = @('type','name','name_localizations','description','description_localizations','options','default_member_permissions','nsfw')
    if ($Scope -eq 'global') { $fields += @('integration_types','contexts','dm_permission') }
    $definition = @{}
    foreach ($key in $fields) { if ($Command.ContainsKey($key)) { $definition[$key] = $Command[$key] } }
    return $definition
}

function ConvertTo-ComparableCommandOptions {
    param($Options)
    if ($null -eq $Options) { return ,@() }
    if ($Options -isnot [array]) { return ,$Options }
    $normalized = foreach ($option in $Options) {
        if ($option -isnot [Collections.IDictionary]) { $option; continue }
        $copy = @{}
        foreach ($key in $option.Keys) {
            $value = $option[$key]
            if ($key -in 'required','autocomplete' -and $value -is [bool] -and -not $value) { continue }
            if ($key -in 'name_localizations','description_localizations' -and
                ($null -eq $value -or ($value -is [Collections.IDictionary] -and $value.Count -eq 0))) { continue }
            if ($key -in 'options','choices','channel_types' -and
                ($null -eq $value -or ($value -is [array] -and $value.Count -eq 0))) { continue }
            if ($key -eq 'options') { $value = ConvertTo-ComparableCommandOptions $value }
            if ($key -eq 'choices' -and $value -is [array]) {
                $value = @(foreach ($choice in $value) {
                    if ($choice -isnot [Collections.IDictionary]) { $choice; continue }
                    $normalizedChoice = @{}
                    foreach ($choiceKey in $choice.Keys) {
                        $choiceValue = $choice[$choiceKey]
                        if ($choiceKey -eq 'name_localizations' -and
                            ($null -eq $choiceValue -or ($choiceValue -is [Collections.IDictionary] -and $choiceValue.Count -eq 0))) { continue }
                        $normalizedChoice[$choiceKey] = $choiceValue
                    }
                    $normalizedChoice
                })
            }
            $copy[$key] = $value
        }
        $copy
    }
    return ,@($normalized)
}

function Find-CommandDefinitionDifference {
    param($Actual, $Expected, [string]$Path)
    if ($Actual -is [Collections.IDictionary] -and $Expected -is [Collections.IDictionary]) {
        foreach ($key in @(@($Actual.Keys) + @($Expected.Keys) | Sort-Object -Unique -CaseSensitive)) {
            if (-not $Actual.Contains($key) -or -not $Expected.Contains($key)) { return "$Path.$key" }
            $difference = Find-CommandDefinitionDifference $Actual[$key] $Expected[$key] "$Path.$key"
            if ($null -ne $difference) { return $difference }
        }
        return $null
    }
    if ($Actual -is [array] -and $Expected -is [array]) {
        if ($Actual.Count -ne $Expected.Count) { return "$Path.Count" }
        for ($index = 0; $index -lt $Expected.Count; $index++) {
            $difference = Find-CommandDefinitionDifference $Actual[$index] $Expected[$index] "$Path[$index]"
            if ($null -ne $difference) { return $difference }
        }
        return $null
    }
    if ((ConvertTo-CanonicalJson $Actual) -cne (ConvertTo-CanonicalJson $Expected)) { return $Path }
    return $null
}

function Assert-CommandDefinition {
    param([hashtable]$Actual, [hashtable]$Expected)
    foreach ($key in $Expected.Keys) {
        $actualValue = $Actual[$key]
        $expectedValue = $Expected[$key]
        if ($key -eq 'options') {
            $actualValue = ConvertTo-ComparableCommandOptions $actualValue
            $expectedValue = ConvertTo-ComparableCommandOptions $expectedValue
        }
        $difference = Find-CommandDefinitionDifference $actualValue $expectedValue $key
        if ($null -ne $difference) { throw "Registered command differs: $difference" }
    }
}

function Sync-GuildCommand {
    param([hashtable]$Config, [hashtable]$Session, [hashtable]$Definition, [string[]]$GuildIds = $Config.AllowedGuildIds)
    foreach ($guildId in $GuildIds) {
        $path = "/applications/$($Config.DiscordApplicationId)/guilds/$guildId/commands"
        $registered = Invoke-Discord $Session POST $path $Definition
        $actual = Invoke-Discord $Session GET "$path/$($registered.id)"
        Assert-CommandDefinition $actual $Definition
        Write-Host "Verified /$($Definition.name) in guild $guildId"
    }
}

function Get-CommandSnapshot {
    param([hashtable]$Config, [hashtable]$Session)
    $guildIds = @(@(Get-InstalledGuildIds $Session) + $Config.AllowedGuildIds + @($Config['LegacyGuildIds'] ?? @()) | Sort-Object -Unique)
    $scopes = [Collections.Generic.List[object]]::new()
    $appPath = "/applications/$($Config.DiscordApplicationId)"
    $scopes.Add(@{ Scope = 'global'; Commands = @(Invoke-Discord $Session GET "$appPath/commands?with_localizations=true") })
    $permissions = @{}
    foreach ($guildId in $guildIds) {
        $scopes.Add(@{ Scope = $guildId; Commands = @(Invoke-Discord $Session GET "$appPath/guilds/$guildId/commands?with_localizations=true") })
        $permissions[$guildId] = @(Invoke-Discord $Session GET "$appPath/guilds/$guildId/commands/permissions")
    }
    foreach ($scope in $scopes) {
        foreach ($command in $scope.Commands) {
            if ($command.type -notin 1,2,3 -or $command.id -notmatch '^[0-9]{17,20}$') { throw 'Inventory includes an unsupported command; review before migration' }
        }
    }
    return @{
        SchemaVersion = 1; ApplicationId = $Config.DiscordApplicationId
        EndpointUrl = $Session.EndpointUrl; AllowedGuildIds = @($Config.AllowedGuildIds)
        GuildIds = $guildIds; Scopes = $scopes.ToArray(); Permissions = $permissions
    }
}

function Assert-MigrationUnchanged {
    param([hashtable]$Snapshot, [hashtable]$Current, [string[]]$Attempted)
    foreach ($field in 'ApplicationId','AllowedGuildIds','GuildIds') {
        if ((ConvertTo-CanonicalJson $Snapshot[$field]) -cne (ConvertTo-CanonicalJson $Current[$field])) { throw "Migration inventory changed: $field" }
    }
    $removed = @{}
    foreach ($scope in $Snapshot.Scopes) {
        $liveScopes = @($Current.Scopes | Where-Object Scope -CEQ $scope.Scope)
        if ($liveScopes.Count -ne 1) { throw 'Migration scope changed' }
        $live = $liveScopes[0]
        foreach ($command in $live.Commands) {
            $saved = @($scope.Commands | Where-Object id -CEQ $command.id)
            if ($saved.Count -ne 1 -or (ConvertTo-CanonicalJson $saved[0]) -cne (ConvertTo-CanonicalJson $command)) { throw 'Command changed since backup' }
        }
        foreach ($command in $scope.Commands) {
            if ($command.id -cnotin @($live.Commands | ForEach-Object { $_.id })) {
                if ("$($scope.Scope)/$($command.id)" -cnotin $Attempted) { throw 'Command disappeared outside this migration' }
                $removed[$command.id] = $true
            }
        }
    }
    foreach ($guildId in $Snapshot.GuildIds) {
        $before = @($Snapshot.Permissions[$guildId] | Where-Object { -not $removed.ContainsKey($_.id) } | Sort-Object id)
        $after = @($Current.Permissions[$guildId] | Where-Object { -not $removed.ContainsKey($_.id) } | Sort-Object id)
        if ((ConvertTo-CanonicalJson $before) -cne (ConvertTo-CanonicalJson $after)) { throw 'Command permissions changed since backup' }
    }
}

function Assert-CommandBackup {
    param([hashtable]$Snapshot, [hashtable]$Config)
    if ($Snapshot['SchemaVersion'] -ne 1 -or $Snapshot['ApplicationId'] -cne $Config.DiscordApplicationId) { throw 'Backup does not match this application/schema' }
    foreach ($field in 'GuildIds','AllowedGuildIds','Scopes') {
        if ($Snapshot[$field] -isnot [array]) { throw "Invalid backup field: $field" }
    }
    foreach ($id in @($Snapshot.GuildIds) + @($Snapshot.AllowedGuildIds)) {
        if ($id -isnot [string] -or $id -cnotmatch '^[0-9]{17,20}$') { throw 'Invalid guild ID in backup' }
    }
    if ((ConvertTo-CanonicalJson @($Snapshot.AllowedGuildIds | Sort-Object -Unique)) -cne (ConvertTo-CanonicalJson @($Config.AllowedGuildIds | Sort-Object -Unique))) { throw 'Backup allowed guilds do not match configuration' }
    $expectedScopes = @(@('global') + $Snapshot.GuildIds | Sort-Object)
    $actualScopes = @($Snapshot.Scopes | ForEach-Object { $_.Scope } | Sort-Object)
    if ((ConvertTo-CanonicalJson $expectedScopes) -cne (ConvertTo-CanonicalJson $actualScopes)) { throw 'Invalid backup scopes' }
    foreach ($scope in $Snapshot.Scopes) {
        if ($scope.Commands -isnot [array]) { throw 'Invalid backup commands' }
        $ids = @{}
        foreach ($command in $scope.Commands) {
            if ($command -isnot [hashtable] -or $command['id'] -isnot [string] -or $command.id -notmatch '^[0-9]{17,20}$' -or $command['type'] -notin 1,2,3 -or $command['name'] -isnot [string] -or $ids.ContainsKey($command.id)) { throw 'Invalid or duplicate backup command' }
            $ids[$command.id] = $true
        }
    }
    if ($Snapshot['Permissions'] -isnot [hashtable]) { throw 'Invalid backup permissions' }
    foreach ($guildId in $Snapshot.GuildIds) {
        if ($Snapshot.Permissions[$guildId] -isnot [array]) { throw 'Missing backup permissions' }
    }
}

function Invoke-CommandMigration {
    param([hashtable]$Config, [hashtable]$Session, [hashtable]$Snapshot, [string]$BackupPath)
    $hash = (Get-FileHash -LiteralPath $BackupPath -Algorithm SHA256).Hash
    $statePath = "$BackupPath.state.json"
    $state = if (Test-Path -LiteralPath $statePath) { Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json -AsHashtable } else { @{ BackupHash = $hash; Attempted = @(); Deleted = @() } }
    if ($state.BackupHash -cne $hash) { throw 'Migration backup changed; refusing to reuse journal' }
    $current = Get-CommandSnapshot $Config $Session
    Assert-MigrationUnchanged $Snapshot $current $state.Attempted
    foreach ($scope in $Snapshot.Scopes) {
        $path = "/applications/$($Config.DiscordApplicationId)"
        if ($scope.Scope -ne 'global') { $path += "/guilds/$($scope.Scope)" }
        foreach ($command in $scope.Commands) {
            $key = "$($scope.Scope)/$($command.id)"
            $liveScope = @($current.Scopes | Where-Object Scope -CEQ $scope.Scope)[0]
            if ($command.id -cnotin @($liveScope.Commands | ForEach-Object { $_.id })) { continue }
            $liveCommands = @(Invoke-Discord $Session GET "$path/commands?with_localizations=true")
            $matches = @($liveCommands | Where-Object id -CEQ $command.id)
            if ($matches.Count -ne 1 -or (ConvertTo-CanonicalJson $command) -cne (ConvertTo-CanonicalJson $matches[0])) { throw 'Command changed immediately before deletion' }
            if ($key -cnotin $state.Attempted) { $state.Attempted += $key }
            Write-AtomicJson $statePath $state
            $null = Invoke-Discord $Session DELETE "$path/commands/$($command.id)"
            $state.Deleted = @($state.Deleted + $key | Sort-Object -Unique)
            Write-AtomicJson $statePath $state
            Write-Host "Deleted $key"
        }
    }
    $after = Get-CommandSnapshot $Config $Session
    Assert-MigrationUnchanged $Snapshot $after $state.Attempted
    if (@($after.Scopes | ForEach-Object { $_.Commands }).Count -ne 0) { throw 'Legacy commands remain; migration incomplete' }
}

function Restore-CommandSnapshot {
    param([hashtable]$Config, [hashtable]$Session, [hashtable]$Snapshot, [hashtable]$PingDefinition)
    $current = Get-CommandSnapshot $Config $Session
    if ((ConvertTo-CanonicalJson $Snapshot.GuildIds) -cne (ConvertTo-CanonicalJson $current.GuildIds)) { throw 'Guild inventory changed before restoration' }
    # Validate every current command before any write. Never overwrite an unrelated command.
    $remove = @()
    foreach ($scope in $current.Scopes) {
        $savedScope = @($Snapshot.Scopes | Where-Object Scope -CEQ $scope.Scope)[0]
        foreach ($command in $scope.Commands) {
            $isNewPing = $false
            if ($scope.Scope -cin $Config.AllowedGuildIds -and $command.name -ceq 'ping' -and $command.type -eq 1) {
                try { Assert-CommandDefinition $command $PingDefinition; $isNewPing = $true } catch { }
            }
            if ($isNewPing) { $remove += @{ Scope = $scope.Scope; Command = $command }; continue }
            $saved = @($savedScope.Commands | Where-Object { $_.name -ceq $command.name -and $_.type -eq $command.type })
            if ($saved.Count -ne 1) { throw 'Unrelated command exists; restoration stopped' }
            Assert-CommandDefinition $command (Get-CommandDefinition $saved[0] $scope.Scope)
        }
    }
    foreach ($item in $remove) {
        $null = Invoke-Discord $Session DELETE "/applications/$($Config.DiscordApplicationId)/guilds/$($item.Scope)/commands/$($item.Command.id)"
    }
    foreach ($scope in $Snapshot.Scopes) {
        $path = "/applications/$($Config.DiscordApplicationId)"
        if ($scope.Scope -ne 'global') { $path += "/guilds/$($scope.Scope)" }
        foreach ($command in $scope.Commands) {
            $definition = Get-CommandDefinition $command $scope.Scope
            $registered = Invoke-Discord $Session POST "$path/commands" $definition
            $actual = Invoke-Discord $Session GET "$path/commands/$($registered.id)"
            Assert-CommandDefinition $actual $definition
        }
    }
    Write-Host 'Restore endpoint URL, command permission overrides in Discord, and the old process manually; command IDs may have changed.'
}


function Assert-GatchaConfig {
    param([hashtable]$Config)
    if ($Config['AITCGuildId'] -isnot [string] -or $Config.AITCGuildId -cnotmatch '^[0-9]{17,20}$' -or $Config.AITCGuildId -cnotin $Config.AllowedGuildIds) { throw 'AITCGuildId must be an allowed guild ID string' }
    if ($Config['WebProfileBaseUrl'] -isnot [string] -or $Config.WebProfileBaseUrl -cnotmatch '^https://[A-Za-z0-9.-]+/?$') { throw 'Invalid WebProfileBaseUrl' }
}

function Sync-GatchaCommands {
    param([hashtable]$Config, [hashtable]$Session, [string]$DefinitionsPath)
    Assert-GatchaConfig $Config
    foreach ($guildId in $Config.AllowedGuildIds) {
        $names = if ($guildId -ceq $Config.AITCGuildId) { @('gatcha','gatcha-register','gatcha-remove') } else { @('gatcha') }
        foreach ($name in $names) {
            $definition = Get-Content -LiteralPath (Join-Path $DefinitionsPath "$name.json") -Raw | ConvertFrom-Json -AsHashtable
            if ($name -eq 'gatcha' -and $guildId -cne $Config.AITCGuildId) { $definition.options = @($definition.options | Where-Object name -CEQ 'draw') }
            $path = "/applications/$($Config.DiscordApplicationId)/guilds/$guildId/commands"
            $registered = Invoke-Discord $Session POST $path $definition
            $actual = Invoke-Discord $Session GET "$path/$($registered.id)"
            Assert-CommandDefinition $actual $definition
            Write-Host "Verified $($definition.name) in guild $guildId"
        }
    }
}
