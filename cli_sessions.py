import atexit
import base64
import json
import mimetypes
import os
import queue
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from observability import get_logger
from process_guard import assign_process_to_job
from workspace_tools import is_safe_readonly_command, normalize_permission_mode

_LOG = get_logger("cli_sessions")


def _codex_sandbox_for_mode(permission_mode):
    m = normalize_permission_mode(permission_mode)
    if m == "full_access":
        return "danger-full-access"
    if m == "workspace_write":
        return "workspace-write"
    return "read-only"


def _codex_turn_sandbox_policy(permission_mode, cwd):
    m = normalize_permission_mode(permission_mode)
    if m == "full_access":
        return {"type": "dangerFullAccess"}
    if m == "workspace_write":
        policy = {"type": "workspaceWrite"}
        if cwd:
            policy["writableRoots"] = [str(cwd)]
        return policy
    return {"type": "readOnly"}


def _build_fresh_cli_turn_context(sys_prompt, conv_msgs, *, max_summary_chars=2400):
    """Build clean (effective_sys, prompt_text, is_handoff) for a brand-new CLI thread/session.

    When handing off an existing multi-turn conversation (e.g. switching from Antigravity to Codex),
    NEVER dump the entire historical transcript into the user message bubble. Put ONLY the user's
    latest question as `prompt_text`, and condense earlier turns into a compact handoff summary
    attached to `effective_sys`.
    """
    sys_clean = str(sys_prompt or "").strip()
    msgs = [m for m in (conv_msgs or []) if isinstance(m, dict)]
    if not msgs:
        return sys_clean, "", False
    if len(msgs) == 1:
        return sys_clean, str(msgs[0].get("content") or "").strip(), False

    # Multi-turn handoff into a fresh thread/session
    if msgs[-1].get("role") == "user":
        latest_text = str(msgs[-1].get("content") or "").strip()
        prior = msgs[:-1]
    else:
        latest_text = str(msgs[-1].get("content") or "").strip()
        prior = msgs[:-1]

    role_map = {"user": "用户", "assistant": "助手"}
    summary_lines = []
    used = 0
    # Keep at most the most recent 8 prior messages, each concisely trimmed
    recent_prior = prior[-8:]
    if len(prior) > 8:
        summary_lines.append(f"（此前另有 {len(prior) - 8} 条更早记录已省略）")
    for m in recent_prior:
        txt = " ".join(str(m.get("content") or "").split())
        if not txt:
            continue
        limit = 360 if m is recent_prior[-1] else 200
        if len(txt) > limit:
            txt = txt[:limit].rstrip() + "…"
        line = f"- {role_map.get(m.get('role'), m.get('role', '用户'))}：{txt}"
        if used + len(line) > max_summary_chars:
            break
        summary_lines.append(line)
        used += len(line) + 1

    if summary_lines:
        handoff_block = (
            "【跨模型/重建会话前情摘要（仅供参考，请直接回答用户最新一条问题）】\n"
            + "\n".join(summary_lines)
        )
        effective_sys = f"{sys_clean}\n\n{handoff_block}" if sys_clean else handoff_block
    else:
        effective_sys = sys_clean
    return effective_sys, latest_text, True


def _acp_path_in_workspace(raw_in, workspace_dir):
    if not workspace_dir or not isinstance(raw_in, dict):
        return True
    ws_root = Path(workspace_dir).resolve()
    for key in ("path", "file_path", "filePath", "TargetFile", "AbsolutePath", "target", "cwd", "WorkingDirectory"):
        val = raw_in.get(key)
        if isinstance(val, str) and val.strip():
            try:
                p = Path(val.strip())
                resolved = (ws_root / p).resolve() if not p.is_absolute() else p.resolve()
                if resolved != ws_root and ws_root not in resolved.parents:
                    return False
            except Exception:
                continue
    return True


def _decide_acp_permission(permission_mode, workspace_dir, params, *, tool_budget=None, tool_used=0):
    mode = normalize_permission_mode(permission_mode)
    tool_call = params.get("toolCall") if isinstance(params, dict) else {}
    options = params.get("options") if isinstance(params, dict) and isinstance(params.get("options"), list) else []
    kind = str((tool_call or {}).get("kind") or "").lower()
    title_low = str((tool_call or {}).get("title") or "").strip().lower()
    raw_in = (tool_call or {}).get("rawInput") if isinstance((tool_call or {}).get("rawInput"), dict) else {}
    cmd_line = str(
        raw_in.get("CommandLine")
        or raw_in.get("command")
        or raw_in.get("command_line")
        or raw_in.get("commandLine")
        or raw_in.get("cmd")
        or ""
    ).strip()

    # DSH ACP 协议对所有工具默认发送 kind="other"，结合 tool title 精确还原真实动作类别
    if kind in ("", "other") and title_low:
        if title_low in ("read", "read_file", "grep", "glob", "ls", "list", "list_dir", "search", "find", "view", "fetch", "web_fetch", "web_search", "skill", "todo_read"):
            kind = "read"
        elif title_low in ("pwsh", "powershell", "bash", "sh", "shell", "exec", "execute", "terminal", "run_command"):
            kind = "execute"
        elif title_low in ("edit", "write", "write_file", "edit_file", "create", "delete", "remove", "move", "rename", "apply_patch", "patch"):
            kind = "write"

    # 阶段工具调用软上限（例如汇报阶段为 0、协调阶段最多 6 次、复核最多 10 次）
    if tool_budget is not None and int(tool_used) >= int(tool_budget):
        allow = False
    elif mode == "full_access":
        allow = True
    elif mode == "workspace_write":
        if kind in ("read", "search", "fetch", "think"):
            allow = True
        elif kind in ("edit", "write", "create", "delete", "move"):
            allow = _acp_path_in_workspace(raw_in, workspace_dir)
        elif kind in ("execute", "bash", "terminal"):
            allow = _acp_path_in_workspace(raw_in, workspace_dir)
        else:
            allow = _acp_path_in_workspace(raw_in, workspace_dir)
    else:
        allow = kind in ("read", "search", "fetch", "think") or (
            kind in ("execute", "bash", "terminal") and bool(cmd_line) and is_safe_readonly_command(cmd_line)
        )

    chosen = None
    if allow:
        for opt in options:
            if isinstance(opt, dict) and opt.get("kind") in ("allow_once", "allow_always") and opt.get("optionId"):
                chosen = opt["optionId"]
                break
    if not chosen:
        for opt in options:
            if isinstance(opt, dict) and opt.get("kind") in ("reject_once", "reject_always") and opt.get("optionId"):
                chosen = opt["optionId"]
                break
    if chosen:
        return {"outcome": {"outcome": "selected", "optionId": chosen}}
    return {"outcome": {"outcome": "cancelled"}}


def _extract_acp_tool_output(upd):
    """Extract readable output text from ACP tool_call_update (`rawOutput` or `content` blocks)."""
    if not isinstance(upd, dict):
        return ""
    raw_out = upd.get("rawOutput")
    if isinstance(raw_out, str) and raw_out.strip():
        return raw_out.strip()[:600]
    if isinstance(raw_out, dict):
        txt = str(raw_out.get("stdout") or raw_out.get("output") or raw_out.get("content") or "").strip()
        if txt:
            return txt[:600]
    content_list = upd.get("content")
    if isinstance(content_list, list):
        parts = []
        for item in content_list:
            if not isinstance(item, dict):
                continue
            inner = item.get("content") if isinstance(item.get("content"), dict) else item
            txt = str(inner.get("text") or "").strip()
            if txt:
                parts.append(txt)
        if parts:
            return "\n".join(parts)[:600]
    return ""


def _no_window_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _normalize_acp_usage(u):
    """Normalize ACP usage dict, distinguishing uncached vs inclusive inputTokens automatically."""
    if not isinstance(u, dict) or not u:
        return {}
    in_tok = int(u.get("inputTokens") or u.get("input_tokens") or 0)
    cached = int(u.get("cachedReadTokens") or u.get("cached_read_tokens") or u.get("cachedTokens") or 0)
    out_tok = int(u.get("outputTokens") or u.get("output_tokens") or 0)
    reason_tok = int(u.get("thoughtTokens") or u.get("thought_tokens") or u.get("reasoningTokens") or 0)
    total_tok = int(u.get("totalTokens") or u.get("total_tokens") or 0)

    # ACP 协议（如 Antigravity / OpenCode / DeepSeek）中 inputTokens 往往为未缓存输入，
    # totalTokens ≈ inputTokens + cachedReadTokens + outputTokens (+ thoughtTokens)
    if cached > 0 and total_tok > 0:
        err_excl = min(
            abs((in_tok + cached + out_tok) - total_tok),
            abs((in_tok + cached + out_tok + reason_tok) - total_tok),
        )
        err_incl = min(
            abs((in_tok + out_tok) - total_tok),
            abs((in_tok + out_tok + reason_tok) - total_tok),
        )
        if err_excl < err_incl:
            return {
                "input_tokens": in_tok + cached,
                "uncached_input_tokens": in_tok,
                "cached_input_tokens": cached,
                "output_tokens": out_tok,
                "reasoning_tokens": reason_tok,
                "total_tokens": total_tok,
            }
    return {
        "input_tokens": in_tok,
        "cached_input_tokens": cached,
        "output_tokens": out_tok,
        "reasoning_tokens": reason_tok,
        "total_tokens": total_tok,
    }


class JsonRpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(str(message or f"JSON-RPC error {code}"))
        self.code = code
        self.data = data


class _JsonRpcProcess:
    """Thread-safe newline-delimited JSON-RPC 2.0 client over stdio."""

    def __init__(self, cmd, env=None, cwd=None, on_notification=None, on_server_request=None):
        self.cmd = list(cmd)
        self.env = env
        self.cwd = cwd
        self._on_notification = on_notification
        self._on_server_request = on_server_request
        self._proc = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending = {}
        self._next_id = 0
        self._stderr_tail = deque(maxlen=40)
        self._closed = False
        self._start()

    def _start(self):
        self._proc = subprocess.Popen(
            self.cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.cwd,
            env=self.env,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=_no_window_flags(),
        )
        assign_process_to_job(self._proc)
        t_out = threading.Thread(target=self._read_stdout, name="rpc-stdout", daemon=True)
        t_err = threading.Thread(target=self._read_stderr, name="rpc-stderr", daemon=True)
        t_out.start()
        t_err.start()

    @property
    def alive(self):
        return (not self._closed) and self._proc is not None and self._proc.poll() is None

    def stderr_summary(self):
        lines = [ln for ln in list(self._stderr_tail) if ln and not ln.lower().startswith("warning:")]
        return " ".join(lines[-8:])[:300]

    def _read_stderr(self):
        try:
            for line in self._proc.stderr:
                s = line.strip()
                if s:
                    self._stderr_tail.append(s)
        except Exception:
            pass

    def _read_stdout(self):
        try:
            for raw in self._proc.stdout:
                line = raw.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                has_id = "id" in msg and msg["id"] is not None
                has_method = isinstance(msg.get("method"), str) and bool(msg["method"])
                if has_id and not has_method:
                    req_id = msg["id"]
                    with self._pending_lock:
                        slot = self._pending.pop(req_id, None)
                    if slot is not None:
                        ev, box = slot
                        if "error" in msg and msg["error"] is not None:
                            err = msg["error"]
                            if isinstance(err, dict):
                                box["error"] = JsonRpcError(
                                    err.get("code", -1),
                                    err.get("message") or str(err),
                                    err.get("data"),
                                )
                            else:
                                box["error"] = JsonRpcError(-1, str(err))
                        else:
                            box["result"] = msg.get("result")
                        ev.set()
                elif has_method and has_id:
                    if self._on_server_request:
                        try:
                            threading.Thread(
                                target=self._on_server_request,
                                args=(msg["id"], msg["method"], msg.get("params") or {}),
                                daemon=True,
                            ).start()
                        except Exception:
                            pass
                elif has_method:
                    if self._on_notification:
                        try:
                            self._on_notification(msg["method"], msg.get("params") or {})
                        except Exception:
                            pass
        except Exception:
            pass
        finally:
            self._fail_all_pending("子进程已退出")

    def _fail_all_pending(self, reason):
        with self._pending_lock:
            items = list(self._pending.values())
            self._pending.clear()
        detail = self.stderr_summary()
        full = f"{reason}：{detail}" if detail else reason
        for ev, box in items:
            if "error" not in box and "result" not in box:
                box["error"] = RuntimeError(full)
                ev.set()

    def _write_json(self, obj):
        if not self.alive:
            raise RuntimeError("JSON-RPC 子进程未运行")
        line = json.dumps(obj, ensure_ascii=False) + "\n"
        with self._write_lock:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()

    def send_request(self, method, params=None, timeout=30.0, *, idle_timeout=None, get_last_activity=None):
        ev = threading.Event()
        box = {}
        with self._pending_lock:
            self._next_id += 1
            req_id = self._next_id
            self._pending[req_id] = (ev, box)
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            self._write_json(payload)
        except Exception:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise

        started = time.monotonic()
        if idle_timeout is not None and callable(get_last_activity):
            max_total = max(float(timeout), float(idle_timeout))
            while not ev.wait(timeout=1.0):
                now = time.monotonic()
                if not self.alive:
                    with self._pending_lock:
                        self._pending.pop(req_id, None)
                    detail = self.stderr_summary()
                    raise RuntimeError(f"子进程意外退出{f'：{detail}' if detail else ''}")
                idle_sec = now - float(get_last_activity())
                if idle_sec > float(idle_timeout):
                    with self._pending_lock:
                        self._pending.pop(req_id, None)
                    raise TimeoutError(f"JSON-RPC 请求 {method} 长时间无响应（已静默 >{int(idle_timeout)}s）")
                if (now - started) > max_total:
                    with self._pending_lock:
                        self._pending.pop(req_id, None)
                    raise TimeoutError(f"JSON-RPC 请求 {method} 总耗时超过上限（>{int(max_total)}s）")
        else:
            if not ev.wait(timeout=timeout):
                with self._pending_lock:
                    self._pending.pop(req_id, None)
                raise TimeoutError(f"JSON-RPC 请求 {method} 超时（>{timeout}s）")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def send_notification(self, method, params=None):
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._write_json(payload)

    def send_response(self, req_id, result=None, error=None):
        payload = {"jsonrpc": "2.0", "id": req_id}
        if error is not None:
            payload["error"] = error
        else:
            payload["result"] = result if result is not None else {}
        try:
            self._write_json(payload)
        except Exception:
            pass

    def close(self):
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except Exception:
                        pass
        self._fail_all_pending("连接已关闭")


class CodexAppServerPool:
    """Persistent `codex app-server --listen stdio://` client with thread reuse and streaming."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rpc = None
        self._binary = None
        self._threads = {}  # session_key -> {"thread_id", "synced_count", "workspace_dir", "permission_mode"}
        self._thread_modes = {}  # thread_id -> permission_mode
        self._last_rate_limits = None
        self._routing_ready = threading.Event()
        self._listeners_lock = threading.Lock()
        self._listeners = {}  # thread_id -> queue.Queue
        self._active_runs = {}  # run_id -> (thread_id, turn_id, ev_q)
        self._cancelled_runs = set()

    def _ensure_started(self, binary):
        with self._lock:
            if self._rpc is not None and self._rpc.alive and self._binary == binary:
                return self._rpc
            if self._rpc is not None:
                self._rpc.close()
                self._rpc = None
            self._threads.clear()
            self._routing_ready.clear()
            rpc = _JsonRpcProcess(
                [binary, "app-server", "--listen", "stdio://"],
                on_notification=self._handle_notification,
                on_server_request=self._handle_server_request,
            )
            try:
                rpc.send_request(
                    "initialize",
                    {
                        "clientInfo": {"name": "ai-workbench", "title": "AI Workbench", "version": "2.3"},
                        "capabilities": {
                            "experimentalApi": True,
                            "requestAttestation": False,
                            "mcpServerOpenaiFormElicitation": False,
                        },
                    },
                    timeout=12.0,
                )
                try:
                    rpc.send_notification("initialized", {})
                except Exception:
                    pass
                # 等待 Codex 完成启动期账号与路由就绪（account/updated: workspaceRoutingReady），避免首轮请求卡住
                self._routing_ready.wait(timeout=3.0)
            except Exception:
                rpc.close()
                raise
            self._rpc = rpc
            self._binary = binary
            return rpc

    def _handle_notification(self, method, params):
        if method == "account/updated":
            self._routing_ready.set()
            return
        if method == "account/rateLimits/updated" and isinstance(params, dict):
            rl = params.get("rateLimits")
            if isinstance(rl, dict):
                self._last_rate_limits = rl
            return
        tid = ""
        if isinstance(params, dict):
            tid = str(params.get("threadId") or "")
            if not tid and isinstance(params.get("thread"), dict):
                tid = str(params["thread"].get("id") or "")
            if not tid and isinstance(params.get("turn"), dict):
                tid = str(params["turn"].get("threadId") or "")
        if not tid:
            return
        with self._listeners_lock:
            q = self._listeners.get(tid)
        if q is not None:
            try:
                q.put_nowait((method, params))
            except queue.Full:
                pass

    def _handle_server_request(self, req_id, method, params):
        rpc = self._rpc
        if rpc is None:
            return
        m = str(method or "").lower()
        if "approval" in m or "permission" in m:
            tid = str((params or {}).get("threadId") or "") if isinstance(params, dict) else ""
            mode = self._thread_modes.get(tid, "read_only")
            decision = "accept" if mode in ("workspace_write", "full_access") else "decline"
            rpc.send_response(req_id, result={"decision": decision})
        else:
            rpc.send_response(req_id, error={"code": -32601, "message": f"Unsupported client method: {method}"})

    def read_rate_limits(self, binary, timeout=8.0):
        rpc = self._ensure_started(binary)
        res = rpc.send_request("account/rateLimits/read", {}, timeout=timeout)
        if isinstance(res, dict) and isinstance(res.get("rateLimits"), dict):
            return res["rateLimits"]
        return None

    def cancel_run(self, run_id):
        if run_id is None:
            return
        rid = int(run_id)
        with self._listeners_lock:
            active = self._active_runs.pop(rid, None)
            if active:
                self._cancelled_runs.add(rid)
        if not active:
            return
        tid, turn_id, ev_q = active
        rpc = self._rpc
        if rpc is not None and rpc.alive and tid:
            try:
                params = {"threadId": tid}
                if turn_id:
                    params["turnId"] = turn_id
                rpc.send_notification("turn/interrupt", params)
            except Exception:
                pass
        try:
            ev_q.put_nowait(("__cancelled__", {}))
        except Exception:
            pass

    def steer_run(self, run_id, text):
        """Send native Codex app-server `turn/steer` into an active running turn."""
        if run_id is None or not str(text or "").strip():
            return False
        with self._listeners_lock:
            active = self._active_runs.get(int(run_id))
        if not active:
            return False
        tid, turn_id, _ = active
        rpc = self._rpc
        if not tid or rpc is None or not rpc.alive:
            return False
        input_items = [{"type": "text", "text": str(text).strip()}]
        payloads = []
        if turn_id:
            payloads.append({"threadId": tid, "expectedTurnId": turn_id, "input": input_items})
            payloads.append({"threadId": tid, "turnId": turn_id, "input": input_items})
        else:
            payloads.append({"threadId": tid, "input": input_items})
        for params in payloads:
            try:
                rpc.send_request("turn/steer", params, timeout=8.0)
                _LOG.info("Codex native turn/steer accepted: run_id=%s thread=%s turn=%s", run_id, tid, turn_id)
                return True
            except JsonRpcError as exc:
                if exc.code == -32602:
                    continue
                _LOG.warning("Codex turn/steer failed: %s", exc)
                return False
            except Exception as exc:
                _LOG.warning("Codex turn/steer failed: %s", exc)
                return False
        return False

    def invalidate_session(self, session_key):
        with self._lock:
            self._threads.pop(session_key, None)

    def complete_turn(
        self,
        binary,
        *,
        messages,
        model="auto",
        effort="",
        workspace_dir="",
        images=None,
        latest_images=None,
        session_key=None,
        run_id=None,
        permission_mode="read_only",
        max_tool_calls=None,
        ephemeral=False,
        persisted_session=None,
        on_session_update=None,
        timeout=180.0,
        on_event=None,
    ):
        rpc = self._ensure_started(binary)
        perm_mode = normalize_permission_mode(permission_mode)
        cwd = str(workspace_dir or "").strip()
        if not cwd or not Path(cwd).is_dir():
            cwd = str(Path.home())

        # Extract system prompt and non-system messages
        sys_parts = [str(m.get("content") or "").strip() for m in (messages or []) if m.get("role") == "system"]
        dev_instructions = "\n\n".join(p for p in sys_parts if p)
        conv_msgs = [m for m in (messages or []) if m.get("role") != "system"]

        reused = None
        if session_key and not ephemeral:
            with self._lock:
                cand = self._threads.get(session_key)
                if (
                    cand
                    and cand.get("workspace_dir") == cwd
                    and len(conv_msgs) > int(cand.get("synced_count", 0))
                    and conv_msgs
                    and conv_msgs[-1].get("role") == "user"
                ):
                    reused = dict(cand)

        if (
            reused is None
            and session_key
            and not ephemeral
            and isinstance(persisted_session, dict)
            and persisted_session.get("external_id")
            and persisted_session.get("workspace_dir") == cwd
            and len(conv_msgs) > int(persisted_session.get("synced_count", 0))
            and conv_msgs
            and conv_msgs[-1].get("role") == "user"
        ):
            try:
                resumed = rpc.send_request(
                    "thread/resume",
                    {"threadId": str(persisted_session["external_id"]), "cwd": cwd},
                    timeout=15.0,
                )
                r_thread = resumed.get("thread") if isinstance(resumed, dict) else None
                resumed_id = str(
                    (r_thread.get("id") if isinstance(r_thread, dict) else None)
                    or (resumed.get("threadId") if isinstance(resumed, dict) else None)
                    or persisted_session["external_id"]
                )
                if resumed_id:
                    reused = {
                        "thread_id": resumed_id,
                        "synced_count": int(persisted_session.get("synced_count", 0)),
                        "workspace_dir": cwd,
                        "permission_mode": persisted_session.get("permission_mode") or perm_mode,
                    }
                    _LOG.info("Resumed persisted Codex thread %s for %s", resumed_id, session_key)
            except Exception as exc:
                _LOG.info("Codex thread/resume fallback to thread/start: %s", exc)

        if on_event:
            on_event({"type": "phase", "phase": "连接模型" if not reused else "读取上下文"})

        if reused:
            thread_id = reused["thread_id"]
            prompt_text = str(conv_msgs[-1].get("content") or "").strip()
            # 复用/恢复会话时只传本轮最新用户消息附带的图片，绝不重传历史旧截图
            send_images = list(latest_images if latest_images is not None else [])
        else:
            effective_dev, prompt_text, is_handoff = _build_fresh_cli_turn_context(dev_instructions, conv_msgs)
            start_params = {
                "cwd": cwd,
                "sandbox": _codex_sandbox_for_mode(perm_mode),
                "approvalPolicy": "never",
                "ephemeral": bool(ephemeral),
            }
            if model and model.lower() not in ("auto", "default"):
                start_params["model"] = model
            if effective_dev:
                start_params["developerInstructions"] = effective_dev
            started = rpc.send_request("thread/start", start_params, timeout=20.0)
            thread_obj = started.get("thread") if isinstance(started, dict) else None
            thread_id = str(
                (thread_obj.get("id") if isinstance(thread_obj, dict) else None)
                or (started.get("threadId") if isinstance(started, dict) else "")
                or ""
            )
            if not thread_id:
                raise RuntimeError("Codex app-server 未返回 threadId")
            # 跨模型接力建新线程时只发本轮新附图片，绝不重传早期旧轮次截图
            if is_handoff:
                send_images = list(latest_images if latest_images is not None else [])
            else:
                send_images = list(latest_images if latest_images is not None else (images or []))

        input_items = [{"type": "text", "text": prompt_text or "请开始处理"}]
        for img_path in send_images[:6]:
            if img_path and Path(img_path).is_file():
                input_items.append({"type": "localImage", "path": str(img_path)})

        turn_params = {
            "threadId": thread_id,
            "input": input_items,
        }
        if model and model.lower() not in ("auto", "default"):
            turn_params["model"] = model
        if effort in ("low", "medium", "high", "xhigh"):
            turn_params["effort"] = effort
        if reused and reused.get("permission_mode") != perm_mode:
            turn_params["sandboxPolicy"] = _codex_turn_sandbox_policy(perm_mode, cwd)

        ev_q = queue.Queue()
        self._thread_modes[thread_id] = perm_mode
        with self._listeners_lock:
            self._listeners[thread_id] = ev_q

        reasoning_parts = []
        current_thought_buf = []
        content_parts = []
        fallback_msg = ""
        trace = []
        usage = {}
        turn_error = None
        started_phase_sent = set()

        def _flush_codex_thought():
            seg = "".join(current_thought_buf).strip()
            current_thought_buf.clear()
            if seg:
                if not (trace and trace[-1].get("type") == "reasoning" and trace[-1].get("text") == seg):
                    trace.append({"type": "reasoning", "text": seg})

        active_turn_id = ""
        try:
            turn_res = rpc.send_request("turn/start", turn_params, timeout=20.0)
            turn_obj = turn_res.get("turn") if isinstance(turn_res, dict) else None
            active_turn_id = str(
                (turn_obj.get("id") if isinstance(turn_obj, dict) else None)
                or (turn_res.get("turnId") if isinstance(turn_res, dict) else "")
                or ""
            )
            if run_id is not None:
                with self._listeners_lock:
                    self._active_runs[int(run_id)] = (thread_id, active_turn_id, ev_q)

            started_at = time.monotonic()
            last_activity = started_at
            last_heartbeat = started_at
            base_idle = 480.0 if effort in ("high", "xhigh") else 300.0
            idle_limit = max(base_idle, float(timeout))
            max_total = max(1800.0, idle_limit * 3.0)
            while True:
                now = time.monotonic()
                idle_sec = now - last_activity
                if idle_sec > idle_limit:
                    _LOG.warning("Codex app-server idle timeout run_id=%s thread=%s idle=%.1fs", run_id, thread_id, idle_sec)
                    raise TimeoutError(f"Codex app-server 长时间无响应（已静默 >{int(idle_limit)} 秒）")
                if (now - started_at) > max_total:
                    _LOG.warning("Codex app-server max total timeout run_id=%s thread=%s total=%.1fs", run_id, thread_id, now - started_at)
                    raise TimeoutError(f"Codex app-server 任务总耗时超过上限（>{int(max_total)} 秒）")
                if not rpc.alive:
                    _LOG.error("Codex app-server process exited unexpectedly: %s", rpc.stderr_summary())
                    raise RuntimeError("Codex app-server 进程意外退出")
                if on_event and idle_sec >= 45.0 and (now - last_heartbeat) >= 30.0:
                    last_heartbeat = now
                    mins, secs = divmod(int(idle_sec), 60)
                    wait_txt = f"{mins}分{secs:02d}秒" if mins else f"{secs}秒"
                    on_event({"type": "phase", "phase": f"深度思考中（已等待 {wait_txt}）"})
                try:
                    method, params = ev_q.get(timeout=0.5)
                except queue.Empty:
                    continue
                last_activity = time.monotonic()
                last_heartbeat = last_activity

                if not isinstance(params, dict):
                    params = {}

                if method == "__cancelled__":
                    raise RuntimeError("任务已被用户中止")
                if method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
                    delta = str(params.get("delta") or "")
                    if delta:
                        reasoning_parts.append(delta)
                        current_thought_buf.append(delta)
                        if on_event:
                            if "thinking" not in started_phase_sent:
                                started_phase_sent.add("thinking")
                                on_event({"type": "phase", "phase": "深度思考"})
                            on_event({"type": "thinking_delta", "delta": delta})

                elif method == "item/agentMessage/delta":
                    delta = str(params.get("delta") or "")
                    if delta:
                        _flush_codex_thought()
                        content_parts.append(delta)
                        if on_event:
                            if "text" not in started_phase_sent:
                                started_phase_sent.add("text")
                                on_event({"type": "phase", "phase": "生成回复"})
                            on_event({"type": "text_delta", "delta": delta})

                elif method == "item/started":
                    item = params.get("item") if isinstance(params.get("item"), dict) else {}
                    itype = str(item.get("type") or "")
                    if itype in ("commandExecution", "command_execution", "webSearch", "web_search", "mcpToolCall", "mcp_tool_call", "fileChange", "file_change"):
                        _flush_codex_thought()
                        is_cmd = itype in ("commandExecution", "command_execution")
                        title = str(item.get("command") or item.get("query") or item.get("tool") or item.get("name") or itype).strip()
                        if on_event:
                            on_event({"type": "phase", "phase": "调用工具"})
                            on_event({"type": "tool", "tool_type": "command" if is_cmd else "tool", "tool_id": str(item.get("id") or ""), "title": title[:240], "status": "running"})

                elif method == "item/completed":
                    item = params.get("item") if isinstance(params.get("item"), dict) else {}
                    itype = str(item.get("type") or "")
                    if itype in ("agentMessage", "agent_message", "message"):
                        _flush_codex_thought()
                        txt = str(item.get("text") or "").strip()
                        if txt:
                            fallback_msg = txt
                    elif itype == "reasoning":
                        rtxt = str(item.get("text") or "").strip()
                        if not rtxt and isinstance(item.get("summary"), list):
                            rtxt = "\n".join(str(x) for x in item["summary"] if x).strip()
                        if current_thought_buf:
                            _flush_codex_thought()
                        elif rtxt:
                            if not (trace and trace[-1].get("type") == "reasoning" and trace[-1].get("text") == rtxt):
                                trace.append({"type": "reasoning", "text": rtxt})
                            if not reasoning_parts:
                                reasoning_parts.append(rtxt)
                    elif itype in ("commandExecution", "command_execution"):
                        _flush_codex_thought()
                        cmd_txt = str(item.get("command") or "").strip()
                        out_txt = str(item.get("aggregatedOutput") or item.get("aggregated_output") or "").strip()
                        if cmd_txt:
                            step = {"type": "command", "title": cmd_txt[:240], "detail": out_txt[:600] if out_txt else ""}
                            trace.append(step)
                            if on_event:
                                on_event({"type": "tool", "tool_type": "command", "tool_id": str(item.get("id") or ""), "title": step["title"], "detail": step["detail"], "status": "completed"})
                    elif itype in ("webSearch", "web_search", "mcpToolCall", "mcp_tool_call", "fileChange", "file_change"):
                        _flush_codex_thought()
                        title = str(item.get("query") or item.get("tool") or item.get("name") or itype).strip()
                        step = {"type": "tool", "title": title[:240], "detail": ""}
                        trace.append(step)
                        if on_event:
                            on_event({"type": "tool", "tool_type": "tool", "tool_id": str(item.get("id") or ""), "title": step["title"], "status": "completed"})

                elif method == "thread/tokenUsage/updated":
                    tu = params.get("tokenUsage") if isinstance(params.get("tokenUsage"), dict) else {}
                    last = tu.get("last") if isinstance(tu.get("last"), dict) else tu.get("total")
                    if isinstance(last, dict):
                        usage = {
                            "input_tokens": int(last.get("inputTokens") or last.get("input_tokens") or 0),
                            "cached_input_tokens": int(last.get("cachedInputTokens") or last.get("cached_input_tokens") or 0),
                            "output_tokens": int(last.get("outputTokens") or last.get("output_tokens") or 0),
                            "reasoning_tokens": int(last.get("reasoningOutputTokens") or last.get("reasoning_tokens") or 0),
                            "total_tokens": int(last.get("totalTokens") or last.get("total_tokens") or 0),
                        }

                elif method == "error":
                    err_obj = params.get("error") if isinstance(params.get("error"), dict) else params
                    msg = str(err_obj.get("message") or err_obj or "Codex 返回错误")
                    if not params.get("willRetry"):
                        turn_error = msg

                elif method == "turn/completed":
                    t_done = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                    done_tid = str(t_done.get("id") or params.get("turnId") or "")
                    if active_turn_id and done_tid and done_tid != active_turn_id:
                        continue
                    status = str(t_done.get("status") or "").lower()
                    if status == "failed":
                        err_obj = t_done.get("error")
                        if isinstance(err_obj, dict):
                            turn_error = str(err_obj.get("message") or err_obj)
                        elif err_obj:
                            turn_error = str(err_obj)
                        else:
                            turn_error = turn_error or "Codex 执行失败"
                    break

            _flush_codex_thought()
            content = "".join(content_parts).strip() or fallback_msg
            if turn_error and not content:
                if session_key:
                    self.invalidate_session(session_key)
                raise RuntimeError(turn_error)

            if session_key and not ephemeral:
                saved_meta = {
                    "thread_id": thread_id,
                    "external_id": thread_id,
                    "synced_count": len(conv_msgs) + 1,
                    "workspace_dir": cwd,
                    "permission_mode": perm_mode,
                }
                with self._lock:
                    # +1 accounts for the assistant reply that engine will store right after
                    self._threads[session_key] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass

            reasoning = "".join(reasoning_parts).strip()
            out = {"content": content, "usage": usage, "trace": trace}
            if reasoning:
                out["reasoning"] = reasoning
            return out
        except TimeoutError:
            if rpc.alive and thread_id:
                try:
                    intr = {"threadId": thread_id}
                    if active_turn_id:
                        intr["turnId"] = active_turn_id
                    rpc.send_notification("turn/interrupt", intr)
                except Exception:
                    pass
            if session_key:
                self.invalidate_session(session_key)
            raise
        except Exception:
            was_cancelled = run_id is not None and int(run_id) in self._cancelled_runs
            if was_cancelled and session_key and not ephemeral and thread_id:
                saved_meta = {
                    "thread_id": thread_id,
                    "external_id": thread_id,
                    "synced_count": len(conv_msgs),
                    "workspace_dir": cwd,
                    "permission_mode": perm_mode,
                }
                with self._lock:
                    self._threads[session_key] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass
            elif session_key:
                self.invalidate_session(session_key)
            raise
        finally:
            with self._listeners_lock:
                self._listeners.pop(thread_id, None)
                if run_id is not None:
                    self._active_runs.pop(int(run_id), None)
                    self._cancelled_runs.discard(int(run_id))

    def shutdown(self):
        with self._lock:
            if self._rpc is not None:
                self._rpc.close()
                self._rpc = None
            self._threads.clear()


class AgyAcpPool:
    """Persistent `agy acp` JSON-RPC client with session reuse, streaming, and image support."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rpc = None
        self._binary = None
        self._init_result = {}
        self._sessions = {}  # session_key -> {"session_id", "synced_count", "workspace_dir", "model"}
        self._session_meta = {}  # session_id -> (permission_mode, workspace_dir)
        self._last_activity = {}  # session_id -> monotonic timestamp
        self._tool_call_meta = {}  # toolCallId -> {"title", "kind", "rawInput"}
        self._listeners_lock = threading.Lock()
        self._listeners = {}  # session_id -> callback(update_dict)
        self._active_runs = {}  # run_id -> session_id
        self._soft_steered_runs = set()

    def _ensure_started(self, binary):
        with self._lock:
            if self._rpc is not None and self._rpc.alive and self._binary == binary:
                return self._rpc, self._init_result
            if self._rpc is not None:
                self._rpc.close()
                self._rpc = None
            self._sessions.clear()
            env = os.environ.copy()
            # Prevent agy auto-updater from popping up / stealing focus on Windows
            env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
            rpc = _JsonRpcProcess(
                [binary, "acp"],
                env=env,
                on_notification=self._handle_notification,
                on_server_request=self._handle_server_request,
            )
            try:
                init_res = rpc.send_request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientInfo": {"name": "ai-workbench", "version": "2.3"},
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                        },
                    },
                    timeout=15.0,
                )
            except Exception:
                rpc.close()
                raise
            self._rpc = rpc
            self._binary = binary
            self._init_result = init_res if isinstance(init_res, dict) else {}
            return rpc, self._init_result

    def _supports_system_prompt_append(self, init_res):
        caps = init_res.get("agentCapabilities") if isinstance(init_res, dict) else None
        if not isinstance(caps, dict):
            return False
        meta = caps.get("_meta")
        if not isinstance(meta, dict):
            return False
        agy = meta.get("antigravity")
        if not isinstance(agy, dict):
            return False
        sp = agy.get("systemPrompt")
        return isinstance(sp, dict) and sp.get("append") is True

    def _handle_notification(self, method, params):
        if method != "session/update" or not isinstance(params, dict):
            return
        sid = str(params.get("sessionId") or "")
        upd = params.get("update")
        if not sid or not isinstance(upd, dict):
            return
        self._last_activity[sid] = time.monotonic()
        if str(upd.get("sessionUpdate") or "") == "tool_call":
            tid = str(upd.get("toolCallId") or "")
            if tid:
                self._tool_call_meta[tid] = {
                    "title": upd.get("title") or "",
                    "kind": upd.get("kind") or "",
                    "rawInput": upd.get("rawInput") if isinstance(upd.get("rawInput"), dict) else {},
                }
                if len(self._tool_call_meta) > 200:
                    self._tool_call_meta.pop(next(iter(self._tool_call_meta)))
        with self._listeners_lock:
            cb = self._listeners.get(sid)
        if cb is not None:
            try:
                cb(upd)
            except Exception:
                pass

    def _handle_server_request(self, req_id, method, params):
        rpc = self._rpc
        if rpc is None:
            return
        if method == "session/request_permission":
            sid = str((params or {}).get("sessionId") or "") if isinstance(params, dict) else ""
            if sid:
                self._last_activity[sid] = time.monotonic()
            meta = self._session_meta.get(sid, ("read_only", "", None))
            perm_mode, ws_dir = meta[0], meta[1]
            tool_budget = meta[2] if len(meta) >= 3 else None
            used_cnt = int(getattr(self, "_tool_call_counts", {}).get(sid, 0))
            merged_params = dict(params) if isinstance(params, dict) else {}
            tc = dict(merged_params.get("toolCall") or {}) if isinstance(merged_params.get("toolCall"), dict) else {}
            tid = str(tc.get("toolCallId") or "")
            if tid and tid in self._tool_call_meta:
                cached = self._tool_call_meta[tid]
                if not tc.get("title") and cached.get("title"):
                    tc["title"] = cached["title"]
                if (not tc.get("kind") or tc.get("kind") == "other") and cached.get("kind"):
                    tc["kind"] = cached["kind"]
                if not tc.get("rawInput") and cached.get("rawInput"):
                    tc["rawInput"] = cached["rawInput"]
                merged_params["toolCall"] = tc
            result = _decide_acp_permission(perm_mode, ws_dir, merged_params, tool_budget=tool_budget, tool_used=used_cnt)
            opt_id = str(((result.get("outcome") or {}).get("optionId") or "")).lower()
            if "allow" in opt_id:
                if not hasattr(self, "_tool_call_counts"):
                    self._tool_call_counts = {}
                self._tool_call_counts[sid] = used_cnt + 1
            rpc.send_response(req_id, result=result)
            return
        rpc.send_response(req_id, error={"code": -32601, "message": f"Unsupported client method: {method}"})

    def cancel_run(self, run_id):
        if run_id is None:
            return
        with self._listeners_lock:
            sid = self._active_runs.pop(int(run_id), None)
        rpc = self._rpc
        if sid and rpc is not None and rpc.alive:
            try:
                rpc.send_notification("session/cancel", {"sessionId": sid})
            except Exception:
                pass

    def soft_cancel_run(self, run_id):
        """Cancel active ACP prompt while preserving sessionId/KV cache for immediate steering follow-up."""
        if run_id is None:
            return False
        rid = int(run_id)
        with self._listeners_lock:
            sid = self._active_runs.get(rid)
            if not sid:
                return False
            self._soft_steered_runs.add(rid)
        rpc = self._rpc
        if rpc is not None and rpc.alive:
            try:
                rpc.send_notification("session/cancel", {"sessionId": sid})
                _LOG.info("ACP soft-steer cancel sent: run_id=%s session=%s", rid, sid)
                return True
            except Exception:
                pass
        with self._listeners_lock:
            self._soft_steered_runs.discard(rid)
        return False

    def invalidate_session(self, session_key):
        with self._lock:
            self._sessions.pop(session_key, None)

    def complete_turn(
        self,
        binary,
        *,
        messages,
        model="auto",
        workspace_dir="",
        extra_dirs=None,
        images=None,
        latest_images=None,
        session_key=None,
        run_id=None,
        permission_mode="read_only",
        max_tool_calls=None,
        ephemeral=False,
        persisted_session=None,
        on_session_update=None,
        timeout=180.0,
        on_event=None,
    ):
        rpc, init_res = self._ensure_started(binary)
        perm_mode = normalize_permission_mode(permission_mode)
        cwd = str(workspace_dir or "").strip()
        if not cwd or not Path(cwd).is_dir():
            cwd = str(Path.home())

        sys_parts = [str(m.get("content") or "").strip() for m in (messages or []) if m.get("role") == "system"]
        sys_prompt = "\n\n".join(p for p in sys_parts if p)
        conv_msgs = [m for m in (messages or []) if m.get("role") != "system"]

        reused = None
        if session_key and not ephemeral:
            with self._lock:
                cand = self._sessions.get(session_key)
                if (
                    cand
                    and cand.get("workspace_dir") == cwd
                    and len(conv_msgs) > int(cand.get("synced_count", 0))
                    and conv_msgs
                    and conv_msgs[-1].get("role") == "user"
                ):
                    reused = dict(cand)

        if (
            reused is None
            and session_key
            and not ephemeral
            and isinstance(persisted_session, dict)
            and persisted_session.get("external_id")
            and persisted_session.get("workspace_dir") == cwd
            and len(conv_msgs) > int(persisted_session.get("synced_count", 0))
            and conv_msgs
            and conv_msgs[-1].get("role") == "user"
        ):
            caps = init_res.get("agentCapabilities") if isinstance(init_res, dict) else {}
            sess_caps = caps.get("sessionCapabilities") if isinstance(caps, dict) else {}
            can_resume = isinstance(sess_caps, dict) and sess_caps.get("resume") is not None
            can_load = bool(isinstance(caps, dict) and caps.get("loadSession"))
            resume_methods = []
            if can_resume:
                resume_methods.append("session/resume")
            if can_load:
                resume_methods.append("session/load")
            valid_extra = [str(d) for d in (extra_dirs or []) if d and Path(d).is_dir() and str(d) != cwd]
            for r_method in resume_methods:
                try:
                    r_params = {
                        "sessionId": str(persisted_session["external_id"]),
                        "cwd": cwd,
                        "mcpServers": [],
                    }
                    if valid_extra:
                        r_params["additionalDirectories"] = valid_extra
                    resumed = rpc.send_request(r_method, r_params, timeout=20.0)
                    resumed_id = str((resumed or {}).get("sessionId") or persisted_session["external_id"])
                    resumed_model = str(persisted_session.get("model") or "")
                    if isinstance(resumed, dict) and isinstance(resumed.get("models"), dict) and resumed["models"].get("currentModelId"):
                        resumed_model = str(resumed["models"]["currentModelId"])
                    reused = {
                        "session_id": resumed_id,
                        "synced_count": int(persisted_session.get("synced_count", 0)),
                        "workspace_dir": cwd,
                        "model": resumed_model,
                    }
                    _LOG.info("Resumed persisted Antigravity ACP session %s via %s", resumed_id, r_method)
                    break
                except Exception as exc:
                    _LOG.info("Antigravity %s fallback: %s", r_method, exc)

        if on_event:
            on_event({"type": "phase", "phase": "连接模型" if not reused else "读取上下文"})

        if reused:
            session_id = reused["session_id"]
            current_model = reused.get("model") or ""
            prompt_text = str(conv_msgs[-1].get("content") or "").strip()
            send_images = list(latest_images if latest_images is not None else [])
        else:
            effective_sys, latest_prompt, is_handoff = _build_fresh_cli_turn_context(sys_prompt, conv_msgs)
            new_params = {
                "cwd": cwd,
                "mcpServers": [],
            }
            valid_extra = [str(d) for d in (extra_dirs or []) if d and Path(d).is_dir() and str(d) != cwd]
            if valid_extra:
                new_params["additionalDirectories"] = valid_extra
            if effective_sys and self._supports_system_prompt_append(init_res):
                new_params["_meta"] = {"antigravity": {"systemPrompt": {"append": effective_sys}}}
                embedded_sys = ""
            else:
                embedded_sys = effective_sys

            created = rpc.send_request("session/new", new_params, timeout=20.0)
            session_id = str((created or {}).get("sessionId") or "")
            if not session_id:
                raise RuntimeError("Antigravity ACP 未返回 sessionId")
            current_model = ""
            if isinstance(created, dict) and isinstance(created.get("models"), dict):
                current_model = str(created["models"].get("currentModelId") or "")

            if embedded_sys and latest_prompt:
                prompt_text = f"{latest_prompt}\n\n---\n【系统与前情参考】\n{embedded_sys}"
            else:
                prompt_text = latest_prompt or embedded_sys
            # 跨模型接力建新会话时只传本轮新图，绝不重传历史旧截图
            if is_handoff:
                send_images = list(latest_images if latest_images is not None else [])
            else:
                send_images = list(latest_images if latest_images is not None else (images or []))

        desired_model = str(model or "").strip()
        if desired_model and desired_model.lower() not in ("auto", "default") and desired_model != current_model:
            try:
                rpc.send_request(
                    "session/set_model",
                    {"sessionId": session_id, "modelId": desired_model},
                    timeout=10.0,
                )
                current_model = desired_model
            except Exception:
                # Some model aliases may fail set_model; proceed with session default
                pass

        prompt_blocks = [{"type": "text", "text": prompt_text or "请开始处理"}]
        for img_path in send_images[:6]:
            if img_path and Path(img_path).is_file():
                p_obj = Path(img_path)
                try:
                    if p_obj.stat().st_size <= 8 * 1024 * 1024:
                        mime = mimetypes.guess_type(p_obj.name)[0] or "image/png"
                        b64 = base64.b64encode(p_obj.read_bytes()).decode("ascii")
                        prompt_blocks.append({"type": "image", "data": b64, "mimeType": mime})
                except OSError:
                    pass

        reasoning_parts = []
        current_thought_buf = []
        content_parts = []
        trace = []
        tool_index = {}
        started_phase_sent = set()

        def _flush_thought_step():
            seg = "".join(current_thought_buf).strip()
            current_thought_buf.clear()
            if seg:
                trace.append({"type": "reasoning", "text": seg})

        def _on_update(upd):
            kind = str(upd.get("sessionUpdate") or "")
            if kind == "agent_thought_chunk":
                c = upd.get("content")
                delta = str(c.get("text") or "") if isinstance(c, dict) else ""
                if delta:
                    reasoning_parts.append(delta)
                    current_thought_buf.append(delta)
                    if on_event:
                        if "thinking" not in started_phase_sent:
                            started_phase_sent.add("thinking")
                            on_event({"type": "phase", "phase": "深度思考"})
                        on_event({"type": "thinking_delta", "delta": delta})
            elif kind == "agent_message_chunk":
                c = upd.get("content")
                delta = str(c.get("text") or "") if isinstance(c, dict) else ""
                if delta:
                    _flush_thought_step()
                    content_parts.append(delta)
                    if on_event:
                        if "text" not in started_phase_sent:
                            started_phase_sent.add("text")
                            on_event({"type": "phase", "phase": "生成回复"})
                        on_event({"type": "text_delta", "delta": delta})
            elif kind in ("tool_call", "tool_call_update"):
                _flush_thought_step()
                tid = str(upd.get("toolCallId") or "")
                t_kind = str(upd.get("kind") or "").lower()
                raw_title = str(upd.get("title") or upd.get("kind") or "工具调用").strip()
                raw_in = upd.get("rawInput") if isinstance(upd.get("rawInput"), dict) else {}
                desc = str(raw_in.get("description") or raw_in.get("command") or raw_in.get("cmd") or raw_in.get("file_path") or raw_in.get("path") or raw_in.get("pattern") or raw_in.get("query") or "").strip()
                if desc and raw_title.lower() in ("pwsh", "powershell", "bash", "sh", "shell", "exec", "execute", "read", "write", "edit", "grep", "glob", "search", "find", "tool", "工具调用"):
                    title = desc.splitlines()[0].strip()[:240]
                elif desc and len(raw_title) <= 12 and desc not in raw_title:
                    title = f"{raw_title} · {desc.splitlines()[0].strip()}"[:240]
                else:
                    title = raw_title[:240]
                step_type = "command" if (t_kind in ("execute", "command", "bash", "shell") or raw_title.lower() in ("pwsh", "powershell", "bash", "sh", "shell", "exec")) else "tool"
                status = str(upd.get("status") or "").lower()
                detail = _extract_acp_tool_output(upd)
                if not detail and desc and desc != title:
                    detail = desc[:600]
                if tid and tid in tool_index:
                    entry = tool_index[tid]
                    if title and title != "工具调用":
                        entry["title"] = title[:240]
                    if detail:
                        entry["detail"] = detail
                else:
                    entry = {"type": step_type, "title": title[:240], "detail": detail}
                    if tid:
                        tool_index[tid] = entry
                    trace.append(entry)
                if on_event:
                    on_event({"type": "phase", "phase": "调用工具"})
                    on_event({"type": "tool", "tool_type": entry["type"], "tool_id": tid, "title": entry["title"], "detail": entry.get("detail") or "", "status": status or "running"})

        self._session_meta[session_id] = (perm_mode, cwd, max_tool_calls)
        if not hasattr(self, "_tool_call_counts"):
            self._tool_call_counts = {}
        self._tool_call_counts[session_id] = 0
        self._last_activity[session_id] = time.monotonic()
        with self._listeners_lock:
            self._listeners[session_id] = _on_update
            if run_id is not None:
                self._active_runs[int(run_id)] = session_id

        idle_limit = max(300.0, float(timeout))
        max_total = max(1800.0, idle_limit * 5.0)
        try:
            resp = rpc.send_request(
                "session/prompt",
                {"sessionId": session_id, "prompt": prompt_blocks},
                timeout=max_total,
                idle_timeout=idle_limit,
                get_last_activity=lambda: self._last_activity.get(session_id, time.monotonic()),
            )
            # 若模型因某次写/受限工具被拒绝导致首轮未输出正文，则追问一次要求基于已有信息直接输出结论
            is_soft_steered = run_id is not None and int(run_id) in self._soft_steered_runs
            if not is_soft_steered and not "".join(content_parts).strip():
                self._last_activity[session_id] = time.monotonic()
                resp2 = rpc.send_request(
                    "session/prompt",
                    {
                        "sessionId": session_id,
                        "prompt": [{"type": "text", "text": "无需再调用受限命令，请直接根据已获取的工作区信息与上下文输出完整回答。"}],
                    },
                    timeout=max(120.0, float(timeout)),
                    idle_timeout=90.0,
                    get_last_activity=lambda: self._last_activity.get(session_id, time.monotonic()),
                )
                if isinstance(resp2, dict) and resp2.get("usage"):
                    resp = resp2
            usage = _normalize_acp_usage(resp.get("usage")) if isinstance(resp, dict) else {}

            if session_key and not ephemeral:
                saved_meta = {
                    "session_id": session_id,
                    "external_id": session_id,
                    "synced_count": len(conv_msgs) if is_soft_steered else (len(conv_msgs) + 1),
                    "workspace_dir": cwd,
                    "model": current_model,
                }
                with self._lock:
                    self._sessions[session_key] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass

            _flush_thought_step()
            content = "".join(content_parts).strip()
            reasoning = "".join(reasoning_parts).strip()
            out = {"content": content, "usage": usage, "trace": trace}
            if reasoning:
                out["reasoning"] = reasoning
            return out
        except TimeoutError:
            try:
                rpc.send_notification("session/cancel", {"sessionId": session_id})
            except Exception:
                pass
            if session_key:
                self.invalidate_session(session_key)
            with self._lock:
                if self._rpc is rpc:
                    self._rpc.close()
                    self._rpc = None
                    self._sessions.clear()
            raise
        except Exception:
            was_soft = run_id is not None and int(run_id) in self._soft_steered_runs
            if was_soft and session_key and not ephemeral:
                saved_meta = {
                    "session_id": session_id,
                    "external_id": session_id,
                    "synced_count": len(conv_msgs),
                    "workspace_dir": cwd,
                    "model": current_model,
                }
                with self._lock:
                    self._sessions[session_key] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass
            elif session_key:
                self.invalidate_session(session_key)
            raise
        finally:
            with self._listeners_lock:
                self._listeners.pop(session_id, None)
                if run_id is not None:
                    self._active_runs.pop(int(run_id), None)
                    self._soft_steered_runs.discard(int(run_id))
            self._last_activity.pop(session_id, None)

    def shutdown(self):
        with self._lock:
            if self._rpc is not None:
                self._rpc.close()
                self._rpc = None
            self._sessions.clear()


class DshAcpPool:
    """Persistent `dsh --profile acp` JSON-RPC client for DeepSeek Harness with full built-in plugins."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rpc = None
        self._binary = None
        self._sessions = {}  # session_key -> {"session_id", "synced_count", "workspace_dir", "model_value", "model_options", "mode_cfg"}
        self._session_meta = {}  # session_id -> (permission_mode, workspace_dir)
        self._last_activity = {}  # session_id -> monotonic timestamp
        self._tool_call_meta = {}  # toolCallId -> {"title", "kind", "rawInput"}
        self._listeners_lock = threading.Lock()
        self._listeners = {}  # session_id -> callback(update_dict)
        self._active_runs = {}  # run_id -> session_id
        self._soft_steered_runs = set()

    def _ensure_started(self, binary):
        with self._lock:
            if self._rpc is not None and self._rpc.alive and self._binary == binary:
                return self._rpc
            if self._rpc is not None:
                self._rpc.close()
                self._rpc = None
            self._sessions.clear()
            rpc = _JsonRpcProcess(
                [binary, "--profile", "acp"],
                on_notification=self._handle_notification,
                on_server_request=self._handle_server_request,
            )
            try:
                rpc.send_request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientInfo": {"name": "ai-workbench", "version": "2.4"},
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                        },
                    },
                    timeout=35.0,
                )
            except Exception:
                rpc.close()
                raise
            self._rpc = rpc
            self._binary = binary
            return rpc

    def _handle_notification(self, method, params):
        if method != "session/update" or not isinstance(params, dict):
            return
        sid = str(params.get("sessionId") or "")
        upd = params.get("update")
        if not sid or not isinstance(upd, dict):
            return
        self._last_activity[sid] = time.monotonic()
        if str(upd.get("sessionUpdate") or "") == "tool_call":
            tid = str(upd.get("toolCallId") or "")
            if tid:
                self._tool_call_meta[tid] = {
                    "title": upd.get("title") or "",
                    "kind": upd.get("kind") or "",
                    "rawInput": upd.get("rawInput") if isinstance(upd.get("rawInput"), dict) else {},
                }
                if len(self._tool_call_meta) > 200:
                    self._tool_call_meta.pop(next(iter(self._tool_call_meta)))
        with self._listeners_lock:
            cb = self._listeners.get(sid)
        if cb is not None:
            try:
                cb(upd)
            except Exception:
                pass

    def _handle_server_request(self, req_id, method, params):
        rpc = self._rpc
        if rpc is None:
            return
        if method == "session/request_permission":
            sid = str((params or {}).get("sessionId") or "") if isinstance(params, dict) else ""
            if sid:
                self._last_activity[sid] = time.monotonic()
            meta = self._session_meta.get(sid, ("read_only", "", None))
            perm_mode, ws_dir = meta[0], meta[1]
            tool_budget = meta[2] if len(meta) >= 3 else None
            used_cnt = int(getattr(self, "_tool_call_counts", {}).get(sid, 0))
            merged_params = dict(params) if isinstance(params, dict) else {}
            tc = dict(merged_params.get("toolCall") or {}) if isinstance(merged_params.get("toolCall"), dict) else {}
            tid = str(tc.get("toolCallId") or "")
            if tid and tid in self._tool_call_meta:
                cached = self._tool_call_meta[tid]
                if not tc.get("title") and cached.get("title"):
                    tc["title"] = cached["title"]
                if (not tc.get("kind") or tc.get("kind") == "other") and cached.get("kind"):
                    tc["kind"] = cached["kind"]
                if not tc.get("rawInput") and cached.get("rawInput"):
                    tc["rawInput"] = cached["rawInput"]
                merged_params["toolCall"] = tc
            result = _decide_acp_permission(perm_mode, ws_dir, merged_params, tool_budget=tool_budget, tool_used=used_cnt)
            opt_id = str(((result.get("outcome") or {}).get("optionId") or "")).lower()
            if "allow" in opt_id:
                if not hasattr(self, "_tool_call_counts"):
                    self._tool_call_counts = {}
                self._tool_call_counts[sid] = used_cnt + 1
            rpc.send_response(req_id, result=result)
            return
        rpc.send_response(req_id, error={"code": -32601, "message": f"Unsupported client method: {method}"})

    def _extract_mode_config(self, created_res):
        cfg_opts = created_res.get("configOptions") if isinstance(created_res, dict) else None
        if not isinstance(cfg_opts, list):
            return None
        for cfg in cfg_opts:
            if not isinstance(cfg, dict):
                continue
            cid = str(cfg.get("id") or "")
            cat = str(cfg.get("category") or "")
            if cat == "mode" or cid in ("mode", "permission", "permissionMode"):
                vals = []
                for entry in cfg.get("options") or []:
                    if isinstance(entry, dict) and entry.get("value"):
                        vals.append(str(entry["value"]))
                return {"id": cid, "current": str(cfg.get("currentValue") or ""), "values": vals}
        return None

    def _extract_model_options(self, created_res):
        """Extract available model option values from dsh session/new configOptions."""
        out = []
        current_val = ""
        cfg_opts = created_res.get("configOptions") if isinstance(created_res, dict) else None
        if not isinstance(cfg_opts, list):
            return current_val, out
        for cfg in cfg_opts:
            if not isinstance(cfg, dict) or cfg.get("id") != "model":
                continue
            current_val = str(cfg.get("currentValue") or "")
            for entry in cfg.get("options") or []:
                if not isinstance(entry, dict):
                    continue
                if isinstance(entry.get("options"), list):
                    grp = str(entry.get("group") or "")
                    for sub in entry["options"]:
                        if isinstance(sub, dict) and sub.get("value"):
                            out.append((grp, str(sub["value"]), str(sub.get("name") or "")))
                elif entry.get("value"):
                    out.append(("", str(entry["value"]), str(entry.get("name") or "")))
        return current_val, out

    def _resolve_model_value(self, desired_model, model_options):
        desired = str(desired_model or "").strip().lower()
        if not desired or desired in ("auto", "default"):
            return ""
        # Prefer deepseek-account if user signed in via DSH account, then deepseek-official
        scored = []
        for grp, val, name in model_options:
            val_low = val.lower()
            name_low = name.lower()
            if f'"{desired}"' in val_low or val_low == desired or name_low == desired:
                prio = 0 if "deepseek-account" in grp.lower() else 1 if "deepseek-official" in grp.lower() else 2
                scored.append((prio, val))
        if scored:
            scored.sort(key=lambda x: x[0])
            return scored[0][1]
        return ""

    def cancel_run(self, run_id):
        if run_id is None:
            return
        with self._listeners_lock:
            sid = self._active_runs.pop(int(run_id), None)
        rpc = self._rpc
        if sid and rpc is not None and rpc.alive:
            try:
                rpc.send_notification("session/cancel", {"sessionId": sid})
            except Exception:
                pass

    def soft_cancel_run(self, run_id):
        """Cancel active ACP prompt while preserving sessionId/KV cache for immediate steering follow-up."""
        if run_id is None:
            return False
        rid = int(run_id)
        with self._listeners_lock:
            sid = self._active_runs.get(rid)
            if not sid:
                return False
            self._soft_steered_runs.add(rid)
        rpc = self._rpc
        if rpc is not None and rpc.alive:
            try:
                rpc.send_notification("session/cancel", {"sessionId": sid})
                _LOG.info("ACP soft-steer cancel sent: run_id=%s session=%s", rid, sid)
                return True
            except Exception:
                pass
        with self._listeners_lock:
            self._soft_steered_runs.discard(rid)
        return False

    def invalidate_session(self, session_key):
        with self._lock:
            self._sessions.pop(session_key, None)

    def complete_turn(
        self,
        binary,
        *,
        messages,
        model="deepseek-flash",
        workspace_dir="",
        session_key=None,
        run_id=None,
        permission_mode="read_only",
        max_tool_calls=None,
        ephemeral=False,
        persisted_session=None,
        on_session_update=None,
        timeout=180.0,
        on_event=None,
    ):
        rpc = self._ensure_started(binary)
        perm_mode = normalize_permission_mode(permission_mode)
        cwd = str(workspace_dir or "").strip()
        if not cwd or not Path(cwd).is_dir():
            cwd = str(Path.home())

        sys_parts = [str(m.get("content") or "").strip() for m in (messages or []) if m.get("role") == "system"]
        sys_prompt = "\n\n".join(p for p in sys_parts if p)
        conv_msgs = [m for m in (messages or []) if m.get("role") != "system"]

        reused = None
        if session_key and not ephemeral:
            with self._lock:
                cand = self._sessions.get(session_key)
                if (
                    cand
                    and cand.get("workspace_dir") == cwd
                    and len(conv_msgs) > int(cand.get("synced_count", 0))
                    and conv_msgs
                    and conv_msgs[-1].get("role") == "user"
                ):
                    reused = dict(cand)

        if (
            reused is None
            and session_key
            and not ephemeral
            and isinstance(persisted_session, dict)
            and persisted_session.get("external_id")
            and persisted_session.get("workspace_dir") == cwd
            and len(conv_msgs) > int(persisted_session.get("synced_count", 0))
            and conv_msgs
            and conv_msgs[-1].get("role") == "user"
        ):
            for r_method in ("session/resume", "session/load"):
                try:
                    resumed = rpc.send_request(
                        r_method,
                        {"sessionId": str(persisted_session["external_id"]), "cwd": cwd, "mcpServers": []},
                        timeout=25.0,
                    )
                    resumed_id = str((resumed or {}).get("sessionId") or persisted_session["external_id"])
                    r_val, r_opts = self._extract_model_options(resumed)
                    r_mode = self._extract_mode_config(resumed)
                    reused = {
                        "session_id": resumed_id,
                        "synced_count": int(persisted_session.get("synced_count", 0)),
                        "workspace_dir": cwd,
                        "model_value": r_val or persisted_session.get("model_value") or "",
                        "model_options": r_opts or persisted_session.get("model_options") or [],
                        "mode_cfg": r_mode or persisted_session.get("mode_cfg"),
                    }
                    _LOG.info("Resumed persisted DSH ACP session %s via %s", resumed_id, r_method)
                    break
                except Exception as exc:
                    _LOG.info("DSH %s fallback: %s", r_method, exc)

        if on_event:
            on_event({"type": "phase", "phase": "连接模型" if not reused else "读取上下文"})

        if reused:
            session_id = reused["session_id"]
            current_val = reused.get("model_value") or ""
            model_options = reused.get("model_options") or []
            mode_cfg = reused.get("mode_cfg")
            prompt_text = str(conv_msgs[-1].get("content") or "").strip()
        else:
            created = rpc.send_request("session/new", {"cwd": cwd, "mcpServers": []}, timeout=35.0)
            session_id = str((created or {}).get("sessionId") or "")
            if not session_id:
                raise RuntimeError("DeepSeek Harness ACP 未返回 sessionId")
            current_val, model_options = self._extract_model_options(created)
            mode_cfg = self._extract_mode_config(created)

            effective_sys, latest_prompt, _ = _build_fresh_cli_turn_context(sys_prompt, conv_msgs)
            if effective_sys and latest_prompt:
                prompt_text = f"{latest_prompt}\n\n---\n【系统与前情参考】\n{effective_sys}"
            else:
                prompt_text = latest_prompt or effective_sys

        target_val = self._resolve_model_value(model, model_options)
        if target_val and target_val != current_val:
            try:
                rpc.send_request(
                    "session/set_config_option",
                    {"sessionId": session_id, "configId": "model", "value": target_val},
                    timeout=10.0,
                )
                current_val = target_val
            except Exception:
                pass

        if isinstance(mode_cfg, dict) and mode_cfg.get("id") and mode_cfg.get("values"):
            desired_preset = _codex_sandbox_for_mode(perm_mode)
            if desired_preset in mode_cfg["values"] and desired_preset != mode_cfg.get("current"):
                try:
                    rpc.send_request(
                        "session/set_config_option",
                        {"sessionId": session_id, "configId": mode_cfg["id"], "value": desired_preset},
                        timeout=10.0,
                    )
                    mode_cfg = dict(mode_cfg, current=desired_preset)
                except Exception:
                    pass

        reasoning_parts = []
        current_thought_buf = []
        content_parts = []
        trace = []
        tool_index = {}
        started_phase_sent = set()
        usage_used_tokens = 0

        def _flush_thought_step():
            seg = "".join(current_thought_buf).strip()
            current_thought_buf.clear()
            if seg:
                trace.append({"type": "reasoning", "text": seg})

        def _on_update(upd):
            nonlocal usage_used_tokens
            kind = str(upd.get("sessionUpdate") or "")
            if kind == "agent_thought_chunk":
                c = upd.get("content")
                delta = str(c.get("text") or "") if isinstance(c, dict) else ""
                if delta:
                    reasoning_parts.append(delta)
                    current_thought_buf.append(delta)
                    if on_event:
                        if "thinking" not in started_phase_sent:
                            started_phase_sent.add("thinking")
                            on_event({"type": "phase", "phase": "深度思考"})
                        on_event({"type": "thinking_delta", "delta": delta})
            elif kind == "agent_message_chunk":
                c = upd.get("content")
                delta = str(c.get("text") or "") if isinstance(c, dict) else ""
                if delta:
                    _flush_thought_step()
                    content_parts.append(delta)
                    if on_event:
                        if "text" not in started_phase_sent:
                            started_phase_sent.add("text")
                            on_event({"type": "phase", "phase": "生成回复"})
                        on_event({"type": "text_delta", "delta": delta})
            elif kind in ("tool_call", "tool_call_update"):
                _flush_thought_step()
                tid = str(upd.get("toolCallId") or "")
                t_kind = str(upd.get("kind") or "").lower()
                raw_title = str(upd.get("title") or upd.get("kind") or "工具调用").strip()
                raw_in = upd.get("rawInput") if isinstance(upd.get("rawInput"), dict) else {}
                desc = str(raw_in.get("description") or raw_in.get("command") or raw_in.get("cmd") or raw_in.get("file_path") or raw_in.get("path") or raw_in.get("pattern") or raw_in.get("query") or "").strip()
                if desc and raw_title.lower() in ("pwsh", "powershell", "bash", "sh", "shell", "exec", "execute", "read", "write", "edit", "grep", "glob", "search", "find", "tool", "工具调用"):
                    title = desc.splitlines()[0].strip()[:240]
                elif desc and len(raw_title) <= 12 and desc not in raw_title:
                    title = f"{raw_title} · {desc.splitlines()[0].strip()}"[:240]
                else:
                    title = raw_title[:240]
                step_type = "command" if (t_kind in ("execute", "command", "bash", "shell") or raw_title.lower() in ("pwsh", "powershell", "bash", "sh", "shell", "exec")) else "tool"
                status = str(upd.get("status") or "").lower()
                detail = _extract_acp_tool_output(upd)
                if not detail and desc and desc != title:
                    detail = desc[:600]
                if tid and tid in tool_index:
                    entry = tool_index[tid]
                    if title and title != "工具调用":
                        entry["title"] = title[:240]
                    if detail:
                        entry["detail"] = detail
                else:
                    entry = {"type": step_type, "title": title[:240], "detail": detail}
                    if tid:
                        tool_index[tid] = entry
                    trace.append(entry)
                if on_event:
                    on_event({"type": "phase", "phase": "调用工具"})
                    on_event({"type": "tool", "tool_type": entry["type"], "tool_id": tid, "title": entry["title"], "detail": entry.get("detail") or "", "status": status or "running"})
            elif kind == "usage_update":
                try:
                    used = int(upd.get("used") or 0)
                    if used > 0:
                        usage_used_tokens = used
                except (TypeError, ValueError):
                    pass

        self._session_meta[session_id] = (perm_mode, cwd, max_tool_calls)
        if not hasattr(self, "_tool_call_counts"):
            self._tool_call_counts = {}
        self._tool_call_counts[session_id] = 0
        self._last_activity[session_id] = time.monotonic()
        with self._listeners_lock:
            self._listeners[session_id] = _on_update
            if run_id is not None:
                self._active_runs[int(run_id)] = session_id

        idle_limit = max(300.0, float(timeout))
        max_total = max(1800.0, idle_limit * 5.0)
        try:
            resp = rpc.send_request(
                "session/prompt",
                {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt_text or "请开始处理"}]},
                timeout=max_total,
                idle_timeout=idle_limit,
                get_last_activity=lambda: self._last_activity.get(session_id, time.monotonic()),
            )
            is_soft_steered = run_id is not None and int(run_id) in self._soft_steered_runs
            if not is_soft_steered and not "".join(content_parts).strip():
                self._last_activity[session_id] = time.monotonic()
                resp2 = rpc.send_request(
                    "session/prompt",
                    {
                        "sessionId": session_id,
                        "prompt": [{"type": "text", "text": "无需再调用受限或超额工具，请直接根据已有信息输出完整答复。"}],
                    },
                    timeout=max(120.0, float(timeout)),
                    idle_timeout=90.0,
                    get_last_activity=lambda: self._last_activity.get(session_id, time.monotonic()),
                )
                if isinstance(resp2, dict) and resp2.get("usage"):
                    resp = resp2
            usage = {}
            if isinstance(resp, dict) and isinstance(resp.get("usage"), dict):
                u = resp["usage"]
                usage = {
                    "input_tokens": int(u.get("inputTokens") or u.get("input_tokens") or 0),
                    "cached_input_tokens": int(u.get("cachedReadTokens") or u.get("cached_read_tokens") or 0),
                    "output_tokens": int(u.get("outputTokens") or u.get("output_tokens") or 0),
                    "reasoning_tokens": int(u.get("thoughtTokens") or u.get("thought_tokens") or 0),
                    "total_tokens": int(u.get("totalTokens") or u.get("total_tokens") or 0),
                }
            elif usage_used_tokens > 0:
                usage = {"total_tokens": usage_used_tokens}

            if session_key and not ephemeral:
                saved_meta = {
                    "session_id": session_id,
                    "external_id": session_id,
                    "synced_count": len(conv_msgs) if is_soft_steered else (len(conv_msgs) + 1),
                    "workspace_dir": cwd,
                    "model_value": current_val,
                    "model_options": model_options,
                    "mode_cfg": mode_cfg,
                }
                with self._lock:
                    self._sessions[session_key] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass

            _flush_thought_step()
            content = "".join(content_parts).strip()
            reasoning = "".join(reasoning_parts).strip()
            out = {"content": content, "usage": usage, "trace": trace}
            if reasoning:
                out["reasoning"] = reasoning
            return out
        except TimeoutError:
            # 主动向 ACP 发送 session/cancel，并回收卡死的子进程防止后续会话被占坑卡死
            try:
                rpc.send_notification("session/cancel", {"sessionId": session_id})
            except Exception:
                pass
            if session_key:
                self.invalidate_session(session_key)
            with self._lock:
                if self._rpc is rpc:
                    self._rpc.close()
                    self._rpc = None
                    self._sessions.clear()
            raise
        except Exception:
            was_soft = run_id is not None and int(run_id) in self._soft_steered_runs
            if was_soft and session_key and not ephemeral:
                saved_meta = {
                    "session_id": session_id,
                    "external_id": session_id,
                    "synced_count": len(conv_msgs),
                    "workspace_dir": cwd,
                    "model_value": current_val,
                    "model_options": model_options,
                    "mode_cfg": mode_cfg,
                }
                with self._lock:
                    self._sessions[session_key] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass
            elif session_key:
                self.invalidate_session(session_key)
            raise
        finally:
            with self._listeners_lock:
                self._listeners.pop(session_id, None)
                if run_id is not None:
                    self._active_runs.pop(int(run_id), None)
                    self._soft_steered_runs.discard(int(run_id))
            self._last_activity.pop(session_id, None)

    def shutdown(self):
        with self._lock:
            if self._rpc is not None:
                self._rpc.close()
                self._rpc = None
            self._sessions.clear()


class GenericAcpPool:
    """Standards-compliant ACP JSON-RPC client pool supporting any third-party ACP CLI agent."""

    def __init__(self):
        self._lock = threading.Lock()
        self._procs = {}  # cmd_key -> _JsonRpcProcess
        self._sessions = {}  # (cmd_key, session_key) -> {"session_id", "synced_count", "workspace_dir"}
        self._session_meta = {}  # session_id -> (permission_mode, workspace_dir, max_tool_calls)
        self._tool_call_counts = {}
        self._tool_call_meta = {}
        self._last_activity = {}
        self._listeners_lock = threading.Lock()
        self._listeners = {}  # session_id -> callback(update_dict)
        self._active_runs = {}  # run_id -> (cmd_key, session_id)
        self._soft_steered_runs = set()

    def _ensure_started(self, cmd_argv):
        argv = [str(x) for x in (cmd_argv or []) if str(x).strip()]
        if not argv:
            raise RuntimeError("未配置 ACP Agent 启动命令")
        cmd_key = "\x00".join(argv)
        with self._lock:
            existing = self._procs.get(cmd_key)
            if existing is not None and existing.alive:
                return cmd_key, existing
            if existing is not None:
                existing.close()
                self._procs.pop(cmd_key, None)
            rpc = _JsonRpcProcess(
                argv,
                on_notification=self._handle_notification,
                on_server_request=lambda req_id, m, p, ck=cmd_key: self._handle_server_request(ck, req_id, m, p),
            )
            try:
                rpc.send_request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientInfo": {"name": "ai-workbench", "version": "3.0"},
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                        },
                    },
                    timeout=25.0,
                )
            except Exception:
                rpc.close()
                raise
            self._procs[cmd_key] = rpc
            _LOG.info("Started generic ACP agent: %s", argv[0])
            return cmd_key, rpc

    def _handle_notification(self, method, params):
        if method != "session/update" or not isinstance(params, dict):
            return
        sid = str(params.get("sessionId") or "")
        upd = params.get("update")
        if not sid or not isinstance(upd, dict):
            return
        self._last_activity[sid] = time.monotonic()
        if str(upd.get("sessionUpdate") or "") == "tool_call":
            tid = str(upd.get("toolCallId") or "")
            if tid:
                self._tool_call_meta[tid] = {
                    "title": upd.get("title") or "",
                    "kind": upd.get("kind") or "",
                    "rawInput": upd.get("rawInput") if isinstance(upd.get("rawInput"), dict) else {},
                }
                if len(self._tool_call_meta) > 200:
                    self._tool_call_meta.pop(next(iter(self._tool_call_meta)))
        with self._listeners_lock:
            cb = self._listeners.get(sid)
        if cb is not None:
            try:
                cb(upd)
            except Exception:
                pass

    def _handle_server_request(self, cmd_key, req_id, method, params):
        rpc = self._procs.get(cmd_key)
        if rpc is None:
            return
        if method == "session/request_permission":
            sid = str((params or {}).get("sessionId") or "") if isinstance(params, dict) else ""
            if sid:
                self._last_activity[sid] = time.monotonic()
            meta = self._session_meta.get(sid, ("read_only", "", None))
            perm_mode, ws_dir, tool_budget = meta[0], meta[1], (meta[2] if len(meta) >= 3 else None)
            used_cnt = int(self._tool_call_counts.get(sid, 0))
            merged = dict(params) if isinstance(params, dict) else {}
            tc = dict(merged.get("toolCall") or {}) if isinstance(merged.get("toolCall"), dict) else {}
            tid = str(tc.get("toolCallId") or "")
            if tid and tid in self._tool_call_meta:
                cached = self._tool_call_meta[tid]
                if not tc.get("title") and cached.get("title"):
                    tc["title"] = cached["title"]
                if (not tc.get("kind") or tc.get("kind") == "other") and cached.get("kind"):
                    tc["kind"] = cached["kind"]
                if not tc.get("rawInput") and cached.get("rawInput"):
                    tc["rawInput"] = cached["rawInput"]
                merged["toolCall"] = tc
            result = _decide_acp_permission(perm_mode, ws_dir, merged, tool_budget=tool_budget, tool_used=used_cnt)
            opt_id = str(((result.get("outcome") or {}).get("optionId") or "")).lower()
            if "allow" in opt_id:
                self._tool_call_counts[sid] = used_cnt + 1
            rpc.send_response(req_id, result=result)
            return
        rpc.send_response(req_id, error={"code": -32601, "message": f"Unsupported client method: {method}"})

    def cancel_run(self, run_id):
        if run_id is None:
            return
        with self._listeners_lock:
            active = self._active_runs.pop(int(run_id), None)
        if not active:
            return
        cmd_key, sid = active
        rpc = self._procs.get(cmd_key)
        if sid and rpc is not None and rpc.alive:
            try:
                rpc.send_notification("session/cancel", {"sessionId": sid})
            except Exception:
                pass

    def soft_cancel_run(self, run_id):
        """Cancel active generic ACP prompt while preserving sessionId for steering follow-up."""
        if run_id is None:
            return False
        rid = int(run_id)
        with self._listeners_lock:
            active = self._active_runs.get(rid)
            if not active:
                return False
            self._soft_steered_runs.add(rid)
        cmd_key, sid = active
        rpc = self._procs.get(cmd_key)
        if sid and rpc is not None and rpc.alive:
            try:
                rpc.send_notification("session/cancel", {"sessionId": sid})
                _LOG.info("Generic ACP soft-steer cancel sent: run_id=%s session=%s", rid, sid)
                return True
            except Exception:
                pass
        with self._listeners_lock:
            self._soft_steered_runs.discard(rid)
        return False

    def invalidate_session(self, session_key):
        with self._lock:
            for k in [k for k in self._sessions if k[1] == session_key]:
                self._sessions.pop(k, None)

    def complete_turn(
        self,
        cmd_argv,
        *,
        messages,
        model="auto",
        workspace_dir="",
        session_key=None,
        run_id=None,
        permission_mode="read_only",
        max_tool_calls=None,
        ephemeral=False,
        persisted_session=None,
        on_session_update=None,
        timeout=180.0,
        on_event=None,
    ):
        cmd_key, rpc = self._ensure_started(cmd_argv)
        perm_mode = normalize_permission_mode(permission_mode)
        cwd = str(workspace_dir or "").strip()
        if not cwd or not Path(cwd).is_dir():
            cwd = str(Path.home())

        sys_parts = [str(m.get("content") or "").strip() for m in (messages or []) if m.get("role") == "system"]
        sys_prompt = "\n\n".join(p for p in sys_parts if p)
        conv_msgs = [m for m in (messages or []) if m.get("role") != "system"]

        reused = None
        if session_key and not ephemeral:
            with self._lock:
                cand = self._sessions.get((cmd_key, session_key))
                if (
                    cand
                    and cand.get("workspace_dir") == cwd
                    and len(conv_msgs) > int(cand.get("synced_count", 0))
                    and conv_msgs
                    and conv_msgs[-1].get("role") == "user"
                ):
                    reused = dict(cand)

        if (
            reused is None
            and session_key
            and not ephemeral
            and isinstance(persisted_session, dict)
            and persisted_session.get("external_id")
            and persisted_session.get("workspace_dir") == cwd
            and len(conv_msgs) > int(persisted_session.get("synced_count", 0))
            and conv_msgs
            and conv_msgs[-1].get("role") == "user"
        ):
            for r_method in ("session/resume", "session/load"):
                try:
                    resumed = rpc.send_request(
                        r_method,
                        {"sessionId": str(persisted_session["external_id"]), "cwd": cwd, "mcpServers": []},
                        timeout=20.0,
                    )
                    resumed_id = str((resumed or {}).get("sessionId") or persisted_session["external_id"])
                    reused = {
                        "session_id": resumed_id,
                        "synced_count": int(persisted_session.get("synced_count", 0)),
                        "workspace_dir": cwd,
                    }
                    _LOG.info("Resumed persisted generic ACP session %s via %s", resumed_id, r_method)
                    break
                except Exception:
                    continue

        if on_event:
            on_event({"type": "phase", "phase": "连接模型" if not reused else "读取上下文"})

        if reused:
            session_id = reused["session_id"]
            prompt_text = str(conv_msgs[-1].get("content") or "").strip()
        else:
            created = rpc.send_request("session/new", {"cwd": cwd, "mcpServers": []}, timeout=30.0)
            session_id = str((created or {}).get("sessionId") or "")
            if not session_id:
                raise RuntimeError("ACP Agent 未返回 sessionId")
            if model and str(model).lower() not in ("auto", "default"):
                try:
                    rpc.send_request("session/set_model", {"sessionId": session_id, "modelId": str(model)}, timeout=8.0)
                except Exception:
                    pass
            effective_sys, latest_prompt, _ = _build_fresh_cli_turn_context(sys_prompt, conv_msgs)
            if effective_sys and latest_prompt:
                prompt_text = f"{latest_prompt}\n\n---\n【系统与前情参考】\n{effective_sys}"
            else:
                prompt_text = latest_prompt or effective_sys

        reasoning_parts = []
        current_thought_buf = []
        content_parts = []
        trace = []
        tool_index = {}
        started_phase_sent = set()

        def _flush_thought():
            seg = "".join(current_thought_buf).strip()
            current_thought_buf.clear()
            if seg:
                trace.append({"type": "reasoning", "text": seg})

        def _on_update(upd):
            kind = str(upd.get("sessionUpdate") or "")
            if kind == "agent_thought_chunk":
                c = upd.get("content")
                delta = str(c.get("text") or "") if isinstance(c, dict) else ""
                if delta:
                    reasoning_parts.append(delta)
                    current_thought_buf.append(delta)
                    if on_event:
                        if "thinking" not in started_phase_sent:
                            started_phase_sent.add("thinking")
                            on_event({"type": "phase", "phase": "深度思考"})
                        on_event({"type": "thinking_delta", "delta": delta})
            elif kind == "agent_message_chunk":
                c = upd.get("content")
                delta = str(c.get("text") or "") if isinstance(c, dict) else ""
                if delta:
                    _flush_thought()
                    content_parts.append(delta)
                    if on_event:
                        if "text" not in started_phase_sent:
                            started_phase_sent.add("text")
                            on_event({"type": "phase", "phase": "生成回复"})
                        on_event({"type": "text_delta", "delta": delta})
            elif kind in ("tool_call", "tool_call_update"):
                _flush_thought()
                tid = str(upd.get("toolCallId") or "")
                title = str(upd.get("title") or upd.get("kind") or "工具调用").strip()[:240]
                detail = _extract_acp_tool_output(upd)
                status = str(upd.get("status") or "running").lower()
                if tid and tid in tool_index:
                    entry = tool_index[tid]
                    if detail:
                        entry["detail"] = detail
                else:
                    entry = {"type": "tool", "title": title, "detail": detail}
                    if tid:
                        tool_index[tid] = entry
                    trace.append(entry)
                if on_event:
                    on_event({"type": "phase", "phase": "调用工具"})
                    on_event({"type": "tool", "tool_type": "tool", "tool_id": tid, "title": entry["title"], "detail": entry.get("detail") or "", "status": status})

        self._session_meta[session_id] = (perm_mode, cwd, max_tool_calls)
        self._tool_call_counts[session_id] = 0
        self._last_activity[session_id] = time.monotonic()
        with self._listeners_lock:
            self._listeners[session_id] = _on_update
            if run_id is not None:
                self._active_runs[int(run_id)] = (cmd_key, session_id)

        idle_limit = max(300.0, float(timeout))
        max_total = max(1800.0, idle_limit * 4.0)
        try:
            resp = rpc.send_request(
                "session/prompt",
                {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt_text or "请开始处理"}]},
                timeout=max_total,
                idle_timeout=idle_limit,
                get_last_activity=lambda: self._last_activity.get(session_id, time.monotonic()),
            )
            is_soft_steered = run_id is not None and int(run_id) in self._soft_steered_runs
            usage = _normalize_acp_usage(resp.get("usage")) if isinstance(resp, dict) else {}
            if session_key and not ephemeral:
                saved_meta = {
                    "session_id": session_id,
                    "external_id": session_id,
                    "synced_count": len(conv_msgs) if is_soft_steered else (len(conv_msgs) + 1),
                    "workspace_dir": cwd,
                }
                with self._lock:
                    self._sessions[(cmd_key, session_key)] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass
            _flush_thought()
            out = {"content": "".join(content_parts).strip(), "usage": usage, "trace": trace}
            reasoning = "".join(reasoning_parts).strip()
            if reasoning:
                out["reasoning"] = reasoning
            return out
        except TimeoutError:
            try:
                rpc.send_notification("session/cancel", {"sessionId": session_id})
            except Exception:
                pass
            if session_key:
                self.invalidate_session(session_key)
            raise
        except Exception:
            was_soft = run_id is not None and int(run_id) in self._soft_steered_runs
            if was_soft and session_key and not ephemeral:
                saved_meta = {
                    "session_id": session_id,
                    "external_id": session_id,
                    "synced_count": len(conv_msgs),
                    "workspace_dir": cwd,
                }
                with self._lock:
                    self._sessions[(cmd_key, session_key)] = saved_meta
                if callable(on_session_update):
                    try:
                        on_session_update(saved_meta)
                    except Exception:
                        pass
            elif session_key:
                self.invalidate_session(session_key)
            raise
        finally:
            with self._listeners_lock:
                self._listeners.pop(session_id, None)
                if run_id is not None:
                    self._active_runs.pop(int(run_id), None)
                    self._soft_steered_runs.discard(int(run_id))
            self._last_activity.pop(session_id, None)

    def shutdown(self):
        with self._lock:
            for rpc in list(self._procs.values()):
                try:
                    rpc.close()
                except Exception:
                    pass
            self._procs.clear()
            self._sessions.clear()


CODEX_POOL = CodexAppServerPool()
AGY_POOL = AgyAcpPool()
DSH_POOL = DshAcpPool()
GENERIC_ACP_POOL = GenericAcpPool()


def steer_active_cli_run(run_id, text):
    """Attempt native steer (Codex turn/steer) or soft-steer cancel (ACP preserving sessionId).

    Returns ``"codex_active"``, ``"acp_soft"``, or ``None``.
    """
    if CODEX_POOL.steer_run(run_id, text):
        return "codex_active"
    for pool in (AGY_POOL, DSH_POOL, GENERIC_ACP_POOL):
        if pool.soft_cancel_run(run_id):
            return "acp_soft"
    return None


def shutdown_cli_sessions():
    CODEX_POOL.shutdown()
    AGY_POOL.shutdown()
    DSH_POOL.shutdown()
    GENERIC_ACP_POOL.shutdown()


atexit.register(shutdown_cli_sessions)
