import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import app as app_mod
import catalog as catalog_mod
import cli_sessions as cli_sessions_mod
import providers as providers_mod
import quota as quota_mod
from cli_sessions import AgyAcpPool, CodexAppServerPool, DshAcpPool, GenericAcpPool

REPLAY_SCRIPT = Path(__file__).resolve().parent / "fixtures" / "replay_cli.py"


@contextmanager
def _replay_subprocess(mode, log_path):
    """Redirect _JsonRpcProcess to launch replay_cli.py directly via sys.executable over real stdio pipes."""
    orig_cls = cli_sessions_mod._JsonRpcProcess

    class _ReplayJsonRpcProcess(orig_cls):
        def __init__(self, cmd, env=None, cwd=None, on_notification=None, on_server_request=None):
            replay_cmd = [sys.executable, str(REPLAY_SCRIPT), mode, str(log_path)]
            super().__init__(
                replay_cmd,
                env=env,
                cwd=cwd,
                on_notification=on_notification,
                on_server_request=on_server_request,
            )

    with mock.patch.object(cli_sessions_mod, "_JsonRpcProcess", _ReplayJsonRpcProcess):
        yield


def _read_recorded(log_path):
    p = Path(log_path)
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


class ProtocolReplayAndMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_codex_app_server_protocol_replay_and_thread_reuse(self):
        log_path = self.tmp_path / "codex.jsonl"
        pool = CodexAppServerPool()
        events = []
        try:
            with _replay_subprocess("codex", log_path):
                res1 = pool.complete_turn(
                    "fake_codex",
                    messages=[
                        {"role": "system", "content": "保持简洁"},
                        {"role": "user", "content": "检查状态"},
                    ],
                    model="gpt-6-astra",
                    effort="high",
                    workspace_dir=str(self.tmp_path),
                    session_key="run:101:direct",
                    permission_mode="read_only",
                    on_event=events.append,
                )
                self.assertEqual(res1["content"], "Codex 回放：首轮分析完成。")
                self.assertIn("先检查仓库文件结构", res1["reasoning"])
                self.assertEqual(res1["usage"]["input_tokens"], 1200)
                self.assertEqual(res1["usage"]["cached_input_tokens"], 800)
                self.assertTrue(any(step.get("type") == "command" and "git status" in step.get("title", "") for step in res1["trace"]))
                self.assertTrue(any(ev.get("type") == "text_delta" for ev in events))

                # Second turn should reuse the same thread_id and skip thread/start
                res2 = pool.complete_turn(
                    "fake_codex",
                    messages=[
                        {"role": "system", "content": "保持简洁"},
                        {"role": "user", "content": "检查状态"},
                        {"role": "assistant", "content": res1["content"]},
                        {"role": "user", "content": "继续总结"},
                    ],
                    model="gpt-6-astra",
                    effort="high",
                    workspace_dir=str(self.tmp_path),
                    session_key="run:101:direct",
                    permission_mode="read_only",
                )
                self.assertEqual(res2["content"], "Codex 复用线程二轮完成。")

                rl = pool.read_rate_limits("fake_codex", timeout=5.0)
                self.assertEqual(rl["planType"], "pro")
                bars = quota_mod._format_codex_quota_bars(rl, "2026-11-28T00:00:00+00:00")
                self.assertEqual(bars["title"], "Codex (Pro)")
                self.assertEqual(len(bars["bars"]), 2)
        finally:
            pool.shutdown()

        recorded = [r["msg"] for r in _read_recorded(log_path)]
        thread_starts = [m for m in recorded if m.get("method") == "thread/start"]
        turn_starts = [m for m in recorded if m.get("method") == "turn/start"]
        self.assertEqual(len(thread_starts), 1)
        self.assertEqual(len(turn_starts), 2)
        self.assertEqual(turn_starts[1]["params"]["input"][0]["text"], "继续总结")

    def test_agy_acp_protocol_replay_permissions_and_reuse(self):
        log_path = self.tmp_path / "agy.jsonl"
        pool = AgyAcpPool()
        events = []
        try:
            with _replay_subprocess("agy", log_path):
                res1 = pool.complete_turn(
                    "fake_agy",
                    messages=[
                        {"role": "system", "content": "遵循极简规则"},
                        {"role": "user", "content": "阅读并分析 app.py"},
                    ],
                    model="gemini-4-argon-high",
                    workspace_dir=str(self.tmp_path),
                    session_key="run:202:direct",
                    permission_mode="read_only",
                    max_tool_calls=5,
                    on_event=events.append,
                )
                self.assertEqual(res1["content"], "Antigravity ACP 首轮回放完成。")
                self.assertIn("权限边界", res1["reasoning"])
                self.assertEqual(res1["usage"]["total_tokens"], 590)
                self.assertTrue(any(step.get("type") == "tool" and "def make_server" in step.get("detail", "") for step in res1["trace"]))

                res2 = pool.complete_turn(
                    "fake_agy",
                    messages=[
                        {"role": "system", "content": "遵循极简规则"},
                        {"role": "user", "content": "阅读并分析 app.py"},
                        {"role": "assistant", "content": res1["content"]},
                        {"role": "user", "content": "给出简短结论"},
                    ],
                    model="gemini-4-argon-high",
                    workspace_dir=str(self.tmp_path),
                    session_key="run:202:direct",
                    permission_mode="read_only",
                )
                self.assertEqual(res2["content"], "Antigravity ACP 二轮复用完成。")
        finally:
            pool.shutdown()

        recorded = [r["msg"] for r in _read_recorded(log_path)]
        session_news = [m for m in recorded if m.get("method") == "session/new"]
        self.assertEqual(len(session_news), 1)
        self.assertEqual(
            session_news[0]["params"]["_meta"]["antigravity"]["systemPrompt"]["append"],
            "遵循极简规则",
        )
        perm_replies = [m["result"]["outcome"]["optionId"] for m in recorded if "result" in m and isinstance(m.get("result"), dict) and "outcome" in m["result"]]
        self.assertEqual(perm_replies, ["allow_once_id", "reject_once_id"])

    def test_dsh_acp_protocol_replay_config_options_and_kind_other_permissions(self):
        log_path = self.tmp_path / "dsh.jsonl"
        pool = DshAcpPool()
        try:
            with _replay_subprocess("dsh", log_path):
                res = pool.complete_turn(
                    "fake_dsh",
                    messages=[{"role": "user", "content": "检查 storage.py"}],
                    model="deepseek-v4-pro",
                    workspace_dir=str(self.tmp_path),
                    session_key="run:303:direct",
                    permission_mode="read_only",
                )
                self.assertEqual(res["content"], "DSH ACP 回放验证成功。")
                self.assertEqual(res["usage"]["total_tokens"], 777)
                self.assertTrue(any("class Storage:" in step.get("detail", "") for step in res["trace"]))
        finally:
            pool.shutdown()

        recorded = [r["msg"] for r in _read_recorded(log_path)]
        set_cfgs = [m["params"] for m in recorded if m.get("method") == "session/set_config_option"]
        # Should prefer deepseek-account over deepseek-official for deepseek-v4-pro
        model_cfgs = [c for c in set_cfgs if c.get("configId") == "model"]
        self.assertEqual(len(model_cfgs), 1)
        self.assertIn("deepseek-account", model_cfgs[0]["value"])
        # Should sync mode config to read-only
        mode_cfgs = [c for c in set_cfgs if c.get("configId") == "mode"]
        self.assertEqual(len(mode_cfgs), 1)
        self.assertEqual(mode_cfgs[0]["value"], "read-only")
        # kind="other" with title="read" allowed, title="edit" rejected
        perm_replies = [m["result"]["outcome"]["optionId"] for m in recorded if "result" in m and isinstance(m.get("result"), dict) and "outcome" in m["result"]]
        self.assertEqual(perm_replies, ["allow_once", "reject_once"])

    def test_generic_acp_protocol_replay(self):
        log_path = self.tmp_path / "generic.jsonl"
        pool = GenericAcpPool()
        try:
            res = pool.complete_turn(
                [sys.executable, str(REPLAY_SCRIPT), "generic_acp", str(log_path)],
                messages=[{"role": "user", "content": "搜索关键字"}],
                model="auto",
                workspace_dir=str(self.tmp_path),
                session_key="run:404:direct",
                permission_mode="read_only",
            )
            self.assertEqual(res["content"], "Generic ACP 回放成功。")
            self.assertEqual(res["reasoning"], "通用 ACP 思考片段")
            self.assertEqual(res["usage"]["total_tokens"], 265)
            self.assertTrue(any("matched 3 lines" in step.get("detail", "") for step in res["trace"]))
        finally:
            pool.shutdown()

    def test_module_split_exports_and_sqlite_maintenance_and_hot_backup(self):
        # 1. Verify catalog.py / quota.py / providers.py re-export compatibility
        self.assertIs(providers_mod.PROVIDER_PRESETS, catalog_mod.PROVIDER_PRESETS)
        self.assertIs(providers_mod.PROVIDER_CAPABILITIES, catalog_mod.PROVIDER_CAPABILITIES)
        self.assertIs(providers_mod.get_provider_capabilities, catalog_mod.get_provider_capabilities)
        self.assertIs(providers_mod.get_model_catalog, catalog_mod.get_model_catalog)
        self.assertIs(providers_mod.get_quota_summary, quota_mod.get_quota_summary)

        # 2. End-to-end HTTP test for SQLite stats, maintain, and redacted hot backup
        db_file = self.tmp_path / "wb.db"
        server = app_mod.make_server(host="127.0.0.1", port=0, db_path=str(db_file))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        token = server.auth_token

        def req_json(method, path, body=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"X-Workbench-Token": token, "Origin": base}
            if data is not None:
                headers["Content-Type"] = "application/json"
            r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        try:
            # Seed a provider with secret and a run
            server.engine.storage.save_provider({
                "name": "测试接口",
                "kind": "http",
                "preset": "custom",
                "base_url": "https://example.com/v1",
                "api_key": "sk-secret-backup-check-9999",
                "default_model": "gpt-4o-mini",
            })
            server.engine.storage.create_run("测试备份会话", "目标", "", "direct", [{"id": "a", "role": "执行", "service": "mock"}])

            st, stats = req_json("GET", "/api/system/db/stats")
            self.assertEqual(st, 200)
            self.assertEqual(stats["tables"]["runs"], 1)
            self.assertEqual(stats["tables"]["providers"], 1)
            self.assertGreater(stats["size_bytes"], 0)

            st, maint = req_json("POST", "/api/system/db/maintain", {"vacuum": True})
            self.assertEqual(st, 200)
            self.assertTrue(maint["ok"])
            self.assertEqual(maint["integrity"], "ok")

            # Export redacted hot backup
            backup_path = self.tmp_path / "exported_clean.db"
            st, bkp = req_json("POST", "/api/system/db/backup", {
                "dest_path": str(backup_path),
                "redact_secrets": True,
            })
            self.assertEqual(st, 200)
            self.assertTrue(bkp["ok"])
            self.assertTrue(backup_path.is_file())
            self.assertGreater(bkp["size_bytes"], 0)

            # Inspect backup DB directly: runs preserved, api_key stripped
            conn = sqlite3.connect(str(backup_path))
            try:
                runs_cnt = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
                api_key_val = conn.execute("SELECT api_key FROM providers").fetchone()[0]
                self.assertEqual(runs_cnt, 1)
                self.assertEqual(api_key_val, "")
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.engine.shutdown()
            server.server_close()

    def test_prompt_cache_optimizations_no_image_resend_resume_and_usage_accounting(self):
        # 1. Verify ACP cachedReadTokens uncached-input accounting & no old image resend on reused turn
        png_path = self.tmp_path / "shot.png"
        png_path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

        log_agy = self.tmp_path / "agy_cache.jsonl"
        persisted = {}
        pool1 = AgyAcpPool()
        try:
            with _replay_subprocess("agy", log_agy):
                pool1.complete_turn(
                    "fake_agy",
                    messages=[{"role": "user", "content": "看图"}],
                    model="gemini-4-argon-high",
                    workspace_dir=str(self.tmp_path),
                    images=[str(png_path)],
                    latest_images=[str(png_path)],
                    session_key="run:901:direct",
                    permission_mode="read_only",
                    on_session_update=lambda m: persisted.update(m),
                )
                self.assertEqual(persisted.get("external_id"), "agy_sess_1")

                res2 = pool1.complete_turn(
                    "fake_agy",
                    messages=[
                        {"role": "user", "content": "看图"},
                        {"role": "assistant", "content": "好的"},
                        {"role": "user", "content": "追问文字"},
                    ],
                    model="gemini-4-argon-high",
                    workspace_dir=str(self.tmp_path),
                    images=[str(png_path)],
                    latest_images=[],
                    session_key="run:901:direct",
                    permission_mode="read_only",
                    on_session_update=lambda m: persisted.update(m),
                )
                norm = providers_mod.normalize_usage(res2["usage"])
                self.assertEqual(norm["uncached_input_tokens"], 150)
                self.assertEqual(norm["cached_tokens"], 11900)
                self.assertEqual(norm["input_tokens"], 12050)
                self.assertEqual(norm["total_tokens"], 12160)
        finally:
            pool1.shutdown()

        rec_agy = [r["msg"] for r in _read_recorded(log_agy)]
        prompts = [m for m in rec_agy if m.get("method") == "session/prompt"]
        self.assertEqual(len(prompts), 2)
        self.assertTrue(any(b.get("type") == "image" for b in prompts[0]["params"]["prompt"]))
        # Reused turn must NOT resend historical image when latest_images is empty
        self.assertFalse(any(b.get("type") == "image" for b in prompts[1]["params"]["prompt"]))

        # 2. Simulate process restart: brand-new AgyAcpPool resumes via session/resume using persisted_session
        log_agy_restart = self.tmp_path / "agy_restart.jsonl"
        pool2 = AgyAcpPool()
        try:
            with _replay_subprocess("agy", log_agy_restart):
                pool2.complete_turn(
                    "fake_agy",
                    messages=[
                        {"role": "user", "content": "看图"},
                        {"role": "assistant", "content": "好的"},
                        {"role": "user", "content": "追问文字"},
                        {"role": "assistant", "content": "完成"},
                        {"role": "user", "content": "重启后继续追问"},
                    ],
                    model="gemini-4-argon-high",
                    workspace_dir=str(self.tmp_path),
                    images=[str(png_path)],
                    latest_images=[],
                    session_key="run:901:direct",
                    permission_mode="read_only",
                    persisted_session=dict(persisted),
                )
        finally:
            pool2.shutdown()

        rec_restart = [r["msg"] for r in _read_recorded(log_agy_restart)]
        self.assertTrue(any(m.get("method") == "session/resume" for m in rec_restart))
        self.assertFalse(any(m.get("method") == "session/new" for m in rec_restart))

        # 3. Simulate process restart for Codex: brand-new CodexAppServerPool resumes via thread/resume
        log_codex_restart = self.tmp_path / "codex_restart.jsonl"
        cpool = CodexAppServerPool()
        try:
            with _replay_subprocess("codex", log_codex_restart):
                cpool.complete_turn(
                    "fake_codex",
                    messages=[
                        {"role": "user", "content": "首轮"},
                        {"role": "assistant", "content": "答复"},
                        {"role": "user", "content": "重启后继续"},
                    ],
                    model="gpt-6-astra",
                    workspace_dir=str(self.tmp_path),
                    images=[str(png_path)],
                    latest_images=[],
                    session_key="run:902:direct",
                    permission_mode="read_only",
                    persisted_session={
                        "external_id": "codex_thread_99",
                        "workspace_dir": str(self.tmp_path),
                        "permission_mode": "read_only",
                        "synced_count": 2,
                    },
                )
        finally:
            cpool.shutdown()

        rec_codex = [r["msg"] for r in _read_recorded(log_codex_restart)]
        self.assertTrue(any(m.get("method") == "thread/resume" and m["params"]["threadId"] == "codex_thread_99" for m in rec_codex))
        self.assertFalse(any(m.get("method") == "thread/start" for m in rec_codex))
        turn_start = next(m for m in rec_codex if m.get("method") == "turn/start")
        self.assertFalse(any(it.get("type") == "localImage" for it in turn_start["params"]["input"]))

        # 4. Verify HTTP mode freezes system prompt byte-for-byte across turns even when workspace/permission changes
        import engine as engine_mod
        from storage import Storage

        ws_dir = self.tmp_path / "http_ws"
        ws_dir.mkdir()
        (ws_dir / "a.py").write_text("x = 1\n", encoding="utf-8")
        st_db = Storage(str(self.tmp_path / "http_prefix.db"))
        eng = engine_mod.TaskEngine(st_db)
        captured_requests = []

        class _FakeHttpProvider:
            kind = "http"
            name = "FakeHTTP"

            def complete(self, req, on_event=None):
                captured_requests.append(req["messages"])
                return {
                    "content": f"reply #{len(captured_requests)}",
                    "usage": {"input_tokens": 1000, "cached_tokens": 800, "output_tokens": 20, "total_tokens": 1020},
                }

        try:
            run_id = eng.create_run({
                "title": "前缀缓存测试",
                "goal": "第一问",
                "mode": "direct",
                "workspace_dir": str(ws_dir),
                "members": [{"id": "assistant", "role": "执行", "service": "http", "model": "deepseek-flash", "provider_name": "DeepSeek"}],
            })
            st_db.add_message(run_id, "user", "我", "第一问")
            with mock.patch.object(engine_mod, "provider_for", return_value=_FakeHttpProvider()):
                eng._direct(run_id)
                # Mutate workspace files & permission mode before turn 2
                (ws_dir / "new_file.py").write_text("y = 2\n", encoding="utf-8")
                st_db.set_config("ui_prefs", {"permission_mode": "workspace_write"})
                st_db.add_message(run_id, "user", "我", "第二问")
                eng._direct(run_id)

            self.assertEqual(len(captured_requests), 2)
            # System prompt (message 0) MUST remain byte-for-byte identical to preserve KV prefix cache
            self.assertEqual(captured_requests[0][0]["content"], captured_requests[1][0]["content"])
            # Workspace & permission deltas should be appended to the latest user message instead
            self.assertIn("权限状态更新", captured_requests[1][-1]["content"])
            self.assertIn("工作区目录更新", captured_requests[1][-1]["content"])
            run_obj = st_db.get_run(run_id)
            self.assertEqual(run_obj["stats"]["tokens"]["latest_cache_hit_pct"], 80)
        finally:
            eng.shutdown()
            st_db.close()

    def test_timing_split_decode_tps_ttft_and_readonly_skips_checkpoint(self):
        import time as _time
        import engine as engine_mod
        from storage import Storage

        ws_dir = self.tmp_path / "timing_ws"
        ws_dir.mkdir()
        st_db = Storage(str(self.tmp_path / "timing.db"))
        st_db.set_config("ui_prefs", {"permission_mode": "read_only"})
        eng = engine_mod.TaskEngine(st_db)

        class _TimedToolProvider:
            kind = "http"
            name = "TimedMock"

            def complete(self, req, on_event=None):
                _time.sleep(0.06)  # TTFT prefill wait
                if on_event:
                    on_event({"type": "thinking_delta", "delta": "thinking"})
                _time.sleep(0.05)  # decode segment 1
                if on_event:
                    on_event({"type": "tool", "tool_type": "tool", "title": "read_file", "status": "running"})
                _time.sleep(0.25)  # slow tool execution (should NOT penalize pure decode TPS)
                if on_event:
                    on_event({"type": "tool", "tool_type": "tool", "title": "read_file", "status": "completed"})
                if on_event:
                    on_event({"type": "text_delta", "delta": "final answer"})
                _time.sleep(0.05)  # decode segment 2
                return {
                    "content": "final answer",
                    "usage": {"input_tokens": 500, "output_tokens": 100, "total_tokens": 600},
                }

        try:
            run_id = eng.create_run({
                "title": "耗时拆分测试",
                "goal": "测试纯解码 TPS",
                "mode": "direct",
                "workspace_dir": str(ws_dir),
                "members": [{"id": "assistant", "role": "执行", "service": "http", "model": "deepseek-flash", "provider_name": "DeepSeek"}],
            })
            st_db.add_message(run_id, "user", "我", "测试纯解码 TPS")
            with mock.patch.object(engine_mod, "provider_for", return_value=_TimedToolProvider()), \
                 mock.patch.object(engine_mod, "capture_checkpoint") as mock_cp:
                eng._direct(run_id)
                # read_only mode must skip hidden Git checkpoints completely
                mock_cp.assert_not_called()

            stats = st_db.get_run(run_id)["stats"]
            self.assertGreaterEqual(stats["tool_duration_ms"], 180)
            self.assertGreater(stats["decode_duration_ms"], 0)
            self.assertLess(stats["decode_duration_ms"], stats["model_duration_ms"])
            self.assertIsNotNone(stats["avg_ttft_ms"])
            self.assertGreaterEqual(stats["avg_ttft_ms"], 30)
            # Pure decode TPS excludes tool wait so it must be strictly higher than end-to-end TPS
            self.assertGreater(stats["tps"], stats["e2e_tps"])
        finally:
            eng.shutdown()
            st_db.close()

    def test_repeat_tool_reminder_and_tool_result_pruning(self):
        import threading as _threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        ws_dir = self.tmp_path / "repeat_ws"
        ws_dir.mkdir()
        (ws_dir / "big.txt").write_text(("LINE_DATA_" * 400) + "\nEND_MARKER", encoding="utf-8")

        seen_bodies = []

        class _MockHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
                body = json.loads(raw.decode("utf-8"))
                seen_bodies.append(body)
                step = len(seen_bodies)
                if step <= 3:
                    resp = {
                        "choices": [{
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": f"call_{step}",
                                    "type": "function",
                                    "function": {
                                        "name": "read_workspace_file",
                                        "arguments": json.dumps({"path": "big.txt"}),
                                    },
                                }],
                            }
                        }],
                        "usage": {"prompt_tokens": 200, "completion_tokens": 10, "total_tokens": 210},
                    }
                else:
                    resp = {
                        "choices": [{"message": {"role": "assistant", "content": "已综合 big.txt 完成回答"}}],
                        "usage": {"prompt_tokens": 300, "completion_tokens": 20, "total_tokens": 320},
                    }
                data = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        port = srv.server_address[1]
        t = _threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            prov = providers_mod.HTTPProvider(
                base_url=f"http://127.0.0.1:{port}/v1",
                model="deepseek-flash",
                api_key="sk-test",
            )
            res = prov.complete({
                "messages": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "读 big.txt"},
                ],
                "workspace_dir": str(ws_dir),
                "permission_mode": "read_only",
                "disable_stream": True,
                "prune_threshold_tokens": 600,
            })
            self.assertIn("完成回答", res["content"])
            self.assertEqual(len(seen_bodies), 4)
            # Round 4 messages must contain: (a) repeat-tool reminder on the 3rd identical call, (b) pruned early tool output
            r4_msgs = seen_bodies[3]["messages"]
            tool_msgs = [m for m in r4_msgs if m.get("role") == "tool"]
            self.assertEqual(len(tool_msgs), 3)
            self.assertIn("系统防循环提醒", tool_msgs[2]["content"])
            self.assertIn("早期工具输出已自动剪枝", tool_msgs[0]["content"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_http_prefix_cache_llm_summary_and_fallback(self):
        import threading as _threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import engine as engine_mod
        from storage import Storage

        ws_dir = self.tmp_path / "compact_ws"
        ws_dir.mkdir()
        (ws_dir / "a.py").write_text("x = 1\n", encoding="utf-8")

        captured = []
        fail_flag = {"fail": False}

        class _MockSummaryHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
                body = json.loads(raw.decode("utf-8"))
                captured.append(body)
                if fail_flag["fail"]:
                    self.send_response(500)
                    self.end_headers()
                    return
                resp = {
                    "choices": [{"message": {"role": "assistant", "content": "- 核心目标：完成模块重构\n- 关键文件：a.py"}}],
                    "usage": {"prompt_tokens": 1000, "prompt_tokens_details": {"cached_tokens": 950}, "completion_tokens": 30, "total_tokens": 1030},
                }
                data = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockSummaryHandler)
        port = srv.server_address[1]
        _threading.Thread(target=srv.serve_forever, daemon=True).start()

        st_db = Storage(str(self.tmp_path / "compact.db"))
        eng = engine_mod.TaskEngine(st_db)
        try:
            pid = st_db.save_provider({
                "name": "MockDeepSeek",
                "preset": "deepseek",
                "kind": "http",
                "base_url": f"http://127.0.0.1:{port}/v1",
                "api_key": "sk-test",
                "default_model": "deepseek-flash",
                "is_default": True,
            })
            run_id = eng.create_run({
                "title": "智能摘要测试",
                "goal": "重构模块",
                "mode": "direct",
                "workspace_dir": str(ws_dir),
                "members": [{"id": "assistant", "role": "执行", "service": "http", "provider_id": pid, "model": "deepseek-flash", "provider_name": "MockDeepSeek"}],
            })
            frozen_sys = "FROZEN_SYSTEM_PREFIX_BYTES_V1"
            st_db.save_cli_session_handle(run_id, "http_prefix", {
                "base_system": frozen_sys,
                "workspace_dir": str(ws_dir),
                "model": "deepseek-flash",
            })
            for idx in range(8):
                st_db.add_message(run_id, "user" if idx % 2 == 0 else "assistant", "u" if idx % 2 == 0 else "a", f"长对话记录第 {idx} 轮：" + ("详情内容" * 80))

            cres = eng.compact_run(run_id, keep_recent=2, auto=False)
            self.assertTrue(cres["compacted"])
            self.assertEqual(cres["summary_method"], "llm_prefix_cache")
            self.assertEqual(len(captured), 1)
            sent_msgs = captured[0]["messages"]
            # Must replay exact frozen system prompt + tools schema and put compaction instruction at tail
            self.assertEqual(sent_msgs[0]["role"], "system")
            self.assertEqual(sent_msgs[0]["content"], frozen_sys)
            self.assertTrue(isinstance(captured[0].get("tools"), list) and len(captured[0]["tools"]) > 0)
            self.assertEqual(sent_msgs[-1]["role"], "user")
            self.assertIn("压缩引擎", sent_msgs[-1]["content"])

            # Now simulate HTTP 500 failure -> must gracefully fall back to local structured summary
            fail_flag["fail"] = True
            for idx in range(6):
                st_db.add_message(run_id, "user" if idx % 2 == 0 else "assistant", "u" if idx % 2 == 0 else "a", f"后续轮次 {idx}：" + ("继续排查" * 80))
            cres2 = eng.compact_run(run_id, keep_recent=2, auto=False)
            self.assertTrue(cres2["compacted"])
            self.assertEqual(cres2["summary_method"], "local")
        finally:
            eng.shutdown()
            st_db.close()
            srv.shutdown()
            srv.server_close()

    def test_steer_three_paths_http_codex_and_acp_soft(self):
        import threading as _threading
        import time as _time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import engine as engine_mod
        from storage import Storage

        # 1. HTTP active steer: inject user message between tool call and next model step
        ws_dir = self.tmp_path / "steer_ws"
        ws_dir.mkdir()
        (ws_dir / "note.txt").write_text("hello", encoding="utf-8")

        http_bodies = []
        entered_tool = _threading.Event()
        steer_sent = _threading.Event()

        class _SteerHttpHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
                body = json.loads(raw.decode("utf-8"))
                http_bodies.append(body)
                if len(http_bodies) == 1:
                    entered_tool.set()
                    steer_sent.wait(timeout=5.0)
                    resp = {
                        "choices": [{
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [{
                                    "id": "call_s1",
                                    "type": "function",
                                    "function": {"name": "read_workspace_file", "arguments": json.dumps({"path": "note.txt"})},
                                }],
                            }
                        }],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
                    }
                else:
                    resp = {
                        "choices": [{"message": {"role": "assistant", "content": "已按中途纠偏完成"}}],
                        "usage": {"prompt_tokens": 150, "completion_tokens": 15, "total_tokens": 165},
                    }
                data = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _SteerHttpHandler)
        port = srv.server_address[1]
        _threading.Thread(target=srv.serve_forever, daemon=True).start()

        st_db = Storage(str(self.tmp_path / "steer.db"))
        eng = engine_mod.TaskEngine(st_db)
        try:
            pid = st_db.save_provider({
                "name": "SteerHTTP",
                "preset": "deepseek",
                "kind": "http",
                "base_url": f"http://127.0.0.1:{port}/v1",
                "api_key": "sk-test",
                "default_model": "deepseek-flash",
                "is_default": True,
            })
            run_id = eng.create_run({
                "title": "Steer测试",
                "goal": "读一下 note.txt",
                "mode": "direct",
                "workspace_dir": str(ws_dir),
                "members": [{"id": "assistant", "role": "执行", "service": "http", "provider_id": pid, "model": "deepseek-flash", "provider_name": "SteerHTTP"}],
            })
            st_db.add_message(run_id, "user", "我", "读一下 note.txt")
            st_db.update_run(run_id, status="running")

            worker_t = _threading.Thread(target=eng._direct, args=(run_id,), daemon=True)
            worker_t.start()
            self.assertTrue(entered_tool.wait(timeout=5.0))
            steered_run = eng.add_user_message(run_id, "顺便改成英文输出", continue_run=True, steer=True)
            self.assertEqual(steered_run.get("steer_mode"), "http_active")
            steer_sent.set()
            worker_t.join(timeout=8.0)

            self.assertEqual(len(http_bodies), 2)
            r2_text = "\n".join(str(m.get("content") or "") for m in http_bodies[1]["messages"])
            self.assertIn("顺便改成英文输出", r2_text)
        finally:
            eng.shutdown()
            st_db.close()
            srv.shutdown()
            srv.server_close()

        # 2. Codex native turn/steer via replay subprocess
        log_codex = self.tmp_path / "codex_steer.jsonl"
        cpool = CodexAppServerPool()
        codex_box = {}
        try:
            with _replay_subprocess("codex", log_codex):
                def _run_codex_turn():
                    codex_box["res"] = cpool.complete_turn(
                        "fake_codex",
                        messages=[{"role": "user", "content": "__WAIT_STEER__ 先查一下"}],
                        model="gpt-6-astra",
                        workspace_dir=str(self.tmp_path),
                        session_key="run:701:direct",
                        run_id=701,
                    )

                ct = _threading.Thread(target=_run_codex_turn, daemon=True)
                ct.start()
                for _ in range(50):
                    if 701 in cpool._active_runs:
                        break
                    _time.sleep(0.05)
                ok_steer = cpool.steer_run(701, "改为只检查核心模块")
                self.assertTrue(ok_steer)
                ct.join(timeout=8.0)
                self.assertIn("res", codex_box)
        finally:
            cpool.shutdown()
        codex_rec = [r["msg"] for r in _read_recorded(log_codex)]
        self.assertTrue(any(m.get("method") == "turn/steer" for m in codex_rec))

        # 3. ACP soft_cancel_run preserves sessionId so next turn reuses same session
        log_agy = self.tmp_path / "agy_soft_steer.jsonl"
        apool = AgyAcpPool()
        try:
            with _replay_subprocess("agy", log_agy):
                def _run_agy_turn():
                    apool.complete_turn(
                        "fake_agy",
                        messages=[{"role": "user", "content": "__WAIT_CANCEL__ 初始任务"}],
                        model="gemini-4-argon-high",
                        workspace_dir=str(self.tmp_path),
                        session_key="run:702:direct",
                        run_id=702,
                    )

                at = _threading.Thread(target=_run_agy_turn, daemon=True)
                at.start()
                for _ in range(50):
                    if 702 in apool._active_runs:
                        break
                    _time.sleep(0.05)
                self.assertTrue(apool.soft_cancel_run(702))
                at.join(timeout=8.0)
                # Session MUST still be cached for reuse (not invalidated)
                self.assertIn("run:702:direct", apool._sessions)
                # Next turn reuses the exact same sessionId without session/new
                apool.complete_turn(
                    "fake_agy",
                    messages=[
                        {"role": "user", "content": "__WAIT_CANCEL__ 初始任务"},
                        {"role": "user", "content": "纠偏后的新指令"},
                    ],
                    model="gemini-4-argon-high",
                    workspace_dir=str(self.tmp_path),
                    session_key="run:702:direct",
                    run_id=702,
                )
        finally:
            apool.shutdown()
        agy_rec = [r["msg"] for r in _read_recorded(log_agy)]
        self.assertEqual(sum(1 for m in agy_rec if m.get("method") == "session/new"), 1)
        self.assertTrue(any(m.get("method") == "session/cancel" for m in agy_rec))
        self.assertEqual(sum(1 for m in agy_rec if m.get("method") == "session/prompt"), 2)

    def test_layered_skill_and_rule_shadowing_and_budget(self):
        import extensions as ext_mod
        from storage import Storage

        ws_dir = self.tmp_path / "layered_ws"
        (ws_dir / ".agents" / "skills" / "code-review").mkdir(parents=True)
        (ws_dir / ".agents" / "skills" / "code-review" / "SKILL.md").write_text(
            "---\nname: code-review\ndescription: 项目专属 TS 审查\n---\n# Project Code Review\nUse ESLint.",
            encoding="utf-8",
        )
        (ws_dir / ".agents" / "rules").mkdir(parents=True)
        (ws_dir / ".agents" / "rules" / "style.md").write_text(
            "---\ntrigger: always_on\n---\n# Shared Rule\nProject rule body.",
            encoding="utf-8",
        )

        st_db = Storage(str(self.tmp_path / "layered.db"))
        try:
            ext_mod.save_workbench_skill(st_db, {
                "name": "code-review",
                "description": "工作台全局审查",
                "content": "GLOBAL_WB_REVIEW_BODY " * 40,
                "enabled": True,
            })
            fake_global_skills = [{
                "id": "agy-skill:code-review",
                "name": "code-review",
                "description": "全局插件审查",
                "source": "antigravity",
                "source_label": "Antigravity",
                "scope": "global",
                "enabled": True,
                "shared_inject": True,
                "tokens": 90,
                "path": str(ws_dir),
            }]
            fake_global_rules = [{
                "id": "agy-rule:shared",
                "name": "Shared Rule",
                "description": "全局同名规则",
                "source": "antigravity",
                "source_label": "Antigravity",
                "scope": "global",
                "trigger": "always_on",
                "content": "GLOBAL_RULE_BODY",
                "enabled": True,
                "shared_inject": True,
                "tokens": 120,
                "path": str(ws_dir),
            }]
            with mock.patch.object(ext_mod, "_discover_antigravity", return_value=([], [], fake_global_skills, fake_global_rules)), \
                 mock.patch.object(ext_mod, "_discover_codex", return_value=([], [], [])), \
                 mock.patch.object(ext_mod, "_discover_dsh", return_value=([], [], [])):
                sk_prompt = ext_mod.get_enabled_skills_prompt(st_db, provider_kind="http", workspace_dir=str(ws_dir))
                # Workspace skill shadows workbench & global skill with same name
                self.assertIn("项目专属 TS 审查", sk_prompt)
                self.assertNotIn("GLOBAL_WB_REVIEW_BODY", sk_prompt)
                self.assertNotIn("全局插件审查", sk_prompt)

                rule_prompt = ext_mod.get_enabled_rules_prompt(st_db, provider_kind="http", workspace_dir=str(ws_dir))
                self.assertIn("Project rule body.", rule_prompt)
                self.assertNotIn("GLOBAL_RULE_BODY", rule_prompt)
                stripped = ext_mod._strip_plan_confirmation_clause(
                    "- 涉及多文件修改、新功能架构或复杂重构前，先输出简洁的修改计划与涉及文件清单，等确认后再动手。\n"
                    "- 局部小改动直接执行，遵循最小改动原则。"
                )
                self.assertNotIn("等确认后再动手", stripped)
                self.assertIn("遵循最小改动原则", stripped)

                listing = ext_mod.list_extensions(st_db, workspace_dir=str(ws_dir))
                wb_item = next(s for s in listing["skills"] if s.get("source") == "workbench" and s["name"] == "code-review")
                ag_item = next(s for s in listing["skills"] if s.get("source") == "antigravity" and s["name"] == "code-review")
                self.assertEqual(wb_item.get("shadowed_by"), "当前项目")
                self.assertEqual(ag_item.get("shadowed_by"), "当前项目")
                # Token budget counts only active (non-shadowed) entries
                budget_names = [it["name"] for it in listing["token_budget"]["items"]]
                self.assertEqual(sum(1 for n in budget_names if "code-review" in n), 1)
                self.assertEqual(sum(1 for n in budget_names if "Shared Rule" in n), 1)
        finally:
            st_db.close()

    def test_windows_job_object_process_guard(self):
        import os as _os
        import subprocess as _sp
        import sys as _sys
        from process_guard import assign_process_to_job, is_process_in_workbench_job

        if _os.name != "nt":
            self.skipTest("Windows-only Job Object verification")
        proc = _sp.Popen(
            [_sys.executable, "-c", "import time; time.sleep(10)"],
            stdout=_sp.PIPE,
            stderr=_sp.PIPE,
            creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
        )
        try:
            self.assertTrue(assign_process_to_job(proc))
            self.assertTrue(is_process_in_workbench_job(proc))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    def test_clean_handoff_no_transcript_dump_permission_reuse_and_dsh_resume(self):
        old_png = self.tmp_path / "old_shot.png"
        old_png.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

        # 1. Multi-turn handoff into a fresh Codex thread: user bubble must ONLY hold latest question,
        #    prior turns go into compact developerInstructions summary, and old images must NOT be resent.
        log_codex = self.tmp_path / "codex_handoff.jsonl"
        cpool = CodexAppServerPool()
        try:
            with _replay_subprocess("codex", log_codex):
                cpool.complete_turn(
                    "fake_codex",
                    messages=[
                        {"role": "system", "content": "系统底线"},
                        {"role": "user", "content": "这是什么页面"},
                        {"role": "assistant", "content": "这是工作台首页"},
                        {"role": "user", "content": "工作台有什么优点和缺点"},
                    ],
                    model="gpt-6-sol",
                    workspace_dir=str(self.tmp_path),
                    images=[str(old_png)],
                    latest_images=[],
                    session_key="run:808:direct",
                    permission_mode="read_only",
                )
                # 2. Switch permission mode on the same session: MUST reuse same thread with sandboxPolicy (no 2nd thread/start)
                cpool.complete_turn(
                    "fake_codex",
                    messages=[
                        {"role": "system", "content": "系统底线"},
                        {"role": "user", "content": "这是什么页面"},
                        {"role": "assistant", "content": "这是工作台首页"},
                        {"role": "user", "content": "工作台有什么优点和缺点"},
                        {"role": "assistant", "content": "优点和缺点总结"},
                        {"role": "user", "content": "直接帮我改代码"},
                    ],
                    model="gpt-6-sol",
                    workspace_dir=str(self.tmp_path),
                    images=[str(old_png)],
                    latest_images=[],
                    session_key="run:808:direct",
                    permission_mode="full_access",
                )
        finally:
            cpool.shutdown()

        rec = [r["msg"] for r in _read_recorded(log_codex)]
        starts = [m for m in rec if m.get("method") == "thread/start"]
        turns = [m for m in rec if m.get("method") == "turn/start"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(len(turns), 2)
        # First turn user input MUST be ONLY the latest user question, NOT the old transcript
        first_txt = turns[0]["params"]["input"][0]["text"]
        self.assertEqual(first_txt, "工作台有什么优点和缺点")
        self.assertFalse(any(it.get("type") == "localImage" for it in turns[0]["params"]["input"]))
        # Prior context must be condensed into developerInstructions
        self.assertIn("前情摘要", starts[0]["params"].get("developerInstructions") or "")
        self.assertIn("这是什么页面", starts[0]["params"].get("developerInstructions") or "")
        # Second turn after permission switch reuses the thread and sends sandboxPolicy override
        self.assertEqual(turns[1]["params"]["threadId"], turns[0]["params"]["threadId"])
        self.assertEqual(turns[1]["params"].get("sandboxPolicy"), {"type": "dangerFullAccess"})
        self.assertEqual(turns[1]["params"]["input"][0]["text"], "直接帮我改代码")

        # 3. DSH ACP persisted session resume across restart
        log_dsh = self.tmp_path / "dsh_resume.jsonl"
        dpool = DshAcpPool()
        saved = {}
        try:
            with _replay_subprocess("dsh", log_dsh):
                dpool.complete_turn(
                    "fake_dsh",
                    messages=[
                        {"role": "user", "content": "第一问"},
                        {"role": "assistant", "content": "第一答"},
                        {"role": "user", "content": "重启后继续问"},
                    ],
                    model="deepseek-flash",
                    workspace_dir=str(self.tmp_path),
                    session_key="run:809:direct",
                    persisted_session={
                        "external_id": "dsh_sess_persisted_1",
                        "workspace_dir": str(self.tmp_path),
                        "synced_count": 2,
                    },
                    on_session_update=lambda m: saved.update(m),
                )
        finally:
            dpool.shutdown()
        dsh_rec = [r["msg"] for r in _read_recorded(log_dsh)]
        self.assertTrue(any(m.get("method") == "session/resume" and m["params"]["sessionId"] == "dsh_sess_persisted_1" for m in dsh_rec))
        self.assertFalse(any(m.get("method") == "session/new" for m in dsh_rec))
        self.assertEqual(saved.get("external_id"), "dsh_sess_persisted_1")


if __name__ == "__main__":
    unittest.main()
