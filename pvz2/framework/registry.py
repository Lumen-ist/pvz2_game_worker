"""功能注册表。

新增功能（签到、点赞、商店提醒……）只需：
1. 定义 FeatureSpec；
2. 在 Registry.register 里为声明过的 action 绑定 handler(task, runtime)；
3. 在 pvz2/app.py 创建服务时注册一次。

前端只读 /api/overview 的 features，不需要为每个功能改接口或页面路由。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable


@dataclass(frozen=True)
class ActionSpec:
    id: str
    label: str
    description: str = ""
    needs_device: bool = True


@dataclass(frozen=True)
class FeatureSpec:
    id: str
    name: str
    tagline: str
    description: str
    status: str = "planned"       # ready / beta / planned
    icon: str = "puzzle"
    accent: str = "#f5b942"
    order: int = 100
    actions: tuple[ActionSpec, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        data = asdict(self)
        data["actions"] = [asdict(a) for a in self.actions]
        return data


class FeatureRegistry:
    def __init__(self):
        self._specs: dict[str, FeatureSpec] = {}
        self._handlers: dict[tuple[str, str], Callable] = {}

    def register(self, spec: FeatureSpec, handlers: dict[str, Callable] | None = None):
        if spec.id in self._specs:
            raise ValueError(f"功能重复注册: {spec.id}")
        declared = {a.id for a in spec.actions}
        for action in (handlers or {}):
            if action not in declared:
                raise ValueError(f"{spec.id} 的动作 {action} 未在 FeatureSpec.actions 声明")
        self._specs[spec.id] = spec
        for action, fn in (handlers or {}).items():
            self._handlers[(spec.id, action)] = fn
        return spec

    def specs(self) -> list[FeatureSpec]:
        return sorted(self._specs.values(), key=lambda s: (s.order, s.name))

    def get(self, feature_id: str) -> FeatureSpec | None:
        return self._specs.get(feature_id)

    def handler(self, feature_id: str, action: str):
        return self._handlers.get((feature_id, action))
