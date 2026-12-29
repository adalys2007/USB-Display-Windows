# Build a native Windows 11 x64 GUI EXE using the existing working environment.
[CmdletBinding()]
param([string]$AdbPath = "", [switch]$NoSelfTest)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not [Environment]::Is64BitOperatingSystem -or [int](Get-CimInstance Win32_OperatingSystem).BuildNumber -lt 22000) {
    throw "Windows 11 x64 is required."
}
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { throw "Run install.ps1 first." }
function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed ($LASTEXITCODE)." }
}
Invoke-Checked $python @("-c","import sys,struct; assert sys.version_info >= (3,11) and struct.calcsize('P')==8; import tkinter,av,numpy,win32api")
Write-Host "Installing the Windows packaging tool..."
Invoke-Checked $python @("-m","pip","install","-r","requirements-build.txt")
Write-Host "Running project tests..."
Invoke-Checked $python @("-m","unittest","discover","-s","tests","-p","test_*.py","-q")
# Never erase an existing working release before the new build passes.
$stamp = (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + ([guid]::NewGuid().ToString("N").Substring(0,6))
$stage = Join-Path $PSScriptRoot ("build\desktop-" + $stamp)
$stageDist = Join-Path $stage "dist"
$work = Join-Path $stage "work"
Write-Host "Compiling USB-Display.exe (this can take several minutes)..."
Invoke-Checked $python @("-m","PyInstaller","--noconfirm","--clean","--workpath",$work,"--distpath",$stageDist,"USB-Display.spec")
$release = Join-Path $stageDist "USB-Display"
$exe = Join-Path $release "USB-Display.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "The executable was not produced." }

# Bundle the user's existing official Android Platform Tools. Do not grab
# arbitrary files from PATH; only include the required ADB files and notices.
if (-not $AdbPath) {
    $localAdb = Join-Path $PSScriptRoot "tools\platform-tools\adb.exe"
    if (Test-Path -LiteralPath $localAdb) { $AdbPath = $localAdb }
    else {
        $command = Get-Command adb.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command) { $AdbPath = $command.Source }
    }
}
if (-not $AdbPath -or -not (Test-Path -LiteralPath $AdbPath -PathType Leaf)) {
    throw "ADB not found. Run install.ps1 or use -AdbPath 'C:\path\adb.exe'."
}
$adbSource = Split-Path -Parent (Resolve-Path -LiteralPath $AdbPath).Path
$targetTools = Join-Path $release "tools\platform-tools"
New-Item -ItemType Directory -Path $targetTools -Force | Out-Null
Copy-Item -LiteralPath $AdbPath -Destination (Join-Path $targetTools "adb.exe")
foreach ($file in @("AdbWinApi.dll","AdbWinUsbApi.dll","libusb-1.0.dll","NOTICE.txt","source.properties")) {
    $source = Join-Path $adbSource $file
    if (Test-Path -LiteralPath $source -PathType Leaf) { Copy-Item -LiteralPath $source -Destination $targetTools }
}
foreach ($file in @("README.md","TESTING.md","LICENSE","DESKTOP.md","SECURITY.md","INTERNET.md")) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $release
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "drivers") -Destination $release -Recurse
# Verify the real bundled Python/Tk, WGC extension, FFmpeg and ADB imports.
# This diagnostic is read-only: it does not enable the virtual monitor.
if (-not $NoSelfTest) {
    Write-Host "Checking the frozen app (administrator confirmation may appear)..."
    $process = Start-Process -FilePath $exe -ArgumentList "--self-test" -WorkingDirectory $release -Wait -PassThru
    $report = Join-Path $release "self-test.json"
    if (Test-Path -LiteralPath $report) { Get-Content -LiteralPath $report }
    if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $report) -or -not ((Get-Content -LiteralPath $report -Raw | ConvertFrom-Json).ok)) {
        throw "Frozen self-test failed. See $report and PyInstaller warnings in $work\. The previous release was preserved."
    }
}
$dist = Join-Path $PSScriptRoot "dist"
New-Item -ItemType Directory -Path $dist -Force | Out-Null
$final = Join-Path $dist "USB-Display"
if (Test-Path -LiteralPath $final) {
    $previous = Join-Path $dist ("USB-Display-previous-" + $stamp)
    Move-Item -LiteralPath $final -Destination $previous
    Write-Host "Previous release saved in $previous"
}
Move-Item -LiteralPath $release -Destination $final
$installedExe = Join-Path $final "USB-Display.exe"
Write-Host ""
Write-Host "Build complete: $installedExe" -ForegroundColor Green
Write-Host "Keep the entire USB-Display directory, including _internal and tools."
Write-Host "Double-click USB-Display.exe to start. Driver installation stays separate."
