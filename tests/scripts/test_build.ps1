#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$global:aitcBuildTestFail = $false
$artifact = $null
function uv {
    $targetIndex = [Array]::IndexOf($args, '--target')
    if ($targetIndex -lt 0 -or 'aarch64-manylinux_2_34' -notin $args -or '3.13' -notin $args -or '--only-binary' -notin $args) { throw 'Build must request Linux arm64 Python 3.13 wheels' }
    if ($global:aitcBuildTestFail) { $global:LASTEXITCODE = 1; return }
    $package = $args[$targetIndex + 1]
    New-Item -ItemType Directory -Path $package -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $package 'dependency.so'), 'test fixture only')
    $global:LASTEXITCODE = 0
}
try {
    $artifact = & (Join-Path $root 'scripts/build.ps1')
    $archive = [IO.Compression.ZipFile]::OpenRead($artifact)
    try {
        $names = @($archive.Entries | ForEach-Object FullName)
        foreach ($required in 'composition.py','adapters/inbound/command_intake_handler.py','adapters/inbound/command_worker_handler.py','adapters/inbound/gatcha_scheduler_handler.py','domain/strategies/command_dispatcher.py','dependency.so') {
            if ($required -notin $names) { throw "Missing ZIP entry: $required" }
        }
        $sourceRoot = Join-Path $root 'lambda'
        foreach ($source in (Get-ChildItem -LiteralPath $sourceRoot -File -Filter '*.py' -Recurse)) {
            $required = [IO.Path]::GetRelativePath($sourceRoot, $source.FullName).Replace('\','/')
            if ($required -notin $names) { throw "Missing project module in ZIP: $required" }
        }
        if (@($names | Where-Object { $_ -like 'discord_bot/*' -or $_ -match '(branch|leaf|group)_strategy.py$' }).Count) { throw 'ZIP includes obsolete strategy hierarchy' }
        if ('adapters/inbound/sqs/jobs.py' -in $names) { throw 'ZIP includes the obsolete SQS decoder' }
        if (@($names | Where-Object { $_ -match '\\|\.pyc$|^config/|^scripts/|^tests/' }).Count) { throw 'ZIP includes unexpected files' }
    } finally { $archive.Dispose() }
    $hash = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
    if ([IO.Path]::GetFileName($artifact) -cne "lambda-$hash.zip") { throw 'Artifact key must include its content hash' }
    $global:aitcBuildTestFail = $true
    $failed = $false
    try { & (Join-Path $root 'scripts/build.ps1') } catch { $failed = $true }
    if (-not $failed) { throw 'Build must stop when dependency installation fails' }
    Write-Host 'Build tests passed: ZIP layout, target platform, immutable key, dependency failure'
} finally {
    Remove-Variable -Name aitcBuildTestFail -Scope Global -ErrorAction SilentlyContinue
    if ($artifact -and (Test-Path -LiteralPath $artifact)) {
        if ((Split-Path -Parent ([IO.Path]::GetFullPath($artifact))) -ne (Join-Path $root 'dist')) { throw 'Unsafe artifact cleanup path' }
        Remove-Item -LiteralPath $artifact -Force
    }
}
