"""旧 CLI 植物探险入口（已退役）。

旧实现依赖人工口述名录和一个可能过期的白名单，无法展示每个世界的全部植物，
也没有用户选择、持久化状态与逐动作复核。现在唯一实现位于：
    pvz2/adventure/   （视觉解析、导航、执行器、扫描）
    pvz2/framework/   （SQLite、任务队列、功能注册）
    web/              （本地控制台）

保留这个名字只为了让 `main.py --list` 给出明确迁移提示；这里不执行任何点击。
"""

from __future__ import annotations

from ..module import Module, register


@register
class Adventure(Module):
    name = "adventure"
    title = "植物探险（请改用本地网页控制台）"
    requires_home = True

    def run(self) -> bool:
        self.ctx.log(
            "植物探险已迁移到新控制台，旧 CLI 不再执行。"
            "请运行 run_web.bat（或 python -m pvz2.server），打开 http://127.0.0.1:8765/ 。"
        )
        return False
