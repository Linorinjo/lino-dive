@echo off
chcp 65001 >nul
title Lino Dive Setup
cd /d "%~dp0"

rem Started from inside the ZIP without extracting it first?
if not exist "%~dp0installer.py" goto nichtentpackt
if not exist "%~dp0setup.ps1" goto nichtentpackt

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
if errorlevel 1 (
  pause
  exit /b 1
)
timeout /t 4 >nul
exit /b 0

:nichtentpackt
echo.
echo   Please extract the ZIP file first:
echo   right-click "Lino Dive.zip"  -^>  "Extract All..."  -^>  "Extract".
echo   Then open the extracted folder and run "Install Lino Dive.bat" again.
echo.
echo   Bitte zuerst die ZIP-Datei entpacken:
echo   Rechtsklick auf "Lino Dive.zip"  -^>  "Alle extrahieren..."  -^>  "Extrahieren".
echo   Dann im entpackten Ordner "Install Lino Dive.bat" nochmal starten.
echo.
pause
exit /b 1
