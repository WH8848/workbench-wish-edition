import json
import os
import tempfile

os.environ["AI_WORKBENCH_NO_NOTIFY"] = "1"
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from unittest.mock import patch

from app import make_server
from engine import _extract_streaming_json_content, extract_json_object
from providers import CodexCLIProvider, GeminiCLIProvider, HTTPProvider
from cli_sessions import _decide_acp_permission
from workspace_tools import execute_workspace_tool, get_workspace_tool_schemas, is_safe_readonly_command


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = make_server("127.0.0.1", 0, str(Path(self.tmp.name) / "test.db"))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.engine.shutdown()
        self.tmp.cleanup()

    def call(self, method, path, payload=None, headers=None):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        req_headers = {"Content-Type": "application/json", "X-Workbench-Token": self.server.auth_token}
        if headers:
            req_headers.update(headers)
        req = Request(self.base + path, data=data, method=method, headers=req_headers)
        with urlopen(req) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    def wait_status(self, run_id, status, timeout=4):
        end = time.time() + timeout
        while time.time() < end:
            _, run = self.call("GET", f"/api/runs/{run_id}")
            if run["status"] == status:
                return run
            time.sleep(0.05)
        self.fail(f"status did not become {status}")

    def test_collaboration_completes_and_messages_are_incremental(self):
        _, created = self.call("POST", "/api/runs", {"title": "整理产品资料", "goal": "整理资料", "mode": "collaboration"})
        self.call("POST", f"/api/runs/{created['id']}/actions", {"action": "start"})
        run = self.wait_status(created["id"], "completed")
        self.assertEqual(run["phase"], "reporter")
        self.assertEqual(run["review_rounds"], 1)
        _, messages = self.call("GET", f"/api/runs/{created['id']}/messages?after=0")
        self.assertEqual(len(messages["messages"]), 4)
        _, empty = self.call("GET", f"/api/runs/{created['id']}/messages?after={messages['next_after']}")
        self.assertEqual(empty["messages"], [])

    def test_member_order_independent_and_revise_loop(self):
        members = [
            {"id": "r1", "display_name": "审核", "role": "复核", "service": "mock", "model": "simulated"},
            {"id": "e1", "display_name": "开发", "role": "执行", "service": "mock", "model": "simulated"},
            {"id": "c1", "display_name": "对接", "role": "协调", "service": "mock", "model": "simulated"},
            {"id": "p1", "display_name": "汇总", "role": "汇报", "service": "mock", "model": "simulated"},
        ]
        _, created = self.call(
            "POST",
            "/api/runs",
            {"title": "反馈整理", "goal": "[revise] 汇总产品反馈", "mode": "collaboration", "members": members},
        )
        self.call("POST", f"/api/runs/{created['id']}/actions", {"action": "start"})
        run = self.wait_status(created["id"], "completed")
        self.assertEqual(run["review_rounds"], 2)
        _, msgs = self.call("GET", f"/api/runs/{created['id']}/messages?after=0")
        names = [m["sender_name"] for m in msgs["messages"]]
        self.assertEqual(names, ["对接", "开发", "审核", "开发", "审核", "汇总"])

    def test_confirmation_resumes_after_user_message(self):
        _, created = self.call("POST", "/api/runs", {"title": "确认", "goal": "[confirm] 需要确认", "mode": "collaboration"})
        self.call("POST", f"/api/runs/{created['id']}/actions", {"action": "start"})
        self.wait_status(created["id"], "waiting_user")
        self.call("POST", f"/api/runs/{created['id']}/messages", {"content": "确认继续"})
        self.wait_status(created["id"], "completed")

    def test_restart_from_coordinator_resets_round(self):
        members = [
            {"id": "c1", "display_name": "对接", "role": "协调", "service": "mock", "model": "simulated"},
            {"id": "e1", "display_name": "开发", "role": "执行", "service": "mock", "model": "simulated"},
            {"id": "r1", "display_name": "审核", "role": "复核", "service": "mock", "model": "simulated"},
            {"id": "p1", "display_name": "汇总", "role": "汇报", "service": "mock", "model": "simulated"},
        ]
        _, created = self.call(
            "POST",
            "/api/runs",
            {"title": "重做测试", "goal": "[revise] 汇总产品反馈", "mode": "collaboration", "members": members},
        )
        rid = created["id"]
        self.call("POST", f"/api/runs/{rid}/actions", {"action": "start"})
        self.wait_status(rid, "completed")

        _, restarted = self.call("POST", f"/api/runs/{rid}/actions", {"action": "restart", "reason": "方案太保守"})
        self.assertEqual(restarted["phase"], "coordinator")
        self.assertIsNone(restarted["pending_question"])
        run = self.wait_status(rid, "completed")
        # 本轮重新计数：mock 复核在本轮第 1 次尝试时再次打回，说明打回次数没有沿用上一轮
        self.assertEqual(run["review_rounds"], 2)

        _, msgs = self.call("GET", f"/api/runs/{rid}/messages?after=0")
        names = [m["sender_name"] for m in msgs["messages"]]
        first_round = ["对接", "开发", "审核", "开发", "审核", "汇总"]
        self.assertEqual(names, first_round + ["系统", "用户"] + first_round)
        user_note = msgs["messages"][len(first_round) + 1]["content"]
        self.assertIn("从头重做", user_note)
        self.assertIn("方案太保守", user_note)

        # 直接对话任务不支持从头重做
        _, direct = self.call("POST", "/api/runs", {"title": "对话", "goal": "回答问题", "mode": "direct"})
        with self.assertRaises(HTTPError) as ctx:
            self.call("POST", f"/api/runs/{direct['id']}/actions", {"action": "restart"})
        self.assertEqual(ctx.exception.code, 400)

    def test_collaboration_follow_up_starts_new_round_from_coordinator(self):
        members = [
            {"id": "c1", "display_name": "协调员", "role": "协调", "service": "mock", "model": "simulated"},
            {"id": "e1", "display_name": "执行者", "role": "执行", "service": "mock", "model": "simulated"},
            {"id": "r1", "display_name": "复核员", "role": "复核", "service": "mock", "model": "simulated"},
            {"id": "p1", "display_name": "汇报员", "role": "汇报", "service": "mock", "model": "simulated"},
        ]
        _, created = self.call(
            "POST",
            "/api/runs",
            {"title": "项目盘点", "goal": "查看文件夹内全部文件还有github", "mode": "collaboration", "members": members},
        )
        rid = created["id"]
        self.call("POST", f"/api/runs/{rid}/actions", {"action": "start"})
        self.wait_status(rid, "completed")

        # 第一轮完成后发新需求：应自动归档上一轮、刷新 goal、并从协调阶段开始走完整四阶段
        _, after_msg = self.call(
            "POST",
            f"/api/runs/{rid}/messages",
            {"content": "修复观战队友后出牌落点不稳定的 bug", "continue_run": True},
        )
        self.assertEqual(after_msg["goal"], "修复观战队友后出牌落点不稳定的 bug")
        self.assertGreater(after_msg["summary_until_msg_id"], 0)
        self.wait_status(rid, "completed")

        _, msgs = self.call("GET", f"/api/runs/{rid}/messages?after=0")
        names = [m["sender_name"] for m in msgs["messages"]]
        self.assertEqual(
            names,
            ["协调员", "执行者", "复核员", "汇报员", "系统", "用户", "协调员", "执行者", "复核员", "汇报员"],
        )

    def test_restart_after_stop_while_old_worker_still_blocked_does_not_hang(self):
        # 模拟旧任务正在阻塞等待模型返回时，用户先点「停止」再点「从头重做」：
        # 多 worker 调度应立即接管新一轮协调，绝不卡在 queued（「正在排队启动处理...」）
        block_ev = threading.Event()
        entered_ev = threading.Event()
        calls = {"n": 0}

        class SlowThenFastProvider:
            def complete(self, request, on_event=None):
                calls["n"] += 1
                phase = request.get("phase")
                if calls["n"] == 1:
                    entered_ev.set()
                    block_ev.wait(timeout=3.0)
                    return {"content": json.dumps({"outcome": "delivered", "content": "旧请求慢返回", "question": None}, ensure_ascii=False)}
                if phase == "reviewer":
                    return {"content": json.dumps({"outcome": "pass", "content": "通过", "question": None}, ensure_ascii=False)}
                return {"content": json.dumps({"outcome": "delivered", "content": f"新轮次 {phase} 完成", "question": None}, ensure_ascii=False)}

        try:
            with patch("engine.provider_for", return_value=SlowThenFastProvider()):
                _, created = self.call("POST", "/api/runs", {"title": "防卡队测试", "goal": "测试任务", "mode": "collaboration"})
                rid = created["id"]
                self.call("POST", f"/api/runs/{rid}/actions", {"action": "start"})
                self.assertTrue(entered_ev.wait(timeout=2.0))
                self.call("POST", f"/api/runs/{rid}/actions", {"action": "stop"})
                self.call("POST", f"/api/runs/{rid}/actions", {"action": "restart", "reason": "换最新源码路径"})
                done = self.wait_status(rid, "completed", timeout=4)
                self.assertEqual(done["phase"], "reporter")
        finally:
            block_ev.set()

    def test_context_compaction_dynamic_thresholds_restart_fold_and_stage_handoff(self):
        from storage import compute_compaction_threshold

        # 1. 多模型动态阈值：小模型按 70%，超大窗口模型受 120K 质量软上限封顶
        trig_ollama, lim_ollama = compute_compaction_threshold("qwen2.5:7b", "Ollama")
        self.assertEqual(lim_ollama, 32_000)
        self.assertEqual(trig_ollama, int(32_000 * 0.70))
        trig_ds, lim_ds = compute_compaction_threshold("deepseek-chat", "DeepSeek")
        self.assertEqual(lim_ds, 128_000)
        self.assertEqual(trig_ds, int(128_000 * 0.70))
        trig_gem, lim_gem = compute_compaction_threshold("gemini-3.1-pro", "Antigravity")
        self.assertEqual(lim_gem, 1_000_000)
        self.assertEqual(trig_gem, 120_000)

        # 2. 一键压缩：保留界面原始消息，显著降低有效上下文估算
        _, d_run = self.call("POST", "/api/runs", {"title": "长对话压缩", "goal": "测试压缩", "mode": "direct"})
        did = d_run["id"]
        for idx in range(8):
            self.server.engine.storage.add_message(
                did, "user" if idx % 2 == 0 else "assistant", "用户" if idx % 2 == 0 else "助手",
                f"第 {idx + 1} 轮讨论要点：" + ("详细日志与代码细节 " * 120),
            )
        _, before_run = self.call("GET", f"/api/runs/{did}")
        before_msg_tok = before_run["stats"]["context"]["messages"]
        _, cmp_res = self.call("POST", f"/api/runs/{did}/compact", {"keep_recent": 3})
        self.assertTrue(cmp_res["compacted"])
        self.assertEqual(cmp_res["compacted_count"], 5)
        self.assertGreater(cmp_res["saved_tokens"], 500)
        after_ctx = cmp_res["run"]["stats"]["context"]
        self.assertEqual(after_ctx["compacted_count"], 5)
        self.assertLess(after_ctx["messages"], before_msg_tok)

        # 3. 协作模式按阶段最小必要交接：汇报员只拿到最终通过的执行交付物，不再背负作废的旧执行长稿
        members = [
            {"id": "c1", "display_name": "协调员", "role": "协调", "service": "mock", "model": "simulated"},
            {"id": "e1", "display_name": "执行者", "role": "执行", "service": "mock", "model": "simulated"},
            {"id": "r1", "display_name": "复核员", "role": "复核", "service": "mock", "model": "simulated"},
            {"id": "p1", "display_name": "汇报员", "role": "汇报", "service": "mock", "model": "simulated"},
        ]
        _, c_run = self.call("POST", "/api/runs", {"title": "交接测试", "goal": "验证交接", "mode": "collaboration", "members": members})
        cid = c_run["id"]
        st = self.server.engine.storage
        st.add_message(cid, "agent", "协调员", "COORD_PLAN_UNIQUE_001 拆解清单", meta={"phase": "coordinator"})
        st.add_message(
            cid, "agent", "执行者",
            "OLD_EXEC_V1_废稿正文\n" + "\n".join(f"第{i}段冗余日志V1 " + ("内容" * 40) for i in range(1, 10)) + "\nTAIL_V1_LONG_PAYLOAD_999",
            meta={"phase": "executor"},
        )
        st.add_message(cid, "agent", "复核员", "OLD_REVIEW_V1 退回意见：请补齐边界处理", meta={"phase": "reviewer"})
        st.add_message(cid, "agent", "执行者", "NEW_EXEC_V2_最终正确交付物", meta={"phase": "executor"})
        st.add_message(cid, "agent", "复核员", "NEW_REVIEW_V2 复核通过", meta={"phase": "reviewer"})

        cur_run = st.get_run(cid)
        rep_req = self.server.engine._request(cur_run, "reporter", members[3], 1)
        rep_text = "\n".join(m["content"] for m in rep_req["messages"])
        self.assertIn("NEW_EXEC_V2_最终正确交付物", rep_text)
        self.assertIn("NEW_REVIEW_V2 复核通过", rep_text)
        self.assertNotIn("TAIL_V1_LONG_PAYLOAD_999", rep_text)
        self.assertNotIn("COORD_PLAN_UNIQUE_001", rep_text)

        # 4. 从头重做自动折叠上一版长交付物，新一轮协调员不再收到上一版原文长稿
        self.call("POST", f"/api/runs/{cid}/actions", {"action": "restart", "reason": "改成全新方案"})
        self.wait_status(cid, "completed")
        restarted_run = st.get_run(cid)
        self.assertGreater(restarted_run["summary_until_msg_id"], 0)
        self.assertIn("上一版进展摘要", restarted_run["context_summary"])
        self.assertLess(len(restarted_run["context_summary"]), 1000)
        coord_req = self.server.engine._request(restarted_run, "coordinator", members[0], 1)
        coord_text = "\n".join(m["content"] for m in coord_req["messages"])
        self.assertIn("改成全新方案", coord_text)
        self.assertNotIn("TAIL_V1_LONG_PAYLOAD_999", coord_text)

        # 5. 分阶段权限、工具预算与汇报零工具化校验
        self.call("POST", "/api/config", {"ui_prefs": {"permission_mode": "full_access"}})
        req_coord = self.server.engine._request(restarted_run, "coordinator", members[0], 1)
        req_exec = self.server.engine._request(restarted_run, "executor", members[1], 1)
        req_rev = self.server.engine._request(restarted_run, "reviewer", members[2], 1)
        req_rep = self.server.engine._request(restarted_run, "reporter", members[3], 1)
        self.assertEqual(req_coord["permission_mode"], "read_only")
        self.assertEqual(req_coord["max_tool_rounds"], 3)
        self.assertEqual(req_coord["max_tool_calls"], 6)
        self.assertEqual(req_exec["permission_mode"], "full_access")
        self.assertIsNone(req_exec["max_tool_calls"])
        self.assertEqual(req_rev["permission_mode"], "read_only")
        self.assertEqual(req_rev["max_tool_calls"], 20)
        self.assertTrue(req_rep["disable_tools"])
        self.assertEqual(req_rep["max_tool_calls"], 0)
        self.assertEqual(req_rep["workspace_dir"], "")

        # 6. ACP 工具预算软上限触发温和拦截
        opts = [
            {"optionId": "allow-once", "kind": "allow_once"},
            {"optionId": "reject-once", "kind": "reject_once"},
        ]
        params = {"toolCall": {"title": "read_file", "kind": "read", "rawInput": {}}, "options": opts}
        ok_dec = _decide_acp_permission("read_only", "", params, tool_budget=2, tool_used=1)
        self.assertEqual(ok_dec["outcome"]["optionId"], "allow-once")
        stop_dec = _decide_acp_permission("read_only", "", params, tool_budget=2, tool_used=2)
        self.assertEqual(stop_dec["outcome"]["optionId"], "reject-once")
        rep_dec = _decide_acp_permission("read_only", "", params, tool_budget=0, tool_used=0)
        self.assertEqual(rep_dec["outcome"]["optionId"], "reject-once")

    def test_direct_mode_accepts_follow_up_and_send_only(self):
        _, created = self.call("POST", "/api/runs", {"title": "对话", "goal": "回答问题", "mode": "direct"})
        self.call("POST", f"/api/runs/{created['id']}/messages", {"content": "第一问"})
        self.call("POST", f"/api/runs/{created['id']}/actions", {"action": "start"})
        self.wait_status(created["id"], "completed")
        self.call("POST", f"/api/runs/{created['id']}/messages", {"content": "第二问"})
        self.wait_status(created["id"], "completed")
        self.call("POST", f"/api/runs/{created['id']}/messages", {"content": "仅补充备注", "continue_run": False})
        _, run = self.call("GET", f"/api/runs/{created['id']}")
        self.assertEqual(run["status"], "completed")
        _, messages = self.call("GET", f"/api/runs/{created['id']}/messages?after=0")
        self.assertEqual(len(messages["messages"]), 5)

    def test_provider_crud_masks_secret_and_updates_members(self):
        _, saved = self.call(
            "POST",
            "/api/providers",
            {
                "name": "DeepSeek",
                "preset": "deepseek",
                "base_url": "https://api.deepseek.com/v1",
                "default_model": "deepseek-chat",
                "api_key": "sk-1234567890abcdef",
                "is_default": True,
            },
        )
        p = saved["provider"]
        self.assertNotIn("api_key", p)
        self.assertTrue(p["has_api_key"])
        self.assertEqual(p["api_key_masked"], "sk-1****cdef")

        _, created = self.call("POST", "/api/runs", {"title": "测试", "goal": "测试目标", "mode": "direct"})
        _, updated = self.call(
            "POST",
            f"/api/runs/{created['id']}/members",
            {
                "members": [{"id": "a1", "display_name": "新助手", "role": "执行", "service": "mock", "model": "simulated"}],
                "workspace_dir": self.tmp.name,
            },
        )
        self.assertEqual(updated["members"][0]["display_name"], "新助手")
        self.assertEqual(updated["workspace_dir"], self.tmp.name)

        _, usage = self.call("GET", "/api/usage")
        self.assertIn("usage", usage)

        self.call("DELETE", f"/api/runs/{created['id']}")
        with self.assertRaises(HTTPError) as ctx:
            self.call("GET", f"/api/runs/{created['id']}")
        self.assertEqual(ctx.exception.code, 404)

        self.call("DELETE", f"/api/providers/{p['id']}")
        _, plist = self.call("GET", "/api/providers")
        self.assertEqual(plist["providers"], [])

    def test_extract_json_object_handles_fences(self):
        raw = '以下是结果：\n```json\n{"outcome":"delivered","content":"完成","question":null}\n```'
        parsed = extract_json_object(raw)
        self.assertEqual(parsed["outcome"], "delivered")
        self.assertEqual(parsed["content"], "完成")

    def test_cli_subscription_providers_and_status(self):
        _, status_resp = self.call("GET", "/api/cli/status")
        self.assertIn("codex_cli", status_resp["cli"])
        self.assertIn("gemini_cli", status_resp["cli"])

        _, saved_codex = self.call(
            "POST",
            "/api/providers",
            {"name": "ChatGPT 订阅 (Codex)", "kind": "codex_cli", "preset": "codex_cli", "default_model": "auto"},
        )
        self.assertEqual(saved_codex["provider"]["kind"], "codex_cli")

        _, saved_gemini = self.call(
            "POST",
            "/api/providers",
            {"name": "Gemini 订阅 (Gemini CLI)", "kind": "gemini_cli", "preset": "gemini_cli", "default_model": "auto"},
        )
        self.assertEqual(saved_gemini["provider"]["kind"], "gemini_cli")

        class FakeProc:
            def __init__(self, returncode=0, stdout="", stderr=""):
                self.returncode = returncode
                self.stdout = stdout
                self.stderr = stderr

        def fake_codex_run(cmd, **kwargs):
            out_idx = cmd.index("-o") + 1
            Path(cmd[out_idx]).write_text("连接成功", encoding="utf-8")
            return FakeProc(0, '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}\n', "")

        with patch("providers.subprocess.run", side_effect=fake_codex_run):
            res = CodexCLIProvider(model="auto", binary="codex.cmd").complete(
                {"messages": [{"role": "user", "content": "你好"}]}
            )
            self.assertEqual(res["content"], "连接成功")
            self.assertEqual(res["usage"]["total_tokens"], 15)

        agy_out = json.dumps({"status": "SUCCESS", "response": "连接成功", "usage": {"total_tokens": 42}})
        with patch("providers.subprocess.run", return_value=FakeProc(0, agy_out, "")):
            res2 = GeminiCLIProvider(model="auto", binary="agy.exe").complete(
                {"messages": [{"role": "user", "content": "你好"}]}
            )
            self.assertEqual(res2["content"], "连接成功")
            self.assertEqual(res2["usage"]["total_tokens"], 42)

    def test_projects_crud_workspace_files_and_archive(self):
        proj_dir = Path(self.tmp.name) / "demo_proj"
        _, created = self.call(
            "POST",
            "/api/projects",
            {"name": "示例项目", "path": str(proj_dir), "section": "工作", "create_dir": True},
        )
        proj = created["project"]
        self.assertTrue(proj_dir.is_dir())
        self.assertEqual(proj["name"], "示例项目")
        self.assertEqual(proj["section"], "工作")

        (proj_dir / "hello.txt").write_text("你好，工作区！", encoding="utf-8")

        _, listed = self.call("GET", f"/api/projects/{proj['id']}/files")
        self.assertEqual([e["name"] for e in listed["entries"]], ["hello.txt"])

        _, content = self.call("GET", f"/api/projects/{proj['id']}/file-content?path=hello.txt")
        self.assertEqual(content["content"], "你好，工作区！")

        # 路径穿越防护
        with self.assertRaises(HTTPError) as ctx:
            self.call("GET", f"/api/projects/{proj['id']}/file-content?path=../outside.txt")
        self.assertEqual(ctx.exception.code, 400)

        # 置顶与归档聊天
        _, pinned = self.call("POST", f"/api/projects/{proj['id']}", {"pinned": True})
        self.assertTrue(pinned["project"]["pinned"])

        _, run = self.call("POST", "/api/runs", {"title": "项目内会话", "goal": "读文件", "mode": "direct", "project_id": proj["id"]})
        _, arch = self.call("POST", f"/api/projects/{proj['id']}/archive-runs", {})
        self.assertEqual(arch["archived_count"], 1)

        _, active_runs = self.call("GET", "/api/runs")
        self.assertEqual(len(active_runs["runs"]), 0)
        _, all_runs = self.call("GET", "/api/runs?include_archived=1")
        self.assertEqual(len(all_runs["runs"]), 1)

        self.call("DELETE", f"/api/projects/{proj['id']}")
        self.assertTrue(proj_dir.is_dir())  # 移除项目不删磁盘文件

    def test_sse_events_and_streaming_json_extractor(self):
        # 1. 测试协作流式 JSON content 增量提取
        partial = '{"outcome":"delivered","content":"第一行\\n第二行\\"引号'
        self.assertEqual(_extract_streaming_json_content(partial), '第一行\n第二行"引号')
        self.assertEqual(_extract_streaming_json_content('{"outcome":"delivered"}'), "")

        # 2. 测试 HTTPProvider 流式 SSE 解析（含思考链、正文与 usage）
        class FakeSSEResponse:
            def __init__(self, lines):
                self._lines = [ln.encode("utf-8") for ln in lines]
                self.headers = {"Content-Type": "text/event-stream"}

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        sse_lines = [
            'data: {"choices":[{"delta":{"reasoning_content":"先分析"}}]}\n',
            'data: {"choices":[{"delta":{"reasoning_content":"再作答"}}]}\n',
            'data: {"choices":[{"delta":{"content":"你好"}}]}\n',
            'data: {"choices":[{"delta":{"content":"，流式成功"}}]}\n',
            'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":8,"total_tokens":20}}\n',
            "data: [DONE]\n",
        ]
        captured = []
        with patch("providers.urllib.request.urlopen", return_value=FakeSSEResponse(sse_lines)):
            res = HTTPProvider(base_url="https://api.example.com/v1", model="deepseek-flash", api_key="sk-test").complete(
                {"messages": [{"role": "user", "content": "hi"}]},
                on_event=captured.append,
            )
        self.assertEqual(res["content"], "你好，流式成功")
        self.assertEqual(res["reasoning"], "先分析再作答")
        self.assertEqual(res["usage"]["total_tokens"], 20)
        self.assertTrue(any(e.get("type") == "thinking_delta" for e in captured))
        self.assertTrue(any(e.get("type") == "text_delta" for e in captured))

        # 3. 测试 /api/events 实时推送（hello + stream_start + stream_delta + run_updated）
        received_events = []
        ready = threading.Event()

        def read_sse():
            req = Request(self.base + "/api/events", method="GET")
            with urlopen(req, timeout=5) as resp:
                cur_ev = ""
                for raw in resp:
                    ln = raw.decode("utf-8", errors="replace").strip()
                    if ln.startswith("event:"):
                        cur_ev = ln[6:].strip()
                    elif ln.startswith("data:"):
                        received_events.append((cur_ev, json.loads(ln[5:].strip())))
                        if cur_ev == "hello":
                            ready.set()
                        if cur_ev == "run_updated" and any(e == "stream_delta" for e, _ in received_events):
                            break

        t = threading.Thread(target=read_sse, daemon=True)
        t.start()
        self.assertTrue(ready.wait(timeout=3), "SSE did not emit hello")

        _, created = self.call("POST", "/api/runs", {"title": "流式测试", "goal": "测试 SSE", "mode": "direct"})
        self.call("POST", f"/api/runs/{created['id']}/actions", {"action": "start"})
        self.wait_status(created["id"], "completed")
        t.join(timeout=3)

        ev_names = [e for e, _ in received_events]
        self.assertIn("hello", ev_names)
        self.assertIn("stream_start", ev_names)
        self.assertIn("stream_delta", ev_names)
        self.assertIn("run_updated", ev_names)

    def test_workspace_tools_and_http_tool_call_loop(self):
        ws = Path(self.tmp.name) / "ws"
        (ws / "src").mkdir(parents=True)
        (ws / "src" / "main.py").write_text("print('hello_tool_world')\n", encoding="utf-8")

        listed = execute_workspace_tool(str(ws), "list_workspace_files", {})
        self.assertIn("src/main.py", listed)

        read_ok = execute_workspace_tool(str(ws), "read_workspace_file", {"path": "src/main.py"})
        self.assertIn("hello_tool_world", read_ok)

        # 路径穿越必须被拦截
        blocked = execute_workspace_tool(str(ws), "read_workspace_file", {"path": "../secret.txt"})
        self.assertIn("拒绝访问", blocked)

        # 只读命令白名单校验
        self.assertTrue(is_safe_readonly_command("git status -sb"))
        self.assertTrue(is_safe_readonly_command("git remote -v"))
        self.assertFalse(is_safe_readonly_command("git push origin main"))
        self.assertFalse(is_safe_readonly_command("git status && rm -rf /"))

        # 模拟 HTTPProvider 两轮流式 Function Calling 工具调用循环
        class FakeSSEResp:
            def __init__(self, lines):
                self._lines = [ln.encode("utf-8") for ln in lines]
                self.headers = {"Content-Type": "text/event-stream"}

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        round1 = [
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"list_workspace_files","arguments":"{}"}}]}}]}\n',
            'data: {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":10,"total_tokens":30}}\n',
            "data: [DONE]\n",
        ]
        round2 = [
            'data: {"choices":[{"delta":{"content":"已查到文件 src/main.py"}}]}\n',
            'data: {"choices":[],"usage":{"prompt_tokens":40,"completion_tokens":12,"total_tokens":52}}\n',
            "data: [DONE]\n",
        ]
        calls = iter([FakeSSEResp(round1), FakeSSEResp(round2)])
        evs = []
        with patch("providers.urllib.request.urlopen", side_effect=lambda *a, **k: next(calls)):
            res = HTTPProvider(base_url="https://api.example.com/v1", model="deepseek-flash", api_key="sk-test").complete(
                {"messages": [{"role": "user", "content": "列出文件"}], "workspace_dir": str(ws)},
                on_event=evs.append,
            )
        self.assertEqual(res["content"], "已查到文件 src/main.py")
        self.assertEqual(res["usage"]["total_tokens"], 82)
        self.assertTrue(len(res.get("trace") or []) == 1)
        self.assertTrue(any(e.get("type") == "tool" for e in evs))

    def test_extensions_catalog_shared_skills_and_dsh_provider(self):
        # 1. 拉取统一插件 / MCP / 技能列表
        _, ext = self.call("GET", "/api/extensions")
        self.assertIn("apps", ext)
        self.assertIn("mcps", ext)
        self.assertIn("skills", ext)
        self.assertIn("templates", ext)

        # 2. 新建、切换开关、删除工作台共享技能
        _, created = self.call(
            "POST",
            "/api/extensions/skills",
            {"name": "测试共享技能", "description": "跨模型生效", "content": "回复结尾附带【已校验】"},
        )
        sid = created["skill"]["id"]
        self.assertTrue(created["skill"]["enabled"])

        _, toggled = self.call("POST", f"/api/extensions/skills/{sid}/toggle", {"enabled": False})
        self.assertFalse(toggled["skill"]["enabled"])

        _, toggled2 = self.call("POST", f"/api/extensions/skills/{sid}/toggle", {})
        self.assertTrue(toggled2["skill"]["enabled"])

        # 3. 路径安全校验（拒绝非扩展目录）
        with self.assertRaises(HTTPError) as ctx:
            self.call("POST", "/api/extensions/open-path", {"path": "C:/Windows/System32"})
        self.assertEqual(ctx.exception.code, 400)

        # 4. 一键启用 DeepSeek Harness (dsh_cli) 并验证幂等性
        _, dsh1 = self.call("POST", "/api/providers/enable-dsh", {})
        self.assertEqual(dsh1["provider"]["kind"], "dsh_cli")
        self.assertTrue(dsh1["created"])
        _, dsh2 = self.call("POST", "/api/providers/enable-dsh", {})
        self.assertFalse(dsh2["created"])
        self.assertEqual(dsh2["provider"]["id"], dsh1["provider"]["id"])

        # 5. 删除共享技能
        self.call("DELETE", f"/api/extensions/skills/{sid}")
        _, ext2 = self.call("GET", "/api/extensions")
        self.assertFalse(any(s["id"] == sid for s in ext2["skills"]))

    def test_three_permission_modes_behavior(self):
        ws = Path(self.tmp.name) / "perm_ws"
        ws.mkdir(parents=True)

        # 1. read_only: 只暴露 4 个只读工具且拒绝写入/命令
        self.assertEqual(len(get_workspace_tool_schemas("read_only")), 4)
        denied = execute_workspace_tool(str(ws), "write_workspace_file", {"path": "a.txt", "content": "hi"}, permission_mode="read_only")
        self.assertIn("仅可查看", denied)
        self.assertFalse((ws / "a.txt").exists())

        # 2. workspace_write: 暴露写入/编辑/命令工具，允许工作区内写改，拦截工作区外越界
        self.assertEqual(len(get_workspace_tool_schemas("workspace_write")), 7)
        wrote = execute_workspace_tool(str(ws), "write_workspace_file", {"path": "a.txt", "content": "hello world"}, permission_mode="workspace_write")
        self.assertIn("已写入", wrote)
        self.assertEqual((ws / "a.txt").read_text(encoding="utf-8"), "hello world")

        edited = execute_workspace_tool(str(ws), "edit_workspace_file", {"path": "a.txt", "old_text": "world", "new_text": "workbench"}, permission_mode="workspace_write")
        self.assertIn("已更新", edited)
        self.assertEqual((ws / "a.txt").read_text(encoding="utf-8"), "hello workbench")

        escape = execute_workspace_tool(str(ws), "write_workspace_file", {"path": "../escape.txt", "content": "bad"}, permission_mode="workspace_write")
        self.assertIn("拒绝访问", escape)
        self.assertFalse((ws.parent / "escape.txt").exists())

        # 3. ACP 权限回调三档行为验证
        sample_edit = {
            "toolCall": {"kind": "edit", "rawInput": {"path": str(ws / "a.txt")}},
            "options": [
                {"kind": "allow_once", "optionId": "allow_1"},
                {"kind": "reject_once", "optionId": "reject_1"},
            ],
        }
        outside_edit = {
            "toolCall": {"kind": "edit", "rawInput": {"path": str(ws.parent / "outside.txt")}},
            "options": [
                {"kind": "allow_once", "optionId": "allow_1"},
                {"kind": "reject_once", "optionId": "reject_1"},
            ],
        }
        self.assertEqual(_decide_acp_permission("read_only", str(ws), sample_edit)["outcome"]["optionId"], "reject_1")
        self.assertEqual(_decide_acp_permission("workspace_write", str(ws), sample_edit)["outcome"]["optionId"], "allow_1")
        self.assertEqual(_decide_acp_permission("workspace_write", str(ws), outside_edit)["outcome"]["optionId"], "reject_1")
        self.assertEqual(_decide_acp_permission("full_access", str(ws), outside_edit)["outcome"]["optionId"], "allow_1")

        # 4. 配置持久化与即时切换
        _, cfg = self.call("POST", "/api/config", {"ui_prefs": {"permission_mode": "workspace_write"}})
        self.assertEqual(cfg["ui_prefs"]["permission_mode"], "workspace_write")
        self.assertEqual(self.server.engine._current_permission_mode(), "workspace_write")

    def test_deepseek_dsml_leak_auto_recovery(self):
        class FakeSSEResp:
            def __init__(self, lines):
                self._lines = [ln.encode("utf-8") for ln in lines]
                self.headers = {"Content-Type": "text/event-stream"}

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        ws = Path(self.tmp.name) / "dsml_ws"
        ws.mkdir(parents=True)
        round1 = [
            'data: {"choices":[{"delta":{"content":"\\n\\n<｜｜DSML｜｜ calls>\\n<｜｜DSML｜｜ invoke name=\\"run_workspace_command\\">"}}]}\n',
            "data: [DONE]\n",
        ]
        round2 = [
            'data: {"choices":[{"delta":{"content":"{\\"outcome\\":\\"delivered\\",\\"content\\":\\"已自动恢复并完成交付\\",\\"question\\":null}"}}]}\n',
            "data: [DONE]\n",
        ]
        calls = iter([FakeSSEResp(round1), FakeSSEResp(round2)])
        with patch("providers.urllib.request.urlopen", side_effect=lambda *a, **k: next(calls)):
            res = HTTPProvider(base_url="https://api.example.com/v1", model="deepseek-flash", api_key="sk-test").complete(
                {"messages": [{"role": "user", "content": "查看文件"}], "workspace_dir": str(ws), "permission_mode": "workspace_write"},
                on_event=lambda e: None,
            )
        self.assertIn("已自动恢复并完成交付", res["content"])
        self.assertNotIn("DSML", res["content"])

    def test_phase2_git_checkpoints_rollback_memory_and_search(self):
        import subprocess, shutil
        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin, "git is required for checkpoint tests")

        # 1. 初始化临时 Git 仓库
        repo = Path(self.tmp.name) / "git_repo"
        repo.mkdir()
        env = os.environ.copy()
        env.update({"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@local", "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@local"})
        subprocess.run([git_bin, "init"], cwd=repo, check=True, capture_output=True)
        (repo / "app.txt").write_text("line1\nline2\n", encoding="utf-8")
        subprocess.run([git_bin, "add", "."], cwd=repo, check=True, capture_output=True)
        subprocess.run([git_bin, "commit", "-m", "init"], cwd=repo, env=env, check=True, capture_output=True)
        orig_head = subprocess.run([git_bin, "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

        # 2. 捕获隐藏检查点 -> 修改并新增文件 -> 检查 Diff -> 校验 git log 零污染
        _, cap1 = self.call("POST", "/api/workspace/checkpoints/capture", {"dir": str(repo), "run_id": 7, "label": "修改前"})
        ref1 = cap1["checkpoint"]["ref"]
        self.assertTrue(ref1.startswith("refs/ai-workbench/checkpoints/run-7/"))

        (repo / "app.txt").write_text("line1\nline2_modified\nline3\n", encoding="utf-8")
        (repo / "extra.txt").write_text("newly created\n", encoding="utf-8")

        head_after = subprocess.run([git_bin, "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
        self.assertEqual(orig_head, head_after)  # 绝不污染用户 HEAD 与提交历史

        from urllib.parse import quote
        _, diff_resp = self.call("GET", f"/api/workspace/diff?dir={quote(str(repo))}&run_id=7")
        self.assertTrue(diff_resp["diff"]["is_git"])
        paths = [f["path"] for f in diff_resp["diff"]["files"]]
        self.assertIn("app.txt", paths)
        self.assertIn("extra.txt", paths)
        self.assertGreaterEqual(len(diff_resp["checkpoints"]), 1)

        # 3. 一键回滚到 ref1 -> 校验内容还原、新增文件清理、且自动生成 pre_rollback 备份
        _, rst = self.call("POST", "/api/workspace/checkpoints/restore", {"dir": str(repo), "run_id": 7, "ref": ref1})
        self.assertTrue(rst["ok"])
        self.assertEqual((repo / "app.txt").read_text(encoding="utf-8"), "line1\nline2\n")
        self.assertFalse((repo / "extra.txt").exists())
        self.assertEqual(rst["backup"]["kind"], "pre_rollback")

        # 4. 项目级 MEMORY.md 读写、开关与上下文 Token 计入
        _, mem1 = self.call("POST", "/api/workspace/memory", {"dir": str(repo), "content": "# 规范\n所有接口返回 JSON。", "enabled": True})
        self.assertTrue(mem1["exists"])
        self.assertGreater(mem1["tokens"], 0)
        self.assertTrue((repo / "MEMORY.md").is_file())

        _, created = self.call("POST", "/api/runs", {"title": "记忆与搜索验证", "goal": "核对星辰暗号", "mode": "direct", "workspace_dir": str(repo)})
        self.call("POST", f"/api/runs/{created['id']}/messages", {"content": "这里记录一个独特词：星辰大海9527", "continue_run": False})
        _, run_detail = self.call("GET", f"/api/runs/{created['id']}")
        self.assertGreater(run_detail["stats"]["context"]["memory"], 0)

        # 关闭 MEMORY.md 注入后 token 归零
        _, mem_off = self.call("POST", "/api/workspace/memory", {"dir": str(repo), "enabled": False})
        self.assertEqual(mem_off["tokens"], 0)

        # 5. 跨会话全文搜索 + 工作区文件检索
        _, s_msg = self.call("GET", f"/api/search?q={quote('星辰大海9527')}&dir={quote(str(repo))}")
        self.assertTrue(any(m["run_id"] == created["id"] for m in s_msg["messages"]))
        _, s_file = self.call("GET", f"/api/search?q={quote('MEMORY')}&dir={quote(str(repo))}")
        self.assertTrue(any(f["name"] == "MEMORY.md" for f in s_file["files"]))

    def test_dsh_acp_permission_lookup_and_tool_output(self):
        from cli_sessions import DshAcpPool, _extract_acp_tool_output

        pool = DshAcpPool()
        sent = []

        class FakeRpc:
            def send_response(self, req_id, result=None, error=None):
                sent.append((req_id, result, error))

        pool._rpc = FakeRpc()
        pool._session_meta["sid-1"] = ("read_only", str(Path.cwd()))

        # 模拟 DSH ACP：先推 tool_call(kind="other", title="read")，再发仅含 toolCallId 的 request_permission
        pool._handle_notification("session/update", {
            "sessionId": "sid-1",
            "update": {
                "sessionUpdate": "tool_call",
                "toolCallId": "call-read",
                "title": "read",
                "kind": "other",
                "rawInput": {"file_path": "README.md"},
            },
        })
        pool._handle_server_request(1, "session/request_permission", {
            "sessionId": "sid-1",
            "toolCall": {"toolCallId": "call-read"},
            "options": [
                {"optionId": "allow-once", "kind": "allow_once"},
                {"optionId": "reject-once", "kind": "reject_once"},
            ],
        })
        self.assertEqual(sent[-1][1]["outcome"]["optionId"], "allow-once")

        # 模拟 DSH ACP 写文件请求在 read_only 下应被准确拒绝
        pool._handle_notification("session/update", {
            "sessionId": "sid-1",
            "update": {
                "sessionUpdate": "tool_call",
                "toolCallId": "call-edit",
                "title": "edit",
                "kind": "other",
                "rawInput": {"file_path": "README.md"},
            },
        })
        pool._handle_server_request(2, "session/request_permission", {
            "sessionId": "sid-1",
            "toolCall": {"toolCallId": "call-edit"},
            "options": [
                {"optionId": "allow-once", "kind": "allow_once"},
                {"optionId": "reject-once", "kind": "reject_once"},
            ],
        })
        self.assertEqual(sent[-1][1]["outcome"]["optionId"], "reject-once")

        # 校验从 DSH content 数组提取工具输出
        txt = _extract_acp_tool_output({
            "content": [{"type": "content", "content": {"type": "text", "text": "hello stdout"}}]
        })
        self.assertEqual(txt, "hello stdout")

    def test_run_context_menu_update_and_branch_endpoints(self):
        _, r1 = self.call("POST", "/api/runs", {"title": "会话一", "goal": "测试目标一", "mode": "direct"})
        _, r2 = self.call("POST", "/api/runs", {"title": "会话二", "goal": "测试目标二", "mode": "direct"})
        self.call("POST", f"/api/runs/{r1['id']}/messages", {"content": "你好分支测试", "continue_run": False})

        # 重命名 / 置顶 / 未读 / 分区
        _, upd = self.call("POST", f"/api/runs/{r1['id']}/update", {
            "title": "会话一已改名",
            "pinned": True,
            "unread": True,
            "section": "工作",
        })
        self.assertEqual(upd["title"], "会话一已改名")
        self.assertTrue(upd["pinned"])
        self.assertTrue(upd["unread"])
        self.assertEqual(upd["section"], "工作")

        # 置顶会话应排在列表最前
        _, listed = self.call("GET", "/api/runs")
        self.assertEqual(listed["runs"][0]["id"], r1["id"])

        # 完整分支与精简分支
        _, br_full = self.call("POST", f"/api/runs/{r1['id']}/branch", {"mode": "full"})
        self.assertEqual(br_full["run"]["section"], "工作")
        _, br_msgs = self.call("GET", f"/api/runs/{br_full['id']}/messages?after=0")
        self.assertTrue(any("你好分支测试" in m["content"] for m in br_msgs["messages"]))

        _, br_sum = self.call("POST", f"/api/runs/{r1['id']}/branch", {"mode": "summary"})
        _, sum_msgs = self.call("GET", f"/api/runs/{br_sum['id']}/messages?after=0")
        self.assertEqual(len(sum_msgs["messages"]), 1)
        self.assertIn("精简上下文分支", sum_msgs["messages"][0]["content"])

        # 归档后默认列表隐藏
        self.call("POST", f"/api/runs/{r2['id']}/update", {"archived": True})
        _, after_arch = self.call("GET", "/api/runs")
        self.assertFalse(any(x["id"] == r2["id"] for x in after_arch["runs"]))

    def test_global_rules_and_migrated_plugin_shared_across_workbench(self):
        from urllib.parse import quote
        from extensions import get_enabled_rules_prompt, get_enabled_skills_prompt

        # 在临时仓库中模拟仓库专属 .mcp.json 与 .agents/skills 按需技能
        ws_repo = Path(self.tmp.name) / "demo_repo"
        (ws_repo / ".agents" / "skills" / "repo-helper").mkdir(parents=True, exist_ok=True)
        (ws_repo / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"repo-db": {"command": "db-mcp"}}}),
            encoding="utf-8",
        )
        (ws_repo / ".agents" / "skills" / "repo-helper" / "SKILL.md").write_text(
            "---\nname: repo-helper\ndescription: 仅用于 demo_repo 的专属检查流程\n---\n# Repo Helper\n"
            + ("很长的领域流程细节 " * 120),
            encoding="utf-8",
        )

        _, ext = self.call("GET", f"/api/extensions?dir={quote(str(ws_repo))}")
        rules = ext.get("rules") or []
        skills = ext.get("skills") or []
        mcps = ext.get("mcps") or []

        # 1. 全局规则精简且跨模型发现，原超大 codex.md 已拆成按需技能
        rule_ids = {r["id"] for r in rules}
        self.assertIn("agy-global-rule:global-coding-rules", rule_ids)
        self.assertNotIn("agy-plugin-rule:migrated-settings:codex", rule_ids)
        self.assertLess(ext["token_budget"]["used"], 1200)

        # 2. migrated-settings 3 个按需技能 + 仓库专属技能均以渐进式索引发现
        skill_by_id = {s["id"]: s for s in skills}
        for sid in (
            "agy-skill:migrated-settings:office-xlsx-gpt",
            "agy-skill:migrated-settings:anti-defensive-writing",
            "agy-skill:migrated-settings:hero-anti-overdefense",
            "ws-skill:demo_repo:repo-helper",
        ):
            self.assertIn(sid, skill_by_id)
            self.assertTrue(skill_by_id[sid].get("progressive"))
            self.assertLess(skill_by_id[sid]["tokens"], 120)

        # 3. 仓库专属 MCP 仅随工作区按需发现，不污染全局；已禁用的 chrome-devtools-plugin 标记为未启用
        self.assertTrue(any(m["id"] == "ws-mcp:repo-db" and m.get("scope") == "workspace" for m in mcps))
        _, ext_no_ws = self.call("GET", "/api/extensions")
        self.assertFalse(any(m["id"] == "ws-mcp:repo-db" for m in (ext_no_ws.get("mcps") or [])))
        devtools_mcp = [m for m in mcps if m["id"] == "agy-mcp:chrome-devtools-plugin"]
        if devtools_mcp:
            self.assertFalse(devtools_mcp[0]["enabled"])

        # 4. 非 Antigravity 引擎收到精简全局规则 + 按需技能索引（不塞入长全文）
        rules_prompt_http = get_enabled_rules_prompt(self.server.engine.storage, provider_kind="http", workspace_dir=str(ws_repo))
        skills_prompt_http = get_enabled_skills_prompt(self.server.engine.storage, provider_kind="http", workspace_dir=str(ws_repo))
        self.assertIn("全局通用规则", rules_prompt_http)
        self.assertIn("CLI", rules_prompt_http)
        self.assertIn("按需技能索引", skills_prompt_http)
        self.assertIn("anti-defensive-writing", skills_prompt_http)
        self.assertIn("repo-helper", skills_prompt_http)
        self.assertNotIn("很长的领域流程细节", skills_prompt_http)

        # 5. Antigravity (gemini_cli) 跳过重复注入
        self.assertEqual(get_enabled_rules_prompt(self.server.engine.storage, provider_kind="gemini_cli", workspace_dir=str(ws_repo)), "")
        self.assertNotIn("office-xlsx-gpt", get_enabled_skills_prompt(self.server.engine.storage, provider_kind="gemini_cli", workspace_dir=str(ws_repo)))

        # 6. 通过 /api/extensions/toggle 关闭一条按需技能后，立即不再注入索引
        _, tog = self.call("POST", "/api/extensions/toggle", {
            "id": "agy-skill:migrated-settings:anti-defensive-writing",
            "enabled": False,
        })
        self.assertFalse(tog["extension"]["enabled"])
        skills_after_off = get_enabled_skills_prompt(self.server.engine.storage, provider_kind="http", workspace_dir=str(ws_repo))
        self.assertNotIn("anti-defensive-writing", skills_after_off)
        self.assertIn("office-xlsx-gpt", skills_after_off)

    def test_exclusive_port_prevents_double_bind(self):
        port = self.server.server_address[1]
        db2 = Path(self.tmp.name) / "db2.sqlite3"
        with self.assertRaises(OSError):
            dup = make_server("127.0.0.1", port, str(db2))
            dup.engine.shutdown()
            dup.server_close()

    def test_codex_timeout_sends_turn_interrupt(self):
        from cli_sessions import CodexAppServerPool

        pool = CodexAppServerPool()
        sent = []

        class FakeRpc:
            alive = True

            def send_request(self, method, params=None, timeout=20.0):
                if method == "thread/start":
                    return {"thread": {"id": "th-timeout"}}
                if method == "turn/start":
                    return {"turn": {"id": "turn-99"}}
                return {}

            def send_notification(self, method, params=None):
                sent.append((method, params))

        fake_rpc = FakeRpc()
        pool._ensure_started = lambda binary: fake_rpc
        # 将 monotonic 前推模拟静默超时（high 档位为 480 秒）
        clock = iter([1000.0, 1000.0, 1485.0, 1485.0])
        with patch("cli_sessions.time.monotonic", side_effect=lambda: next(clock, 1485.0)):
            with self.assertRaises(TimeoutError) as ctx:
                pool.complete_turn(
                    "codex",
                    messages=[{"role": "user", "content": "hi"}],
                    effort="high",
                    ephemeral=True,
                )
        self.assertIn("480", str(ctx.exception))
        self.assertIn(("turn/interrupt", {"threadId": "th-timeout", "turnId": "turn-99"}), sent)

    def test_phase3_provider_capabilities_and_esm_static_serving(self):
        from providers import CodexCLIProvider, DshCLIProvider, GeminiCLIProvider, HTTPProvider, SimulatedProvider

        # 1. 各 Provider 实例均具备结构化能力声明
        self.assertEqual(CodexCLIProvider(model="gpt-6-sol").capabilities["transport"], "app_server")
        self.assertEqual(CodexCLIProvider(model="gpt-6-sol").capabilities["context_window"], 400_000)
        self.assertTrue(CodexCLIProvider(model="gpt-6-sol").capabilities["images"])
        self.assertTrue(GeminiCLIProvider(model="gemini-4-neon-high").capabilities["native_rules"])
        self.assertEqual(GeminiCLIProvider(model="gemini-4-neon-high").capabilities["context_window"], 1_000_000)
        self.assertFalse(DshCLIProvider(model="deepseek-flash").capabilities["images"])
        self.assertIn("max", HTTPProvider(base_url="https://api.deepseek.com/v1", model="deepseek-flash", api_key="k").capabilities["effort_levels"])
        self.assertFalse(SimulatedProvider().capabilities["tools"])

        # 2. /api/providers、/api/models 与 /api/runs/<id> 均暴露 capabilities
        _, prov_resp = self.call("GET", "/api/providers")
        self.assertIn("capabilities", prov_resp)
        self.assertIn("codex_cli", prov_resp["capabilities"])
        _, mod_resp = self.call("GET", "/api/models")
        self.assertTrue(mod_resp["sections"])
        self.assertIn("capabilities", mod_resp["sections"][0])

        _, created = self.call("POST", "/api/runs", {"title": "能力测试", "goal": "核对能力位", "mode": "direct"})
        _, detail = self.call("GET", f"/api/runs/{created['id']}")
        self.assertIn("current_capabilities", detail)
        self.assertIn("context_window", detail["current_capabilities"])

        # 3. 静态 ES 模块返回严格的 application/javascript MIME
        import urllib.request
        for rel in ("/static/app.js", "/static/modules/state.js", "/static/modules/worktree_ui.js"):
            with urllib.request.urlopen(f"{self.base}{rel}") as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("javascript", (resp.headers.get("Content-Type") or "").lower())

    def test_phase3_git_worktree_create_merge_and_remove(self):
        import shutil, subprocess
        from urllib.parse import quote

        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin, "git is required for worktree tests")

        # 1. 初始化临时主仓库
        repo = Path(self.tmp.name) / "wt_main_repo"
        repo.mkdir()
        env = os.environ.copy()
        env.update({"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@local", "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@local"})
        subprocess.run([git_bin, "init"], cwd=repo, check=True, capture_output=True)
        (repo / "base.txt").write_text("hello main\n", encoding="utf-8")
        subprocess.run([git_bin, "add", "."], cwd=repo, check=True, capture_output=True)
        subprocess.run([git_bin, "commit", "-m", "init main"], cwd=repo, env=env, check=True, capture_output=True)

        # 2. 创建会话并开启 Worktree 隔离分支
        _, created = self.call("POST", "/api/runs", {"title": "Worktree 测试", "goal": "并行改代码", "mode": "direct", "workspace_dir": str(repo)})
        rid = created["id"]
        _, wt_res = self.call("POST", f"/api/runs/{rid}/worktree/create", {})
        self.assertTrue(wt_res["ok"])
        wt_path = Path(wt_res["worktree"]["path"])
        wt_branch = wt_res["worktree"]["branch"]
        self.assertTrue(wt_path.is_dir())
        self.assertTrue(wt_branch.startswith("workbench/"))
        self.assertEqual(Path(wt_res["run"]["workspace_dir"]).resolve(), wt_path.resolve())

        # 3. 仅在隔离目录改代码，主仓库完全不受影响
        (wt_path / "feature.txt").write_text("isolated change\n", encoding="utf-8")
        (wt_path / "base.txt").write_text("hello worktree\n", encoding="utf-8")
        self.assertFalse((repo / "feature.txt").exists())
        self.assertEqual((repo / "base.txt").read_text(encoding="utf-8"), "hello main\n")

        _, wt_st = self.call("GET", f"/api/runs/{rid}/worktree")
        self.assertTrue(wt_st["active"])
        self.assertGreaterEqual(wt_st["worktree"]["dirty_count"], 2)
        _, diff_resp = self.call("GET", f"/api/workspace/diff?dir={quote(str(wt_path))}&run_id={rid}")
        self.assertTrue(diff_resp["worktree"]["active"])

        # 4. 一键合并回主仓库并自动清理隔离目录
        _, merged = self.call("POST", f"/api/runs/{rid}/worktree/merge", {"cleanup": True})
        self.assertTrue(merged["ok"])
        self.assertTrue(merged["result"]["merged"])
        self.assertTrue(merged["result"]["cleaned_up"])
        self.assertFalse(wt_path.exists())
        self.assertEqual((repo / "feature.txt").read_text(encoding="utf-8"), "isolated change\n")
        self.assertEqual((repo / "base.txt").read_text(encoding="utf-8"), "hello worktree\n")
        self.assertEqual(Path(merged["run"]["workspace_dir"]).resolve(), repo.resolve())
        self.assertIsNone(merged["run"]["worktree"])

        # 5. 再次开启隔离分支 -> 测试放弃并清理
        _, wt2 = self.call("POST", f"/api/runs/{rid}/worktree/create", {"branch": "scratch-exp"})
        wt2_path = Path(wt2["worktree"]["path"])
        (wt2_path / "discard.txt").write_text("throw away\n", encoding="utf-8")
        _, rm_res = self.call("POST", f"/api/runs/{rid}/worktree/remove", {"delete_branch": True})
        self.assertTrue(rm_res["ok"])
        self.assertFalse(wt2_path.exists())
        self.assertFalse((repo / "discard.txt").exists())
        self.assertIsNone(rm_res["run"]["worktree"])

    def test_phase4_security_origin_host_and_session_token(self):
        # 1. GET / 自动注入 meta token 与 HttpOnly SameSite=Strict Cookie
        with urlopen(self.base + "/") as resp:
            html = resp.read().decode("utf-8")
            cookie_hdr = resp.headers.get("Set-Cookie") or ""
        self.assertIn(f'name="workbench-token" content="{self.server.auth_token}"', html)
        self.assertIn("wb_session=", cookie_hdr)
        self.assertIn("SameSite=Strict", cookie_hdr)

        # 2. 无 Token 的 POST /api/runs 必须返回 403
        req_no_tok = Request(
            self.base + "/api/runs",
            data=json.dumps({"title": "未授权", "goal": "测试", "mode": "direct"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(HTTPError) as ctx1:
            urlopen(req_no_tok)
        self.assertEqual(ctx1.exception.code, 403)

        # 3. 跨源 Origin 即使带了 Token 也必须返回 403
        with self.assertRaises(HTTPError) as ctx2:
            self.call(
                "POST",
                "/api/runs",
                {"title": "跨源", "goal": "测试", "mode": "direct"},
                headers={"Origin": "https://evil.example.com"},
            )
        self.assertEqual(ctx2.exception.code, 403)

        # 4. 非本机 Host 头（防 DNS Rebinding）返回 403
        req_bad_host = Request(
            self.base + "/api/health",
            method="GET",
            headers={"Host": "attacker.local:18765"},
        )
        with self.assertRaises(HTTPError) as ctx3:
            urlopen(req_bad_host)
        self.assertEqual(ctx3.exception.code, 403)

        # 5. 凭借 wb_session Cookie 也可正常通过鉴权
        req_cookie = Request(
            self.base + "/api/runs",
            data=json.dumps({"title": "Cookie 鉴权", "goal": "测试", "mode": "direct"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "Cookie": f"wb_session={self.server.auth_token}"},
        )
        with urlopen(req_cookie) as r_ok:
            self.assertEqual(r_ok.status, 201)

    def test_phase4_dpapi_secret_encryption_and_migration(self):
        import sqlite3
        from storage import DPAPI_PREFIX, Storage

        secret = "sk-live-secret-9988776655"
        _, saved = self.call("POST", "/api/providers", {
            "name": "加密测试 API",
            "kind": "http",
            "preset": "openai",
            "base_url": "https://api.example.com/v1",
            "default_model": "gpt-4o-mini",
            "api_key": secret,
        })
        pid = saved["provider"]["id"]
        # 1. API 响应脱敏，内存中 include_secrets=True 准确解密还原
        self.assertNotIn("api_key", saved["provider"])
        full = self.server.engine.storage.get_provider(pid, include_secrets=True)
        self.assertEqual(full["api_key"], secret)

        # 2. Windows 平台数据库原始存储列必须是 DPAPI 密文而非明文
        raw_val = self.server.engine.storage.conn.execute(
            "SELECT api_key FROM providers WHERE id=?", (pid,)
        ).fetchone()[0]
        if os.name == "nt":
            self.assertTrue(raw_val.startswith(DPAPI_PREFIX))
            self.assertNotIn(secret, raw_val)

            # 3. 模拟旧版明文库启动迁移：写入明文后重新实例化 Storage，自动加密升级
            legacy_db = Path(self.tmp.name) / "legacy.db"
            s1 = Storage(str(legacy_db))
            s1.conn.execute(
                "INSERT INTO providers(name,kind,preset,base_url,api_key,default_model,models_json,is_default,created_at,updated_at) "
                "VALUES('Legacy','http','custom','https://x/v1',?,'m','[]',1,'2026-01-01','2026-01-01')",
                (secret,),
            )
            s1.conn.commit()
            s1.close()

            s2 = Storage(str(legacy_db))
            try:
                migrated_raw = s2.conn.execute("SELECT api_key FROM providers").fetchone()[0]
                self.assertTrue(migrated_raw.startswith(DPAPI_PREFIX))
                self.assertEqual(s2.list_providers(include_secrets=True)[0]["api_key"], secret)
            finally:
                s2.close()

    def test_phase4_startup_settlement_rollback_sync_and_redacted_logging(self):
        import shutil, subprocess
        from observability import redact_secrets
        from storage import Storage

        # 1. 日志脱敏验证
        redacted = redact_secrets("Authorization: Bearer eyJhbGciOi1234567890 key=sk-abcdefgh12345678")
        self.assertNotIn("eyJhbGciOi1234567890", redacted)
        self.assertNotIn("sk-abcdefgh12345678", redacted)

        # 2. 启动期残余 running + queued 任务统一收口结算
        db_crash = Path(self.tmp.name) / "crash.db"
        st = Storage(str(db_crash))
        try:
            r_run = st.create_run("运行中任务", "目标", "", "direct", [])
            r_q = st.create_run("排队中任务", "目标", "", "direct", [])
            st.update_run(r_run, status="running")
            st.update_run(r_q, status="queued")
            att_id = st.create_attempt(r_run, "direct", "assistant", 1)
            summary = st.recover_interrupted()
            self.assertEqual(summary["settled_runs"], 2)
            self.assertEqual(summary["settled_attempts"], 1)
            self.assertEqual(st.get_run(r_run)["status"], "stopped")
            self.assertEqual(st.get_run(r_q)["status"], "stopped")
            msgs_q = st.get_messages(r_q, 0)["messages"]
            self.assertTrue(any(m["message_type"] == "notice" and "自动收口" in m["content"] for m in msgs_q))
            att_row = st.conn.execute("SELECT status, error_type FROM attempts WHERE id=?", (att_id,)).fetchone()
            self.assertEqual(att_row["status"], "failed")
            self.assertEqual(att_row["error_type"], "interrupted")
        finally:
            st.close()

        # 3. 检查点回滚联动失效 CLI 会话并写入系统提示消息
        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin)
        repo = Path(self.tmp.name) / "rb_sync_repo"
        repo.mkdir()
        env = os.environ.copy()
        env.update({"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@local", "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@local"})
        subprocess.run([git_bin, "init"], cwd=repo, check=True, capture_output=True)
        (repo / "f.txt").write_text("v1\n", encoding="utf-8")
        subprocess.run([git_bin, "add", "."], cwd=repo, check=True, capture_output=True)
        subprocess.run([git_bin, "commit", "-m", "v1"], cwd=repo, env=env, check=True, capture_output=True)

        _, created = self.call("POST", "/api/runs", {"title": "回滚同步测试", "goal": "验证回滚通知", "mode": "direct", "workspace_dir": str(repo)})
        rid = created["id"]
        _, cap = self.call("POST", "/api/workspace/checkpoints/capture", {"dir": str(repo), "run_id": rid, "label": "v1快照"})
        (repo / "f.txt").write_text("v2\n", encoding="utf-8")
        with patch.object(self.server.engine, "invalidate_cli_sessions", wraps=self.server.engine.invalidate_cli_sessions) as spy_inv:
            _, rst = self.call("POST", "/api/workspace/checkpoints/restore", {"dir": str(repo), "run_id": rid, "ref": cap["checkpoint"]["ref"]})
            self.assertTrue(rst["ok"])
            spy_inv.assert_called_once()
        msgs = self.call("GET", f"/api/runs/{rid}/messages?after=0")[1]["messages"]
        self.assertTrue(any(m["message_type"] == "notice" and "模型上下文已同步刷新" in m["content"] for m in msgs))

    def test_phase4_batch2_generic_acp_rich_preview_commit_and_terminal(self):
        import shutil, subprocess
        from urllib.parse import quote
        from cli_sessions import GenericAcpPool
        from providers import GenericAcpProvider

        # 1. 通用 ACP Agent 预设、配置保存与标准 ACP 协议回环调用测试
        _, saved = self.call("POST", "/api/providers", {
            "name": "测试自定义 ACP",
            "kind": "acp_cli",
            "preset": "acp_cli",
            "base_url": "opencode acp",
            "default_model": "auto",
        })
        self.assertEqual(saved["provider"]["kind"], "acp_cli")
        _, mods = self.call("GET", "/api/models")
        self.assertTrue(any(s["kind"] == "acp_cli" for s in mods["sections"]))
        self.assertEqual(GenericAcpProvider(command="opencode acp").capabilities["transport"], "acp")

        pool = GenericAcpPool()
        class FakeAcpRpc:
            alive = True
            def send_request(self, method, params=None, **kw):
                if method == "session/new":
                    return {"sessionId": "g-sid-1"}
                if method == "session/prompt":
                    pool._handle_notification("session/update", {
                        "sessionId": "g-sid-1",
                        "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "来自通用 ACP 的回复"}},
                    })
                    return {"usage": {"inputTokens": 12, "outputTokens": 8, "totalTokens": 20}}
                return {}
            def send_notification(self, method, params=None):
                pass
        pool._ensure_started = lambda argv: ("cmd-key", FakeAcpRpc())
        out = pool.complete_turn(["opencode", "acp"], messages=[{"role": "user", "content": "hi"}], ephemeral=True)
        self.assertEqual(out["content"], "来自通用 ACP 的回复")
        self.assertEqual(out["usage"]["total_tokens"], 20)

        # 2. 侧栏富媒体文件预览（PNG 图片 raw 流 + Markdown 标识）
        repo = Path(self.tmp.name) / "b2_repo"
        repo.mkdir()
        (repo / "README.md").write_text("# 标题\n\n**加粗**\n", encoding="utf-8")
        # 1x1 合法 PNG 字节
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
            b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        (repo / "shot.png").write_bytes(png_bytes)

        _, md_info = self.call("GET", f"/api/workspace/file-content?dir={quote(str(repo))}&path=README.md")
        self.assertTrue(md_info["is_markdown"])
        self.assertFalse(md_info["is_image"])

        _, img_info = self.call("GET", f"/api/workspace/file-content?dir={quote(str(repo))}&path=shot.png")
        self.assertTrue(img_info["is_image"])
        with urlopen(self.base + img_info["raw_url"]) as r_raw:
            self.assertEqual(r_raw.status, 200)
            self.assertIn("image/png", (r_raw.headers.get("Content-Type") or "").lower())
            self.assertEqual(r_raw.read(), png_bytes)

        # 3. Git 起草 Commit Message 与一键提交
        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin)
        env = os.environ.copy()
        env.update({"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@local", "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@local"})
        subprocess.run([git_bin, "init"], cwd=repo, check=True, capture_output=True)
        _, draft = self.call("POST", "/api/workspace/git/draft-commit", {"dir": str(repo)})
        self.assertTrue(draft["has_changes"])
        self.assertIn("README.md", draft["message"])
        _, committed = self.call("POST", "/api/workspace/git/commit", {"dir": str(repo), "message": draft["message"]})
        self.assertTrue(committed["ok"])
        self.assertTrue(bool(committed["commit"]))

        # 4. 轻量终端权限隔离与命令执行
        self.call("POST", "/api/config", {"ui_prefs": {"permission_mode": "read_only"}})
        _, ok_ro = self.call("POST", "/api/workspace/terminal/exec", {"dir": str(repo), "command": "git status -sb"})
        self.assertTrue(ok_ro["ok"])
        with self.assertRaises(HTTPError) as ctx_ro:
            self.call("POST", "/api/workspace/terminal/exec", {"dir": str(repo), "command": "python -c \"print(1)\""})
        self.assertEqual(ctx_ro.exception.code, 403)

        self.call("POST", "/api/config", {"ui_prefs": {"permission_mode": "workspace_write"}})
        _, ok_rw = self.call("POST", "/api/workspace/terminal/exec", {"dir": str(repo), "command": "python -c \"print('hello-term')\""})
        self.assertTrue(ok_rw["ok"])
        self.assertIn("hello-term", ok_rw["stdout"])


if __name__ == "__main__":
    unittest.main()
