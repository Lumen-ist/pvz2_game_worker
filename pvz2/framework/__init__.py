"""本地自动化框架：SQLite 状态、串行任务队列、功能注册表、HTTP API。"""

from .registry import FeatureRegistry, FeatureSpec, ActionSpec
from .store import Store

__all__ = ["FeatureRegistry", "FeatureSpec", "ActionSpec", "Store"]
