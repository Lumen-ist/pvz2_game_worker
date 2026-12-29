param(
    [string]$Python = ""
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
Write-Host "花园事务台 · 安装依赖"

function Get-PythonInfo([string]$Exe) {
    try {
        $raw = & $Exe -c "import sys, struct; print('{}.{}|{}|{}'.format(sys.version_info[0], sys.version_info[1], struct.calcsize('P') * 8, sys.executable))" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $raw) { return $null }
        $parts = ([string](($raw | Select-Object -Last 1))).Trim().Split('|')
        if ($parts.Count -lt 3) { return $null }
        return @{ Version = $parts[0]; Bits = [int]$parts[1]; Executable = $parts[2] }
    } catch {
        return $null
    }
}

$candidates = New-Object System.Collections.Generic.List[string]
if ($Python) {
    $candidates.Add($Python)
} else {
    # 优先使用已验证的 3.13 / 3.12。系统默认 python 可能是尚无依赖轮子的新版本。
    foreach ($ver in @("3.13", "3.12")) {
        try {
            $found = & py "-$ver" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $found) {
                $candidates.Add(([string](($found | Select-Object -Last 1))).Trim())
            }
        } catch { }
    }
    foreach ($name in @("python", "python3")) {
        try {
            $found = & $name -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $found) {
                $candidates.Add(([string](($found | Select-Object -Last 1))).Trim())
            }
        } catch { }
    }
}

$selected = $null
$seen = @()
foreach ($candidate in ($candidates | Select-Object -Unique)) {
    $info = Get-PythonInfo $candidate
    if (-not $info) { continue }
    if ($seen -notcontains $info.Version) { $seen += $info.Version }
    if (@("3.12", "3.13") -contains $info.Version -and $info.Bits -eq 64) {
        $selected = $info
        break
    }
}
if (-not $selected) {
    Write-Host "需要 64 位的 Python 3.12 或 3.13（推荐 3.13）。"
    if ($seen.Count -gt 0) { Write-Host ("当前检测到的版本：" + ($seen -join "、") + "；不受支持。") }
    Write-Host "请从 https://www.python.org/downloads/windows/ 安装 Python 3.13 或 3.12（64 位），安装时勾选 Add python.exe to PATH，然后重新双击“安装依赖.bat”。"
    Write-Host "如同时装了多个版本，也可手动指定：powershell -ExecutionPolicy Bypass -File setup.ps1 -Python C:\Path\To\Python313\python.exe"
    exit 1
}
Write-Host "使用 Python $($selected.Version)（64 位）：$($selected.Executable)"

$venvDir = Join-Path $PSScriptRoot ".venv"
$existingVenvPy = Join-Path $venvDir "Scripts\python.exe"
if (Test-Path -LiteralPath $existingVenvPy) {
    $existing = Get-PythonInfo $existingVenvPy
    if (-not $existing -or $existing.Version -ne $selected.Version) {
        Write-Host "现有 .venv 损坏或 Python 版本不符，自动重建 ..."
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
}
if (-not (Test-Path -LiteralPath $existingVenvPy)) {
    Write-Host "创建独立虚拟环境 .venv ..."
    & $selected.Executable -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $existingVenvPy)) {
        Write-Host "创建 .venv 失败。请确认磁盘可写，并尝试使用官方 Python 3.13/3.12 重新运行本脚本。"
        exit 1
    }
}

$venvPy = $existingVenvPy
& $venvPy -m pip install --disable-pip-version-check --upgrade pip
if ($LASTEXITCODE -ne 0) {
    Write-Host "升级 pip 失败，请检查网络连接后重新运行“安装依赖.bat”。"
    exit 1
}
& $venvPy -m pip install --disable-pip-version-check -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    Write-Host "安装依赖失败。请检查网络连接，以及当前 Python 版本是否为受支持的 64 位 3.12/3.13。"
    exit 1
}
& $venvPy -c "import numpy, cv2, PIL"
if ($LASTEXITCODE -ne 0) {
    Write-Host "依赖已安装但导入失败，请删除 .venv 后重新运行“安装依赖.bat”。"
    exit 1
}
Write-Host ""
& $venvPy (Join-Path $PSScriptRoot "tools\doctor.py")
if ($LASTEXITCODE -ne 0) {
    Write-Host "依赖已成功安装到 .venv，但环境诊断有未通过项（通常是 MuMu/游戏配置）；处理后重新运行本脚本即可。"
    exit $LASTEXITCODE
}
Write-Host "安装完成。现在可双击“启动花园事务台.bat”。"
