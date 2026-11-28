@echo off
setlocal
cd /d "%~dp0"

where pythonw.exe >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw.exe "%~dp0desktop.py"
  exit /b 0
)

start "" /min python.exe "%~dp0desktop.py"
exit /b 0
