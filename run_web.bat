@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" -m pvz2.server --port 8765
) else (
  python -m pvz2.server --port 8765
)
echo.
pause
