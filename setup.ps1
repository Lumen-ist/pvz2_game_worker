param(
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
Write-Host "花园事务台 · 安装依赖"
try {
    $version = & $Python -c "import sys; print(sys.version_info[0], sys.version_info[1])"
} catch {
    Write-Host "未找到 Python。请先安装 Python 3.12 或 3.13（64 位），安装时勾选 Add python.exe to PATH。"
    exit 1
}
$parts = ($version -join ' ').Trim().Split(' ')
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 12)) {
    Write-Host "需要 Python 3.12 或更高版本，当前：$version"
    exit 1
}
if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    Write-Host "创建独立虚拟环境 .venv ..."
    & $Python -m venv .venv
}
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $venvPy -m pip install --disable-pip-version-check --upgrade pip
& $venvPy -m pip install --disable-pip-version-check -r requirements.txt
Write-Host ""
& $venvPy (Join-Path $PSScriptRoot "tools\doctor.py")
if ($LASTEXITCODE -ne 0) {
    Write-Host "依赖已安装，但环境诊断有未通过项；处理后重新运行本脚本即可。"
    exit $LASTEXITCODE
}
Write-Host "安装完成。现在可双击“启动花园事务台.bat”。"
