$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
python scripts/setup.py @args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
