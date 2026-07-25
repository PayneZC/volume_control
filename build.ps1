# VolumeControl packaging script for PowerShell.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-BuildStep {
    param(
        [string]$Label,
        [scriptblock]$Action
    )
    Write-Host "==> $Label"
    & $Action
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed (exit code $LASTEXITCODE)."
    }
}

Write-Host "==> Checking dependencies..."
python -c "import PySide6, pycaw, comtypes, PyInstaller, yaml, certifi" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing dependencies..."
    python -m pip install -r requirements.txt pyinstaller pillow
    if ($LASTEXITCODE -ne 0) {
        throw "Dependency install failed."
    }
}

if (-not (Test-Path "app.ico")) {
    Invoke-BuildStep "Generating app.ico" { python create_icon.py }
}

Invoke-BuildStep "Ensuring mihomo.exe is bundled" { python scripts/ensure_mihomo.py }
if (-not (Test-Path "bin\mihomo.exe")) {
    throw "bin\mihomo.exe is missing. Cannot build portable package."
}
if (-not (Test-Path "bin\geodata\geoip.metadb")) {
    throw "bin\geodata\geoip.metadb is missing. Cannot build portable package."
}

Write-Host "==> Cleaning stale build artifacts..."
@(
    "dist\VolumeControl.exe",
    "dist\VolumeControl_Win64_Portable.zip",
    "dist\proxy_config.py",
    "dist\README-portable.txt",
    "dist\VolumeControl",
    "dist\VolumeControlDebug",
    "build\VolumeControl",
    "build\volume_control_debug"
) | ForEach-Object {
    if (Test-Path $_) {
        Remove-Item $_ -Recurse -Force
    }
}

Invoke-BuildStep "Building one-file exe" {
    pyinstaller --noconfirm --clean volume_control.spec
}

if (-not (Test-Path "dist\VolumeControl.exe")) {
    throw "Build failed: dist\VolumeControl.exe not found."
}

Compress-Archive -Path "dist\VolumeControl.exe" -DestinationPath "dist\VolumeControl_Win64_Portable.zip" -Force

Write-Host ""
Write-Host "Build output: dist\VolumeControl.exe" -ForegroundColor Green
Write-Host "Shareable zip: dist\VolumeControl_Win64_Portable.zip" -ForegroundColor Green
