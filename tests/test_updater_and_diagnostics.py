from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from pvz2.server import create_server
from pvz2.updater import UpdateManager, validate_manifest
from tools.update_bootstrap import apply_pending_update


class UpdateManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pvz-update-test-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.root = self.tmp / "app"
        (self.root / "pvz2").mkdir(parents=True)
        (self.root / "web").mkdir()
        (self.root / "data").mkdir()
        (self.root / "logs").mkdir()
        (self.root / "pvz2" / "version.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
        (self.root / "web" / "old.txt").write_text("old", encoding="utf-8")
        (self.root / "config.json").write_text('{"mine":true}', encoding="utf-8")
        (self.root / "data" / "keep.db").write_bytes(b"user-data")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("pvz2/version.py", '__version__ = "1.2.0"\n')
            z.writestr("pvz2/hello.py", 'VALUE = "new-code"\n')
            z.writestr("web/new.txt", "new-web")
            z.writestr("tools/update_bootstrap.py", "marker = 1\n")
        self.zip_bytes = buf.getvalue()
        self.sha = hashlib.sha256(self.zip_bytes).hexdigest()

    def serve(self, manifest, zip_bytes=None):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                if self.path == "/latest.json":
                    data = json.dumps(manifest).encode()
                elif self.path == "/app.zip":
                    data = zip_bytes if zip_bytes is not None else outer.zip_bytes
                else:
                    self.send_error(404); return
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def manifest(self, base, version="1.2.0"):
        return {"schema": 1, "version": version, "notes": "fix test", "app": {
            "url": base + "/app.zip", "sha256": self.sha, "size": len(self.zip_bytes)}}

    def test_manifest_validation(self):
        with self.assertRaises(ValueError): validate_manifest({"schema": 2})
        with self.assertRaises(ValueError): validate_manifest({"schema": 1, "version": "bad", "app": {}})
        good = validate_manifest({"schema": 1, "version": "1.2.0", "app": {"url": "https://x/a.zip", "sha256": self.sha}})
        self.assertEqual(good["version"], "1.2.0")

    def test_full_download_apply_and_preserve_config_runtime_data(self):
        state = {}
        base_holder = []
        zip_bytes = self.zip_bytes
        class DynamicHandler(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                if self.path == "/latest.json": data = json.dumps(state["manifest"]).encode()
                elif self.path == "/app.zip": data = zip_bytes
                else: self.send_error(404); return
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), DynamicHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        state["manifest"] = self.manifest(base)
        cfg = {"update": {"enabled": True, "auto_download": True, "manifest_url": base + "/latest.json",
                          "allow_http_for_tests": True, "check_timeout_seconds": 3, "download_timeout_seconds": 5}}
        mgr = UpdateManager(self.root, cfg, version="1.0.0")
        status = mgr.check()
        self.assertEqual(status["latest_version"], "1.2.0", status)
        self.assertTrue(status["update_available"] and status["restart_required"], status)
        self.assertEqual((self.root / "pvz2" / "version.py").read_text(encoding="utf-8"), '__version__ = "1.0.0"\n')
        self.assertTrue((self.root / "updates" / "pending.json").is_file())
        applied = apply_pending_update(self.root)
        self.assertEqual(applied, "1.2.0")
        self.assertIn("1.2.0", (self.root / "pvz2" / "version.py").read_text())
        self.assertIn("new-code", (self.root / "pvz2" / "hello.py").read_text())
        self.assertEqual((self.root / "web" / "new.txt").read_text(), "new-web")
        self.assertFalse((self.root / "tests").exists(), "补丁只允许应用目录，不携带测试目录")
        self.assertEqual((self.root / "config.json").read_text(), '{"mine":true}')
        self.assertEqual((self.root / "data" / "keep.db").read_bytes(), b"user-data")
        self.assertFalse((self.root / "updates" / "pending.json").exists())
        self.assertTrue((self.root / "updates" / "backup" / "1.0.0" / "pvz2" / "version.py").is_file())

    def test_bad_hash_or_path_traversal_is_rejected_without_pending(self):
        state = {}
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                data = json.dumps(state["manifest"]).encode() if self.path == "/latest.json" else state["zip"]
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start(); self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        base=f"http://127.0.0.1:{srv.server_address[1]}"
        cfg={"update":{"enabled":True,"auto_download":True,"manifest_url":base+"/latest.json","allow_http_for_tests":True,"check_timeout_seconds":3,"download_timeout_seconds":5}}
        state["zip"]=self.zip_bytes; state["manifest"]=self.manifest(base); state["manifest"]["app"]["sha256"]="0"*64
        st=UpdateManager(self.root,cfg,version="1.0.0").check(); self.assertIn("SHA-256",st["error"]); self.assertFalse((self.root/"updates"/"pending.json").exists())
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:
            z.writestr("pvz2/version.py",'__version__ = "1.2.0"\n'); z.writestr("../evil.txt","x")
        bad=buf.getvalue(); state["zip"]=bad; state["manifest"]["app"].update(sha256=hashlib.sha256(bad).hexdigest(),size=len(bad))
        st=UpdateManager(self.root,cfg,version="1.0.0").check(); self.assertIn("不允许的路径",st["error"]); self.assertFalse((self.root/"updates"/"pending.json").exists())


class DiagnosticsAndUiTest(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(tempfile.mkdtemp(prefix="pvz-diag-test-")); self.addCleanup(lambda:shutil.rmtree(self.tmp,ignore_errors=True))
        self.httpd,self.service=create_server("127.0.0.1",0,str(self.tmp/"t.db"),start_worker=False,logger=lambda m:None)
        self.service.logs_dir=str(self.tmp/"logs"); Path(self.service.logs_dir).mkdir(); (Path(self.service.logs_dir)/"shots").mkdir()
        self.base=f"http://127.0.0.1:{self.httpd.server_address[1]}"; self.thread=threading.Thread(target=self.httpd.serve_forever,daemon=True); self.thread.start()
    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close(); self.service.close(); self.thread.join(timeout=2)
    def request(self,path,method="GET",obj=None):
        data=None if obj is None else json.dumps(obj).encode(); req=urllib.request.Request(self.base+path,data=data,method=method,headers={"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=5) as r: return r.status,r.headers,r.read()
        except Exception as e:
            if hasattr(e,"read"): return e.code,e.headers,e.read()
            raise
    def test_update_status_ui_wiring_and_diagnostics_export_download(self):
        st,_,raw=self.request("/api/update/status"); self.assertEqual(st,200); d=json.loads(raw); self.assertEqual(d["current_version"],"3.4.2"); self.assertEqual(d["manifest_url"].split("/")[-1],"latest.json")
        st,_,raw=self.request("/api/overview"); ov=json.loads(raw); self.assertIn("update",ov); self.assertEqual(ov["update"]["current_version"],"3.4.2")
        st,_,raw=self.request("/api/diagnostics/export","POST",{"note":"金币识别失败<test>","include_shots":False}); self.assertEqual(st,200,raw); info=json.loads(raw); self.assertTrue(info["filename"].endswith(".zip")); self.assertGreater(info["size"],100)
        st,h,blob=self.request(info["download_url"]); self.assertEqual(st,200); self.assertEqual(h["Content-Type"],"application/zip")
        z=zipfile.ZipFile(io.BytesIO(blob)); names=set(z.namelist()); self.assertIn("report.json",names); self.assertIn("tasks.json",names); self.assertIn("README_诊断包.txt",names)
        report=json.loads(z.read("report.json")); self.assertEqual(report["app_version"],"3.4.2"); self.assertEqual(report["user_note"],"金币识别失败<test>")
        html=self.request("/")[2].decode("utf-8"); js=self.request("/web/app.js")[2].decode("utf-8")
        for token in ('id="btnUpdate"', 'id="btnDiag"', 'id="sideVersion"'): self.assertIn(token,html)
        for token in ("checkForUpdates", "exportDiagnostics", "/api/update/check", "/api/update/install-restart", "/api/diagnostics/export"): self.assertIn(token,js)
        self.assertEqual(self.request("/api/diagnostics/file/not-valid.zip")[0],404)

    def test_coinfarm_timing_bounds_persistence_and_one_round_trial(self):
        self.service._timing_override = str(self.tmp / "coinfarm_timing.json")
        self.assertEqual(self.service.overview()["coinfarm"]["timing"]["tap_gap_ms"],
                         round(self.service.config["coinfarm"]["tap_gap_seconds"] * 1000, 1))
        for bad in (11, 121, "52", True, None):
            st, _, _ = self.request("/api/coinfarm/timing", "POST", {"tap_gap_ms": bad})
            self.assertEqual(st, 400, bad)
        st, _, raw = self.request("/api/coinfarm/timing", "POST", {"tap_gap_ms": 18})
        self.assertEqual(st, 200, raw)
        info = json.loads(raw); self.assertEqual(info["tap_gap_ms"], 18.0)
        self.assertAlmostEqual(self.service.config["coinfarm"]["tap_gap_seconds"], 0.018)
        self.assertTrue(Path(self.service._timing_override).is_file())
        st, _, raw = self.request("/api/coinfarm/timing", "POST", {"tap_gap_ms": 31.5, "trial": True})
        self.assertEqual(st, 202, raw)
        info = json.loads(raw); self.assertEqual(info["task"]["feature"], "coinfarm")
        self.assertEqual(info["task"]["payload"]["rounds"], 1)
        self.assertEqual(info["task"]["payload"]["timing_trial"]["tap_gap_ms"], 31.5)
        self.assertAlmostEqual(self.service.config["coinfarm"]["tap_gap_seconds"], 0.0315)
        ov = self.request("/api/overview")[2].decode("utf-8")
        self.assertIn("timing", json.loads(ov)["coinfarm"])


if __name__=="__main__": unittest.main()
