@echo off
setlocal
REM VolumeControl build script (CMD) - outputs single exe only
cd /d "%~dp0"

echo ==^> Checking dependencies...
python -c "import PySide6, pycaw, comtypes, PyInstaller, yaml, certifi" >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies...
    pip install -r requirements.txt pyinstaller pillow
    if errorlevel 1 (
        echo Dependency install failed.
        exit /b 1
    )
)

if not exist "app.ico" (
    echo ==^> Generating app.ico...
    python create_icon.py
    if errorlevel 1 (
        echo Icon generation failed.
        exit /b 1
    )
)

echo ==^> Ensuring mihomo.exe is bundled...
python scripts\ensure_mihomo.py
if errorlevel 1 (
    echo mihomo.exe prepare failed.
    exit /b 1
)
if not exist "bin\mihomo.exe" (
    echo bin\mihomo.exe is missing.
    exit /b 1
)
if not exist "bin\geodata\geoip.metadb" (
    echo bin\geodata\geoip.metadb is missing.
    exit /b 1
)

echo ==^> Cleaning stale build artifacts...
if exist "dist\VolumeControl.exe" del /f /q "dist\VolumeControl.exe"
if exist "dist\VolumeControl_Win64_Portable.zip" del /f /q "dist\VolumeControl_Win64_Portable.zip"
if exist "dist\proxy_config.py" del /f /q "dist\proxy_config.py"
if exist "dist\README-portable.txt" del /f /q "dist\README-portable.txt"
if exist "dist\VolumeControl" rmdir /s /q "dist\VolumeControl"
if exist "dist\VolumeControlDebug" rmdir /s /q "dist\VolumeControlDebug"
if exist "build\VolumeControl" rmdir /s /q "build\VolumeControl"
if exist "build\volume_control_debug" rmdir /s /q "build\volume_control_debug"

echo ==^> Building one-file exe...
pyinstaller --noconfirm --clean volume_control.spec
if errorlevel 1 (
    echo Build failed.
    exit /b 1
)

if not exist "dist\VolumeControl.exe" (
    echo Build failed: dist\VolumeControl.exe not found.
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path 'dist\VolumeControl.exe' -DestinationPath 'dist\VolumeControl_Win64_Portable.zip' -Force"
if errorlevel 1 (
    echo Zip creation failed.
    exit /b 1
)

echo.
echo Build output: dist\VolumeControl.exe
echo Shareable zip: dist\VolumeControl_Win64_Portable.zip
endlocal
