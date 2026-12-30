$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
& .\.venv\Scripts\python.exe scripts/run.py
exit $LASTEXITCODE
