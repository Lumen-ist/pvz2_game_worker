@echo off
chcp 65001 >nul
set "PY=python"
set "PYTHONIOENCODING=utf-8"
"%PY%" "%~dp0open_pvz2.py" %*
echo.
pause
