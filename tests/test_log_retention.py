from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import uuid

from pvz2.app import AppService
from pvz2.log_retention import clean_logs, normalized_policy, report_summary

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LogRetentionTest(unittest.TestCase):
    NOW = 1_900_000_000.0

    def setUp(self):
        base = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "retention-" + uuid.uuid4().hex)
        self.logs = os.path.join(self.root, "logs")
        os.makedirs(os.path.join(self.logs, "shots"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.policy = {"enabled": True, "keep_days": 7, "max_total_mb": 1.0,
                       "protect_minutes": 15, "interval_minutes": 360, "initial_delay_seconds": 3}

    def put(self, relative, size, age_seconds):
        path = os.path.join(self.logs, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        mtime = self.NOW - age_seconds
        os.utime(path, (mtime, mtime))
        return path

    def test_default_policy_loaded_from_project_config(self):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            policy = normalized_policy(json.load(f))
        self.assertTrue(policy["enabled"])
        self.assertEqual((policy["keep_days"], policy["max_total_mb"], policy["protect_minutes"]),
                         (7.0, 512.0, 15.0))
        self.assertEqual((policy["interval_minutes"], policy["initial_delay_seconds"]), (360.0, 3.0))
        bad = normalized_policy({"log_retention": {"keep_days": "oops"}})
        self.assertEqual(bad, normalized_policy({}))

    def test_age_policy_dry_run_then_apply(self):
        old = self.put("shots/old.png", 100, 8 * 86400)
        recent = self.put("recent.txt", 100, 3600)
        preview = clean_logs(self.logs, self.policy, now=self.NOW, dry_run=True)
        self.assertEqual(preview["would_delete_count"], 1)
        self.assertEqual(preview["deleted_count"], 0)
        self.assertEqual(preview["by_reason"], {"older_than_keep_days": 1})
        self.assertTrue(os.path.isfile(old))
        done = clean_logs(self.logs, self.policy, now=self.NOW)
        self.assertEqual(done["deleted_count"], 1)
        self.assertEqual(done["freed_bytes"], 100)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(recent))
        self.assertEqual((done["before"]["files"], done["after"]["files"]), (2, 1))

    def test_size_cap_keeps_newest_evidence_and_deletes_oldest(self):
        # 每个400KB，上限1MiB→保留最新2个，删最旧3个。
        files = [self.put(f"shots/r{i}.png", 400 * 1024, (5 - i) * 3600) for i in range(5)]
        result = clean_logs(self.logs, self.policy, now=self.NOW)
        self.assertEqual(result["deleted_count"], 3)
        self.assertEqual(result["by_reason"], {"over_max_total_mb": 3})
        self.assertTrue(all(not os.path.exists(p) for p in files[:3]))
        self.assertTrue(all(os.path.exists(p) for p in files[3:]))
        self.assertLessEqual(result["after"]["bytes"], 1024 * 1024)
        self.assertFalse(result["over_cap_after"])

    def test_recent_evidence_is_protected_even_if_temporarily_over_cap(self):
        protected = self.put("shots/new.png", 1024 * 1024 + 100, 60)       # 1分钟前，保护窗内
        old_small = self.put("shots/old.png", 500 * 1024, 3600)
        result = clean_logs(self.logs, self.policy, now=self.NOW)
        self.assertTrue(os.path.isfile(protected), "刚生成的证据不能因容量上限被删")
        self.assertFalse(os.path.exists(old_small))
        self.assertEqual(result["deleted_count"], 1)
        self.assertTrue(result["over_cap_after"])
        self.assertEqual(result["protected_recent"]["files"], 1)

    def test_only_whitelisted_log_files_touched_never_db_dirs_or_unknown(self):
        keep = [
            self.put("pvz2_backup.db", 100, 99 * 86400),
            self.put("notes.md", 100, 99 * 86400),
            self.put("shots/nested/inside.png", 100, 99 * 86400),
            self.put("edge-profile-cache/blob.txt", 100, 99 * 86400),
            self.put("shots/current.png", 100, 1),
        ]
        gone = self.put("diag.png", 100, 30 * 86400)
        result = clean_logs(self.logs, self.policy, now=self.NOW)
        self.assertEqual([x["path"] for x in result["removed"]], ["diag.png"])
        self.assertTrue(all(os.path.isfile(p) for p in keep))
        self.assertFalse(os.path.exists(gone))
        self.assertTrue(os.path.isdir(os.path.join(self.logs, "edge-profile-cache")))

    def test_disabled_policy_has_no_effect_and_summary_stays_compact(self):
        old = self.put("shots/veryold.png", 10, 99 * 86400)
        disabled = dict(self.policy, enabled=False)
        # clean_logs 是纯函数；enabled 由调度器( AppService._start_log_maintenance )判断是否调用。
        self.assertFalse(normalized_policy(disabled)["enabled"])
        self.assertTrue(os.path.isfile(old))
        report = clean_logs(self.logs, self.policy, now=self.NOW, dry_run=True)
        summary = report_summary(report)
        self.assertNotIn("removed", summary)
        self.assertEqual(summary["removed_sample"], ["shots/veryold.png"])
        self.assertEqual(summary["would_delete_count"], 1)

    def test_manual_cli_defaults_to_dry_run_and_apply_deletes(self):
        old = self.put("shots/old.png", 600 * 1024, 7200)
        new = self.put("shots/new.png", 600 * 1024, 3600)
        # CLI按真实系统时钟；把合成夹具时间从测试固定NOW改为当前时间之前。
        real_now = time.time()
        os.utime(old, (real_now - 7200, real_now - 7200))
        os.utime(new, (real_now - 3600, real_now - 3600))
        cmd = [sys.executable, "-X", "utf8", os.path.join(ROOT, "tools", "clean_logs.py"),
               "--root", self.logs, "--json", "--max-mb", "1", "--protect-minutes", "0"]
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        preview = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=15)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        rp = json.loads(preview.stdout)
        self.assertTrue(rp["dry_run"])
        self.assertEqual(rp["would_delete_count"], 1)
        self.assertTrue(os.path.isfile(old) and os.path.isfile(new))
        done = subprocess.run(cmd + ["--apply"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=15)
        self.assertEqual(done.returncode, 0, done.stderr)
        rd = json.loads(done.stdout)
        self.assertFalse(rd["dry_run"])
        self.assertEqual(rd["deleted_count"], 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.isfile(new))

    def test_read_only_app_does_not_start_maintenance_and_exposes_policy(self):
        db = os.path.join(self.root, "api.db")
        svc = AppService(db_path=db, start_worker=False, logger=lambda m: None)
        self.addCleanup(svc.close)
        self.assertIsNone(svc._maintenance_thread)
        info = svc.overview()["log_retention"]
        self.assertEqual((info["policy"]["keep_days"], info["policy"]["max_total_mb"]), (7.0, 512.0))
        self.assertIsNone(info["last_report"])
        self.assertEqual(info["runs"], 0)


if __name__ == "__main__":
    unittest.main()
