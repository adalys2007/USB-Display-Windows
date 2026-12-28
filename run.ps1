$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Run .\install.ps1 first." }
# Help doesn't require elevation.
if ($args -contains "--help" -or $args -contains "-h") {
    & $python (Join-Path $PSScriptRoot "main.py") @args
    exit $LASTEXITCODE
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Open Windows Terminal or PowerShell as Administrator, then run .\run.ps1 again."
}
& $python (Join-Path $PSScriptRoot "main.py") @args
exit $LASTEXITCODE
