"""清理本项目 logs 下的旧截图/日志。默认只预览；加 --apply 才删除。"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pvz2.log_retention import clean_logs, normalized_policy  # noqa: E402


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
        policy = normalized_policy(json.load(f))
    parser = argparse.ArgumentParser(description="清理 logs/ 中过期或超过总大小上限的截图和日志（默认仅预览）")
    parser.add_argument("--apply", action="store_true", help="真正删除；不加时只显示将释放多少")
    parser.add_argument("--keep-days", type=float, default=None, help="覆盖配置：保留最近多少天")
    parser.add_argument("--max-mb", type=float, default=None, help="覆盖配置：清理后总大小上限MiB")
    parser.add_argument("--protect-minutes", type=float, default=None, help="覆盖配置：最近多少分钟的新证据禁删")
    parser.add_argument("--verbose", action="store_true", help="列出将删除/已删除的文件名（旧→新）")
    parser.add_argument("--json", action="store_true", help="输出机器可读JSON")
    parser.add_argument("--root", default=None, help="日志目录（默认项目logs/，通常无需指定）")
    args = parser.parse_args(argv)
    if args.keep_days is not None:
        policy["keep_days"] = args.keep_days
    if args.max_mb is not None:
        policy["max_total_mb"] = args.max_mb
    if args.protect_minutes is not None:
        policy["protect_minutes"] = args.protect_minutes
    logs_dir = os.path.abspath(args.root) if args.root else os.path.join(ROOT, "logs")
    report = clean_logs(logs_dir, policy, dry_run=not args.apply)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        mb = lambda n: f"{n / 1048576:.1f}MB"
        verb = "将删除" if report["dry_run"] else "已删除"
        amount = report["would_delete_count"] if report["dry_run"] else report["deleted_count"]
        freed = report["would_free_bytes"] if report["dry_run"] else report["freed_bytes"]
        print(f"日志目录：{logs_dir}")
        print(f"清理前：{report['before']['files']} 个文件 / {mb(report['before']['bytes'])}")
        print(f"{verb}：{amount} 个文件 / {mb(freed)}；原因统计：{report['by_reason']}")
        print(f"清理后：{report['after']['files']} 个文件 / {mb(report['after']['bytes'])}"
              f"（上限 {policy['max_total_mb']:g}MB，保留 {policy['keep_days']:g} 天，"
              f"最近 {policy['protect_minutes']:g} 分钟保护）")
        if report["over_cap_after"]:
            print("⚠ 清理后仍超出上限：可能都是保护窗口内的新证据或文件正被占用，将在下一周期再清。")
        if report["errors"]:
            print(f"⚠ {len(report['errors'])} 个文件未能删除（可能是正在使用），已保留并下次重试：")
            for err in report["errors"][:8]:
                print(f"  {err['path']}：{err['error']}")
        if not args.apply:
            print("这是预览模式，没有删除任何文件。确认无误后运行：python tools\\clean_logs.py --apply")
        elif args.verbose:
            for item in sorted(report["removed"], key=lambda x: x["mtime"]):
                print(f"  - {item['path']}  {mb(item['size'])}  [{item['reason']}]")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
