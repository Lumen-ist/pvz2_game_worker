@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "MSG="
if not exist "%~dp0.venv\Scripts\pythonw.exe" set "MSG=还没有安装运行依赖或 .venv 不存在。请先双击“安装依赖.bat”，看到“安装完成”后再启动。请使用 64 位的 Python 3.13 或 3.12（不要用 3.14/3.15）。"
if not defined MSG (
  "%~dp0.venv\Scripts\python.exe" -c "import numpy, cv2, PIL" >nul 2>nul
  if errorlevel 1 set "MSG=.venv 中的运行依赖不完整（缺少 numpy/opencv/Pillow）。请关闭本窗口，重新双击“安装依赖.bat”并等待安装完成。"
)
if defined MSG (
  powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show($env:MSG,'花园事务台',0x30) | Out-Null"
  exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0tools\launch_console.py"
exit /b 0
