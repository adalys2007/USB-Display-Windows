# Requires Windows 11 x64; driver installation is separate and explicit.
[CmdletBinding()]
param([string]$Python = "py", [switch]$SkipAdbDownload)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$build = [int](Get-CimInstance Win32_OperatingSystem).BuildNumber
if (-not [Environment]::Is64BitOperatingSystem -or $build -lt 22000) {
    throw "Windows 11 x64 required."
}
function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed ($LASTEXITCODE)." }
}
$pythonArgs = @()
if ($Python -eq "py") { $pythonArgs = @("-3") }
Invoke-Checked $Python ($pythonArgs + @("-c", "import sys,struct; assert sys.version_info >= (3,11) and struct.calcsize('P') == 8, 'Python 3.11+ x64 required'"))
Invoke-Checked $Python ($pythonArgs + @("-m", "venv", ".venv"))
$venv = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
Invoke-Checked $venv @("-m","pip","install","--upgrade","pip")
Invoke-Checked $venv @("-m","pip","install","--upgrade","--only-binary=:all:","-r","requirements.txt")
if (-not $SkipAdbDownload -and -not (Get-Command adb.exe -ErrorAction SilentlyContinue) -and
    -not (Test-Path "tools\platform-tools\adb.exe")) {
    $zip = Join-Path ([IO.Path]::GetTempPath()) ("usb-display-adb-" + [guid]::NewGuid() + ".zip")
    try {
        Write-Host "Downloading official Google Android Platform Tools (HTTPS)..."
        Invoke-WebRequest -UseBasicParsing -Uri "https://dl.google.com/android/repository/platform-tools-latest-windows.zip" -OutFile $zip
        New-Item -ItemType Directory -Path "tools" -Force | Out-Null
        Expand-Archive -LiteralPath $zip -DestinationPath "tools" -Force
        Invoke-Checked (Join-Path $PSScriptRoot "tools\platform-tools\adb.exe") @("version")
    } finally {
        Remove-Item -LiteralPath $zip -ErrorAction SilentlyContinue
    }
}
Invoke-Checked $venv @("-m","unittest","discover","-s","tests","-v")
Write-Host ""
Write-Host "Python and ADB setup complete. Install the signed MttVDD driver as documented in drivers\README.md."
Write-Host "Then run .\run.ps1 from an administrator PowerShell."
