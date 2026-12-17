"""兼容入口：等价于 `python main.py open_game`。

保留这个文件是为了 run.bat 不用改。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
