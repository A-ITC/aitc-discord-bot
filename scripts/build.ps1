#requires -Version 7.4
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$zakoSource = Join-Path $projectRoot 'image/zako'
$typeADirectory = Join-Path $zakoSource 'typeA'
$thumbnail = Join-Path $zakoSource 'typeB/thumbnail.png'
$imageExtensions = @('.png','.jpg','.jpeg','.gif','.webp')
if (-not (Test-Path -LiteralPath $typeADirectory -PathType Container)) { throw 'Missing zako images: image/zako/typeA' }
$typeAImages = @(Get-ChildItem -LiteralPath $typeADirectory -File | Where-Object { $_.Extension.ToLowerInvariant() -in $imageExtensions })
if (-not $typeAImages.Count) { throw 'At least one zako typeA image is required (PNG/JPEG/GIF/WebP)' }
if (-not (Test-Path -LiteralPath $thumbnail -PathType Leaf)) { throw 'Missing zako image: image/zako/typeB/thumbnail.png' }
foreach ($image in @($typeAImages) + @(Get-Item -LiteralPath $thumbnail)) {
    if ($image.Length -eq 0) { throw "Empty zako image: $($image.Name)" }
}
$omikujiImages = @(foreach ($index in 0..5) {
    $relativeImage = "image/omikuji/om$index.png"
    $sourceImage = Join-Path $projectRoot $relativeImage
    if (-not (Test-Path -LiteralPath $sourceImage -PathType Leaf)) { throw "Missing omikuji image: $relativeImage" }
    $image = Get-Item -LiteralPath $sourceImage
    if ($image.Length -eq 0) { throw "Empty omikuji image: $relativeImage" }
    $image
})
$dist = Join-Path $projectRoot 'dist'
New-Item -ItemType Directory -Path $dist -Force | Out-Null
$dist = (Resolve-Path -LiteralPath $dist).ProviderPath
$buildRoot = Join-Path $dist ('build-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $buildRoot | Out-Null
$buildRoot = (Resolve-Path -LiteralPath $buildRoot).ProviderPath
if ((Split-Path -Parent $buildRoot) -ne $dist) { throw 'Build directory must be directly inside dist' }
try {
    $package = Join-Path $buildRoot 'package'
    & uv pip install --only-binary ':all:' --python-version 3.13 --python-platform aarch64-manylinux_2_34 --target $package --requirement (Join-Path $projectRoot 'requirements.txt') | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Linux arm64 dependency installation failed' }
    Copy-Item -LiteralPath (Join-Path $projectRoot 'lambda/composition.py') -Destination $package
    foreach ($module in 'adapters','application','domain','ports') {
        Copy-Item -LiteralPath (Join-Path $projectRoot "lambda/$module") -Destination $package -Recurse
    }
    $typeATarget = Join-Path $package 'image/zako/typeA'
    $typeBTarget = Join-Path $package 'image/zako/typeB'
    $omikujiTarget = Join-Path $package 'image/omikuji'
    New-Item -ItemType Directory -Path $typeATarget,$typeBTarget,$omikujiTarget -Force | Out-Null
    foreach ($image in $typeAImages) { Copy-Item -LiteralPath $image.FullName -Destination $typeATarget }
    Copy-Item -LiteralPath $thumbnail -Destination (Join-Path $typeBTarget 'thumbnail.png')
    foreach ($image in $omikujiImages) { Copy-Item -LiteralPath $image.FullName -Destination $omikujiTarget }
    $zipPath = Join-Path $buildRoot 'lambda.zip'
    $archive = [IO.Compression.ZipFile]::Open($zipPath, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in (Get-ChildItem -LiteralPath $package -File -Recurse | Sort-Object FullName)) {
            if ($file.Extension -eq '.pyc' -or $file.FullName -match '[\\/]__pycache__[\\/]') { continue }
            $relative = [IO.Path]::GetRelativePath($package, $file.FullName).Replace('\','/')
            $entry = $archive.CreateEntry($relative, [IO.Compression.CompressionLevel]::Optimal)
            $entry.LastWriteTime = [DateTimeOffset]::new(2000,1,1,0,0,0,[TimeSpan]::Zero)
            $entry.ExternalAttributes = 33188 -shl 16 # regular file, POSIX 0644
            $inputStream = $file.OpenRead()
            $outputStream = $entry.Open()
            try { $inputStream.CopyTo($outputStream) }
            finally { $outputStream.Dispose(); $inputStream.Dispose() }
        }
    } finally { $archive.Dispose() }
    $hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $artifact = Join-Path $dist "lambda-$hash.zip"
    if (-not (Test-Path -LiteralPath $artifact)) { [IO.File]::Move($zipPath, $artifact) }
    Write-Output $artifact
} finally {
    if ((Split-Path -Parent $buildRoot) -ne $dist) { throw 'Unsafe cleanup path' }
    Remove-Item -LiteralPath $buildRoot -Recurse -Force
}
