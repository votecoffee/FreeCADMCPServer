@echo off
setlocal
cd /d "%~dp0"
for /f %%i in ('powershell.exe -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss"') do set "CAPTURE_RUN=%%i"
py -3.13 -c "import PIL" >nul 2>&1
if errorlevel 1 (
  echo This demo recorder needs Pillow: py -3.13 -m pip install Pillow
  pause
  exit /b 1
)
py -3.13 scripts\capture_readme_demo.py --capture --output ".local\media-capture\%CAPTURE_RUN%"
if errorlevel 1 (
  echo Capture failed. The output folder retains the native error log.
) else (
  echo Capture saved in .local\media-capture\%CAPTURE_RUN%
)
pause
