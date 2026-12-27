"""界面状态分类：把一帧画面判定成一个状态名。

状态集合：
    popup_adcard / popup_generic / login / title / home / splash / unknown

传入 ``rgb`` 时，弹窗优先由 popups.find_close_controls 的通用金色叉号检测器
判断；只传灰度图时保留旧的 popup_x 模板分支，供旧代码/离线脚本兼容。
"""

from __future__ import annotations

POPUP = ("popup_adcard", "popup_generic")

# 覆盖在主界面之上的功能面板：没有弹窗那种统一 ×，但会挡住操作。
# 新增功能面板时，务必把它的锚点模板加到这里，否则会被判成 unknown。
# 【竞技】面板也是这一类：它没有 ×，点面板外的空白处才收起；
# 而且面板很矮，底下的【签到】仍然可见，不加锚点就会被误判成 home。
PANEL_ANCHORS = ("signin_anchor", "daily_anchor", "friend_anchor", "adv_anchor", "arena_anchor")


def classify(matcher, gray, threshold: float, rgb=None, evidence: dict | None = None) -> tuple[str, float]:
    # 1) 弹窗优先：任何弹窗都会挡住后面的判定
    score = 0.0
    is_popup = False
    if rgb is not None:
        from .popups import find_close_controls

        controls = find_close_controls(rgb)
        if evidence is not None:
            evidence["controls"] = controls
        if controls:
            is_popup = True
            score = controls[0].score
    else:
        score, _ = matcher.match(gray, "popup_x")
        is_popup = score >= threshold
    if is_popup:
        s_ad, _ = matcher.match(gray, "adcard_title")
        state = "popup_adcard" if s_ad >= threshold else "popup_generic"
        return state, score

    # 2) 阻断型安全提示：必须在标题页之前识别。“绑定设备”是绿色标题条+白字，
    # 出现时后面的开始游戏按钮仍能被title模板命中，不能把它当普通标题页重复点。
    bind_score, _ = matcher.match(gray, "bind_device_title")
    if bind_score >= threshold:
        return "bind_device", bind_score

    # 3) 页面型状态。登录页可能同时有官方登录/TapTap 登录，也可能只剩其中一个。
    login_scores = []
    for tpl in ("login_btn", "login_taptap"):
        try:
            login_scores.append(matcher.match(gray, tpl)[0])
        except Exception:
            continue
    if login_scores and max(login_scores) >= threshold:
        return "login", max(login_scores)
    score, _ = matcher.match(gray, "start_btn")
    if score >= threshold:
        return "title", score

    # 4) 功能面板：必须在 home 之前判，否则小弹窗会被误认为主界面
    for anchor in PANEL_ANCHORS:
        score, _ = matcher.match(gray, anchor)
        if score >= threshold:
            return "panel", score

    score, _ = matcher.match(gray, "home_signin")
    if score >= threshold:
        return "home", score

    # 5) 全黑 = 开场动画 / 加载
    if float(gray.mean()) < 30.0:
        return "splash", 0.0
    return "unknown", 0.0
