"""主入口：按模块跑。

    python main.py                 # 只打开游戏
    python main.py signin          # 打开游戏 -> 签到
    python main.py signin adventure
    python main.py --all           # 按优先级跑全部已注册模块
    python main.py --dry-run       # 只看不动：单帧诊断
    python main.py --list          # 列出可用模块
    python main.py --login-mode official   # 显式指定本次登录方式（默认读 config.json）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from pvz2.adb import AdbError                      # noqa: E402
from pvz2.context import Context                   # noqa: E402
from pvz2.diagnostics import diagnose              # noqa: E402
from pvz2.errors import StepError                  # noqa: E402
from pvz2.login_methods import LOGIN_METHODS, activate_login_method_config  # noqa: E402
from pvz2.module import PRIORITY, REGISTRY         # noqa: E402
from pvz2.states import classify                   # noqa: E402
import pvz2.modules                                # noqa: F401,E402  触发注册


def load_config() -> dict:
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
        return json.load(f)


def resolve_order(requested: list[str]) -> list[str]:
    if not requested:
        return ["open_game"]
    if requested == ["all"]:
        order = [n for n in PRIORITY if n in REGISTRY]
        order += [n for n in REGISTRY if n not in PRIORITY]
        return order
    unknown = [n for n in requested if n not in REGISTRY]
    if unknown:
        raise SystemExit(f"未知模块: {', '.join(unknown)}；可用: {', '.join(REGISTRY)}")
    return requested


def ensure_home(ctx) -> bool:
    gray = ctx.frame(force=True)
    state, _ = classify(ctx.matcher, gray, ctx.threshold, rgb=ctx.rgb())
    if state == "home":
        return True
    if state == "panel":
        # 功能面板挡着：先退回主界面，再继续
        if ctx.go_home(tries=3):
            return True
        gray = ctx.frame(force=True)
        state, _ = classify(ctx.matcher, gray, ctx.threshold, rgb=ctx.rgb())
        if state == "home":
            return True
    ctx.log(f"当前不在主界面（{state}），先执行 open_game")
    return REGISTRY["open_game"](ctx).run()


def main() -> int:
    parser = argparse.ArgumentParser(description="植物大战僵尸2 自动化助手")
    parser.add_argument("modules", nargs="*", help="要执行的模块，留空=open_game")
    parser.add_argument("--all", action="store_true", help="按优先级执行全部模块")
    parser.add_argument("--dry-run", action="store_true", help="只看不动：单帧诊断")
    parser.add_argument("--list", action="store_true", help="列出模块")
    parser.add_argument("--login-mode", choices=[m.id for m in LOGIN_METHODS], default=None,
                        help="本次登录页点击的登录方式；省略时按 config.json 的 game.login_mode")
    args = parser.parse_args()

    if args.list:
        for name in resolve_order(["all"]):
            cls = REGISTRY[name]
            print(f"{name:<14}{cls.title}")
        return 0

    order = resolve_order(["all"] if args.all else args.modules)
    cfg = load_config()
    if args.login_mode:
        activate_login_method_config(cfg, args.login_mode)
    ctx = Context(cfg, log=print, dry_run=args.dry_run)
    t0 = time.monotonic()

    try:
        if args.dry_run:
            ctx.ensure_device()
            diagnose(ctx)
            print(f"\n耗时 {time.monotonic() - t0:.1f}s（dry-run，未执行任何点击）")
            return 0

        ctx.ensure_device()
        for name in order:
            mod = REGISTRY[name](ctx)
            print(f"\n=== [{name}] {mod.title} ===")
            if mod.requires_home and not ensure_home(ctx):
                print(f"❌ {name}: 无法回到主界面，跳过")
                continue
            ok = mod.run()
            print(f"--- [{name}] {'完成' if ok else '未完成'}")
            if name != "open_game" and not ctx.go_home():
                print(f"⚠ [{name}] 结束后未能回到主界面")

        print(
            f"\n✅ 全部完成，耗时 {time.monotonic() - t0:.1f}s；"
            f"点击 {ctx.clicks} 次，拦截 {len(ctx.refusals)} 次"
        )
        if ctx.refusals:
            print("   被拦截的目标：" + ", ".join(sorted(set(ctx.refusals))))
        return 0

    except (StepError, AdbError) as exc:
        print(f"\n❌ 失败：{exc}")
        try:
            print("现场截图：" + ctx.save_shot("FAILED"))
        except Exception:
            pass
        return 1
    except KeyboardInterrupt:
        print("\n已中断")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
