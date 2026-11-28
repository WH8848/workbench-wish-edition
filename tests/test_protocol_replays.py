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


if __name__ == "__main__":
    unittest.main()
