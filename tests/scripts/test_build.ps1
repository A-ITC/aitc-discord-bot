#requires -Version 7.4
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$testParent = [IO.Path]::GetFullPath($PSScriptRoot)
$testRoot = Join-Path $testParent ('tmp-' + [guid]::NewGuid().ToString('N'))
$fixtureScripts = Join-Path $testRoot 'scripts'
$typeA = Join-Path $testRoot 'image/zako/typeA'
$typeB = Join-Path $testRoot 'image/zako/typeB'
$omikuji = Join-Path $testRoot 'image/omikuji'
$global:aitcBuildTestFail = $false
$global:aitcBuildTestCalls = 0
function uv {
    $global:aitcBuildTestCalls++
    $targetIndex = [Array]::IndexOf($args, '--target')
    if ($targetIndex -lt 0 -or 'aarch64-manylinux_2_34' -notin $args -or '3.13' -notin $args -or '--only-binary' -notin $args) { throw 'Build must request Linux arm64 Python 3.13 wheels' }
    if ($global:aitcBuildTestFail) { $global:LASTEXITCODE = 1; return }
    $package = $args[$targetIndex + 1]
    New-Item -ItemType Directory -Path $package -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $package 'dependency.so'), 'test fixture only')
    $global:LASTEXITCODE = 0
}
function Assert-BuildFails([string]$Message) {
    $caught = $null
    try { & (Join-Path $fixtureScripts 'build.ps1') } catch { $caught = $_ }
    if ($null -eq $caught -or $caught.ToString() -notmatch $Message) { throw "Expected build failure ($Message), got: $caught" }
}
try {
    New-Item -ItemType Directory -Path $fixtureScripts -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $root 'scripts/build.ps1') -Destination $fixtureScripts
    Copy-Item -LiteralPath (Join-Path $root 'lambda') -Destination $testRoot -Recurse
    Copy-Item -LiteralPath (Join-Path $root 'requirements.txt') -Destination $testRoot
    Assert-BuildFails 'Missing zako images'
    New-Item -ItemType Directory -Path $typeA,$typeB -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $typeA 'README.md'), 'ignored')
    New-Item -ItemType Directory -Path (Join-Path $typeA 'directory.png') | Out-Null
    Assert-BuildFails 'At least one zako typeA image'
    $png = [Convert]::FromBase64String('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII=')
    [IO.File]::WriteAllBytes((Join-Path $typeA 'one.png'), $png)
    [IO.File]::WriteAllBytes((Join-Path $typeA 'two.PNG'), $png)
    Assert-BuildFails 'Missing zako image'
    [IO.File]::WriteAllBytes((Join-Path $typeB 'thumbnail.png'), [byte[]]@())
    Assert-BuildFails 'Empty zako image'
    [IO.File]::WriteAllBytes((Join-Path $typeB 'thumbnail.png'), $png)
    [IO.File]::WriteAllBytes((Join-Path $typeB 'unused.png'), $png)
    Assert-BuildFails 'Missing omikuji image'
    New-Item -ItemType Directory -Path $omikuji -Force | Out-Null
    [IO.File]::WriteAllBytes((Join-Path $omikuji 'om0.png'), [byte[]]@())
    Assert-BuildFails 'Empty omikuji image'
    if ($global:aitcBuildTestCalls -ne 0) { throw 'Missing assets must fail before installing dependencies' }
    foreach ($index in 0..5) { [IO.File]::WriteAllBytes((Join-Path $omikuji "om$index.png"), $png) }
    [IO.File]::WriteAllBytes((Join-Path $omikuji 'unused.png'), $png)
    $artifact = & (Join-Path $fixtureScripts 'build.ps1')
    $archive = [IO.Compression.ZipFile]::OpenRead($artifact)
    try {
        $names = @($archive.Entries | ForEach-Object FullName)
        foreach ($required in 'composition.py','adapters/inbound/command_intake_handler.py','adapters/inbound/command_worker_handler.py','adapters/inbound/command_scheduler_handler.py','domain/strategies/command_dispatcher.py','dependency.so','image/zako/typeA/one.png','image/zako/typeA/two.PNG','image/zako/typeB/thumbnail.png') {
            if ($required -cnotin $names) { throw "Missing ZIP entry: $required" }
        }
        foreach ($index in 0..5) {
            $required = "image/omikuji/om$index.png"
            if ($required -cnotin $names) { throw "Missing ZIP entry: $required" }
        }
        $sourceRoot = Join-Path $root 'lambda'
        foreach ($source in (Get-ChildItem -LiteralPath $sourceRoot -File -Filter '*.py' -Recurse)) {
            $required = [IO.Path]::GetRelativePath($sourceRoot, $source.FullName).Replace('\','/')
            if ($required -notin $names) { throw "Missing project module in ZIP: $required" }
        }
        if (@($names | Where-Object { $_ -like 'image/*' }).Count -ne 9) { throw 'ZIP must include only selected zako and omikuji assets' }
        if (@($names | Where-Object { $_ -like 'discord_bot/*' -or $_ -match '(branch|leaf|group)_strategy.py$' }).Count) { throw 'ZIP includes obsolete strategy hierarchy' }
        if ('adapters/inbound/sqs/jobs.py' -in $names) { throw 'ZIP includes the obsolete SQS decoder' }
        if (@($names | Where-Object { $_ -match '\\|\.pyc$|^config/|^scripts/|^tests/' }).Count) { throw 'ZIP includes unexpected files' }
    } finally { $archive.Dispose() }
    $hash = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
    if ([IO.Path]::GetFileName($artifact) -cne "lambda-$hash.zip") { throw 'Artifact key must include its content hash' }
    $global:aitcBuildTestFail = $true
    Assert-BuildFails 'dependency installation failed'
    Write-Host 'Build tests passed: ZIP layout, zako and omikuji assets, missing/empty images, target platform, immutable key, dependency failure'
} finally {
    Remove-Variable -Name aitcBuildTestFail,aitcBuildTestCalls -Scope Global -ErrorAction SilentlyContinue
    $resolvedTestRoot = [IO.Path]::GetFullPath($testRoot)
    if ((Split-Path -Parent $resolvedTestRoot) -ne $testParent) { throw 'Unsafe build test cleanup path' }
    if (Test-Path -LiteralPath $resolvedTestRoot) { Remove-Item -LiteralPath $resolvedTestRoot -Recurse -Force }
}
