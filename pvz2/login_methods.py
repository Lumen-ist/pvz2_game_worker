"""游戏登录方式注册表与选择接口。

这里只描述「进入游戏登录页后点哪个按钮」，不负责页面识别，也不保存账号凭据。
新增一种单按钮登录方式时：

1. 从真实登录画面裁剪按钮模板放到 ``assets/templates/``；
2. 在 ``config.json`` 的 ``templates`` 登记文件与 ROI、在 ``coords`` 登记中心点；
3. 在 ``LOGIN_METHODS`` 追加一个 :class:`LoginMethod`；
4. 补离线分支测试和实机验收。未配置坐标/模板的方式会标记为不可用，
   前端不能选择，``OpenGame`` 也不会盲点它。

以后若要接入需要多步交互的方式（扫码、短信、授权页等），应另写处理器并在这里
扩展 ``kind``；不要在未看清页面时硬编码坐标。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

OFFICIAL_PACKAGE = "com.popcap.pvz2cthdbk"
YYB_PACKAGE = "com.tencent.tmgp.pvz2hdtxyyb"
GAME_ACTIVITY = "com.talkweb.twOfflineSdk.activity.PermisionActivity"

DEFAULT_LOGIN_MODE = "wechat"

STATUS_VERIFIED = "verified"
STATUS_UNVERIFIED = "unverified"


@dataclass(frozen=True)
class LoginMethod:
    """一种登录方式：登录页上的按钮模板 + 点击坐标。"""

    id: str
    label: str
    coord_key: str
    template_key: str
    status: str = STATUS_UNVERIFIED
    note: str = ""
    package: str = ""
    activity: str = ""

    @property
    def verified(self) -> bool:
        return self.status == STATUS_VERIFIED


LOGIN_METHODS: tuple[LoginMethod, ...] = (
    LoginMethod(
        id="wechat",
        label="微信登录",
        coord_key="login_wechat",
        template_key="login_wechat",
        status=STATUS_VERIFIED,
        note="应用宝渠道：实机验证微信登录→开始游戏进入游戏；同设备切换账号的存档不符提示会自动确认并继续。",
        package=YYB_PACKAGE,
        activity=GAME_ACTIVITY,
    ),
    LoginMethod(
        id="qq",
        label="QQ 登录",
        coord_key="login_qq",
        template_key="login_qq",
        status=STATUS_VERIFIED,
        note="应用宝渠道：需要账号主用手机QQ扫码授权，程序只等待并提醒、不盲点二维码；同设备切换账号的存档不符提示会自动确认并继续。",
        package=YYB_PACKAGE,
        activity=GAME_ACTIVITY,
    ),
    LoginMethod(
        id="official",
        label="官方登录",
        coord_key="login_official",
        template_key="login_btn",
        status=STATUS_VERIFIED,
        note="官方渠道 com.popcap.pvz2cthdbk：实机验证官方登录→开始游戏→稳定主界面。",
        package=OFFICIAL_PACKAGE,
        activity=GAME_ACTIVITY,
    ),
    LoginMethod(
        id="taptap",
        label="TapTap 登录",
        coord_key="login_taptap",
        template_key="login_taptap",
        status=STATUS_UNVERIFIED,
        note="官方渠道的 TapTap 入口，已接入按钮识别；未完成首次授权、实名认证等后续流程的真机验证。",
        package=OFFICIAL_PACKAGE,
        activity=GAME_ACTIVITY,
    ),
)

_BY_ID = {method.id: method for method in LOGIN_METHODS}


class LoginMethodError(ValueError):
    """登录方式不存在、配置不完整或当前不可选。"""


def normalize_login_mode(value: Any) -> str:
    """把空值归一到默认方式；非字符串或空字符串以外都按 id 规范化。"""
    if value is None:
        return DEFAULT_LOGIN_MODE
    if not isinstance(value, str):
        raise LoginMethodError("login_mode 必须是字符串")
    mode = value.strip().lower()
    return mode or DEFAULT_LOGIN_MODE


def get_login_method(mode: Any) -> LoginMethod:
    normalized = normalize_login_mode(mode)
    method = _BY_ID.get(normalized)
    if method is None:
        available = "、".join(f"{m.id}（{m.label}）" for m in LOGIN_METHODS)
        raise LoginMethodError(f"不支持的登录方式：{mode!r}。可用：{available}")
    return method


def resolve_login_mode(cfg: dict, requested: Any = None) -> LoginMethod:
    """返回本次应使用的登录方式定义，不检查配置资源是否齐全。"""
    if requested is not None and requested != "":
        return get_login_method(requested)
    return get_login_method((cfg.get("game") or {}).get("login_mode", DEFAULT_LOGIN_MODE))


def activate_login_method_config(cfg: dict, method: Any) -> LoginMethod:
    """把本次登录方式及对应的渠道包名写进运行期配置（不落盘）。"""
    resolved = get_login_method(method) if isinstance(method, str) else method
    game = cfg.setdefault("game", {})
    game["login_mode"] = resolved.id
    if resolved.package:
        game["package"] = resolved.package
    if resolved.activity:
        game["activity"] = resolved.activity
    return resolved


def _valid_point(value: Any) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in value)
    )


def _valid_template(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("file"), str) and bool(value["file"].strip())


def missing_login_resources(cfg: dict, method: LoginMethod) -> list[str]:
    """列出该方式缺少的配置；空列表表示坐标和模板都已登记。"""
    reasons: list[str] = []
    coords = cfg.get("coords") or {}
    templates = cfg.get("templates") or {}
    if not _valid_point(coords.get(method.coord_key)):
        reasons.append(f"缺少 coords.{method.coord_key}（需要 [x, y] 点击坐标）")
    if not _valid_template(templates.get(method.template_key)):
        reasons.append(f"缺少 templates.{method.template_key}（需要按钮模板）")
    return reasons


def require_login_method(cfg: dict, mode: Any = None) -> LoginMethod:
    """解析并确认该方式在当前配置中真正可用；不可用时抛 LoginMethodError。"""
    method = resolve_login_mode(cfg, mode)
    reasons = missing_login_resources(cfg, method)
    if reasons:
        detail = "；".join(reasons)
        raise LoginMethodError(f"登录方式【{method.label}】当前不可用：{detail}")
    return method


def describe_login_methods(cfg: dict, selected: Any = None) -> dict:
    """给 API / 前端 / 诊断共用的只读描述。"""
    methods = []
    for method in LOGIN_METHODS:
        reasons = missing_login_resources(cfg, method)
        methods.append({
            "id": method.id,
            "label": method.label,
            "package": method.package,
            "status": method.status,
            "verified": method.verified,
            "available": not reasons,
            "unavailable_reason": "；".join(reasons) or None,
            "recommended": method.id == DEFAULT_LOGIN_MODE,
            "note": method.note,
        })
    error = None
    chosen = None
    try:
        chosen = resolve_login_mode(cfg, selected).id
        reasons = missing_login_resources(cfg, get_login_method(chosen))
        if reasons:
            error = f"登录方式【{get_login_method(chosen).label}】当前不可用：" + "；".join(reasons)
    except LoginMethodError as exc:
        error = str(exc)
    return {
        "login_mode": chosen,
        "default_login_mode": DEFAULT_LOGIN_MODE,
        "methods": methods,
        "error": error,
    }
