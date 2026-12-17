@echo off
chcp 65001 >nul
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0tools\launch_console.py"
) else (
  start "" /min python "%~dp0tools\launch_console.py"
)
exit /b 0
