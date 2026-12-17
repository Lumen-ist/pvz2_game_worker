"""模块基类与注册表。

新增功能 = 在 pvz2/modules/ 下新建一个文件，用 @register 装饰类，
然后在 pvz2/modules/__init__.py 里 import 一下。主流程不用改。
"""

from __future__ import annotations

# 执行顺序（也是 --all 的顺序）
PRIORITY = ["open_game", "signin", "friend_like", "courtyard"]

REGISTRY: dict[str, type] = {}


class Module:
    name = ""
    title = ""
    requires_home = True   # 执行前是否要求已处于主界面

    def __init__(self, ctx):
        self.ctx = ctx

    def run(self):
        raise NotImplementedError

    def verify(self) -> bool | None:
        """幂等判断：True=今天已完成可跳过，None=无法预判。"""
        return None


def register(cls):
    REGISTRY[cls.name] = cls
    return cls
