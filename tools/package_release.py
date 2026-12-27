"""从已提交的 Git 树生成发布包与 SHA-256 清单。

产物：
- source.zip：git archive 的完整源码/测试/文档归档；
- runtime.zip：普通用户安装所需的最小运行包（源码、模板、web、安装/诊断工具）。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pvz2.version import __version__

RUNTIME_PREFIXES = ("pvz2/", "web/", "assets/")
RUNTIME_FILES = {
    "README.md", "LICENSE", "NOTICE.md", "CHANGELOG.md", "requirements.txt", "config.json",
    "run.bat", "run_web.bat", "启动花园事务台.bat", "安装依赖.bat", "setup.ps1",
    "main.py", "open_pvz2.py", "tools/doctor.py", "tools/launch_console.py", "tools/clean_logs.py",
    "data/adventure_catalog.json",
    "docs/发行与兼容性_v3.1.0.md", "docs/花园事务台v3界面改版_20261227.md",
    ".github/workflows/tests.yml",
}


def _runtime_selected(name: str) -> bool:
    if name in RUNTIME_FILES or name.startswith(RUNTIME_PREFIXES):
        return True
    return name.startswith("docs/images/") and Path(name).name.startswith("web_v3_")


def _build_runtime(target: Path, prefix: str) -> None:
    names = subprocess.check_output(["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"], cwd=str(ROOT))
    selected = [n.decode("utf-8") for n in names.split(b"\0") if n and _runtime_selected(n.decode("utf-8"))]
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in selected:
            z.writestr(prefix + name, subprocess.check_output(["git", "show", f"HEAD:{name}"], cwd=str(ROOT)))
    print(f"runtime_files={len(selected)}")


def main() -> int:
    out_dir = ROOT / "dist"
    out_dir.mkdir(exist_ok=True)
    name = f"pvz2_game_worker-v{__version__}-source.zip"
    target = out_dir / name
    prefix = f"pvz2_game_worker-v{__version__}/"
    subprocess.run(
        ["git", "archive", "--format=zip", f"--prefix={prefix}", "-o", str(target), "HEAD"],
        cwd=str(ROOT), check=True,
    )
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    runtime_name = f"pvz2_game_worker-v{__version__}-runtime.zip"
    runtime_target = out_dir / runtime_name
    _build_runtime(runtime_target, prefix)
    runtime_digest = hashlib.sha256(runtime_target.read_bytes()).hexdigest()
    sums = out_dir / "SHA256SUMS.txt"
    sums.write_text(f"{digest}  {name}\n{runtime_digest}  {runtime_name}\n", encoding="utf-8")
    print(json.dumps({
        "source": {"file": str(target), "sha256": digest, "size": target.stat().st_size},
        "runtime": {"file": str(runtime_target), "sha256": runtime_digest, "size": runtime_target.stat().st_size},
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
