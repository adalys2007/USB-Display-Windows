# Launch the native source GUI using the already-installed Python environment.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$pythonw = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path -LiteralPath $pythonw)) { throw "Run install.ps1 first." }
$script = '"' + (Join-Path $PSScriptRoot "desktop.py") + '"'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process -FilePath $pythonw -ArgumentList $script -WorkingDirectory $PSScriptRoot
} else {
    Start-Process -FilePath $pythonw -ArgumentList $script -WorkingDirectory $PSScriptRoot -Verb RunAs
}
