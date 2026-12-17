@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pvz2.server --port 8765
echo.
pause
