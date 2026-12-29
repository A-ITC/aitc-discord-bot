#requires -Version 7.4
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $projectRoot
try {
    & uv run --no-project --python 3.13 --with-requirements requirements-dev.txt ruff check .
    if ($LASTEXITCODE -ne 0) { throw 'Ruff lint failed' }
    & uv run --no-project --python 3.13 --with-requirements requirements-dev.txt ruff format --check .
    if ($LASTEXITCODE -ne 0) { throw 'Ruff format check failed' }
    & uv run --no-project --python 3.13 --with-requirements requirements-dev.txt python -m unittest discover -s tests -t . -v
    if ($LASTEXITCODE -ne 0) { throw 'Python tests failed' }
    & uv run --no-project --python 3.13 --with-requirements requirements-dev.txt cfn-lint template.yaml stateful.template.yaml
    if ($LASTEXITCODE -ne 0) { throw 'CloudFormation lint failed' }
    $scriptTests = Get-ChildItem -LiteralPath (Join-Path $projectRoot 'tests/scripts') -Filter 'test_*.ps1' -File | Sort-Object Name
    foreach ($test in $scriptTests) {
        & $test.FullName
    }
} finally { Pop-Location }
