#requires -Version 7.4
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../scripts/common.ps1')
$config = @{
    DiscordApplicationId='111111111111111111'
    AllowedGuildIds=@('222222222222222222','222222222222222223')
    GatchaSourceGuildId='222222222222222222'
    WebProfileBaseUrl='https://a-i-t-c.com'
}
$script:gatchaRequests = @()
$script:gatchaDefinition = $null
function Add-DiscordOptionDefaults($Options) {
    foreach ($option in $Options) {
        $option.name_localizations = $null
        $option.description_localizations = @{}
        if (-not $option.Contains('required')) { $option.required = $false }
        if (-not $option.Contains('autocomplete')) { $option.autocomplete = $false }
        if ($option.Contains('choices')) {
            foreach ($choice in $option.choices) { $choice.name_localizations = $null }
        }
        if ($option.Contains('options')) { Add-DiscordOptionDefaults $option.options }
        else { $option.options = @() }
    }
}
function Invoke-Discord {
    param($Session,$Method,$Path,$Body)
    $script:gatchaRequests += @{Method=$Method;Path=$Path;Body=$Body}
    if ($Method -eq 'POST') {
        $script:gatchaDefinition = $Body
        return @{id='333333333333333333'}
    }
    $registered = $script:gatchaDefinition | ConvertTo-Json -Depth 100 | ConvertFrom-Json -AsHashtable -Depth 100
    if ($registered.Contains('options')) { Add-DiscordOptionDefaults $registered.options }
    return $registered
}
Sync-GatchaCommands $config @{} (Join-Path $PSScriptRoot '../commands')
$writes = @($script:gatchaRequests | Where-Object Method -CEQ 'POST')
if ($writes.Count -ne 4) { throw 'Expected three source-guild commands and one destination-guild command' }
$source = @($writes | Where-Object { $_.Path -like '*/guilds/222222222222222222/commands' })
$destination = @($writes | Where-Object { $_.Path -like '*/guilds/222222222222222223/commands' })
if ($source.Count -ne 3 -or $destination.Count -ne 1) { throw 'Incorrect command registration scopes' }
if ($destination[0].Body.options.Count -ne 1 -or $destination[0].Body.options[0].name -cne 'draw') { throw 'Destination guild should expose draw only' }
if (@($source | Where-Object { $_.Body.name -eq 'gatcha' })[0].Body.options.Count -ne 3) { throw 'Source guild should expose all management groups' }
if (@($script:gatchaRequests | Where-Object Method -CEQ 'GET').Count -ne 4) { throw 'All writes must be verified' }

$expected = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../commands/gatcha.json') -Raw | ConvertFrom-Json -AsHashtable
function Copy-CommandDefinition($Definition) {
    return $Definition | ConvertTo-Json -Depth 100 | ConvertFrom-Json -AsHashtable -Depth 100
}
$before = ConvertTo-CanonicalJson $expected
$actual = Copy-CommandDefinition $expected
Add-DiscordOptionDefaults $actual.options
$actualBefore = ConvertTo-CanonicalJson $actual
Assert-CommandDefinition $actual $expected
if ((ConvertTo-CanonicalJson $expected) -cne $before -or (ConvertTo-CanonicalJson $actual) -cne $actualBefore) { throw 'Comparison must not mutate definitions' }
Assert-CommandDefinition @{options=$null} @{options=@()}
$actual = Copy-CommandDefinition $expected
$actual.options[2].options[0].options[0].min_length = 18
$difference = Find-CommandDefinitionDifference $actual.options $expected.options 'options'
if ($difference -cne 'options[2].options[0].options[0].min_length') { throw "Expected a precise option difference path, got $difference" }
foreach ($change in @(
    { param($command); $command.options[0].options[0].required = $true },
    { param($command); $command.options[0].options[0].autocomplete = $true },
    { param($command); $command.options[0].options[0].choices[0].value = 'different' },
    { param($command); $command.options[0].options[0].choices[0].name = 'different' },
    { param($command); $command.options[0].options[0].choices[0].name_localizations = @{ja='different'} },
    { param($command); $command.options[0].description = 'different' },
    { param($command); $command.options[2].options[0].options[0].required = $false },
    { param($command); $command.options[2].options[0].options[0].min_length = 18 },
    { param($command); $command.options[0].options[0].type = 4 },
    { param($command); $command.options[0].options[0].channel_types = @(0) },
    { param($command); $command.options = @($command.options[1],$command.options[0],$command.options[2]) },
    { param($command); $command.options = @($command.options[0]) }
)) {
    $actual = Copy-CommandDefinition $expected
    Add-DiscordOptionDefaults $actual.options
    & $change $actual
    $caught = $false
    try { Assert-CommandDefinition $actual $expected } catch {
        if ($_.Exception.Message -notmatch 'Registered command differs: options') { throw }
        $caught = $true
    }
    if (-not $caught) { throw 'Meaningful option differences must still be rejected' }
}
$config.GatchaSourceGuildId = '999999999999999999'
$caught = $false
try { Assert-GatchaConfig $config } catch { $caught = $true }
if (-not $caught) { throw 'Source guild must be an allowed guild' }
Write-Host 'Gatcha management tests passed: command scopes, draw-only destinations, Discord defaults, strict option verification, configuration'
