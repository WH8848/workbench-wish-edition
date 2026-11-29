import json
import mimetypes
import queue
import re
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from checkpoints import capture_checkpoint, get_project_memory_prompt
from cli_sessions import AGY_POOL, CODEX_POOL, DSH_POOL, GENERIC_ACP_POOL, shutdown_cli_sessions, steer_active_cli_run
from extensions import get_enabled_rules_prompt, get_enabled_skills_prompt
from notifier import APP_NAME, notify_windows
from observability import get_logger
from providers import HTTPProvider, ProviderError, get_provider_capabilities, provider_for

_LOG = get_logger("engine")
from storage import compute_compaction_threshold, estimate_tokens
from workspace_tools import get_workspace_tool_schemas, normalize_permission_mode


PERMISSION_PROMPT_HINTS = {
    "read_only": "当前权限模式：【仅可查看】（仅允许读取文件、搜索与只读 Git/状态查询，严禁修改文件或执行写命令）。",
    "workspace_write": "当前权限模式：【工作区内修改】（允许读取、搜索、在当前工作区目录内创建/编辑文件及在工作区内运行构建或测试命令，禁止越出工作区）。",
    "full_access": "当前权限模式：【完全权限】（允许读写文件及执行命令以端到端完成任务与验证）。",
}


class EventHub:
    """Thread-safe in-memory pub/sub hub backing GET /api/events SSE streams."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subs = set()
        self._closed = False

    def subscribe(self):
        q = queue.Queue(maxsize=2048)
        with self._lock:
            if self._closed:
                q.put_nowait(None)
                return q
            self._subs.add(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._subs.discard(q)

    def publish(self, event_type, data):
        item = (str(event_type), data)
        with self._lock:
            if self._closed or not self._subs:
                return
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(item)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(item)
                except queue.Full:
                    pass

    def close(self):
        with self._lock:
            self._closed = True
            subs = list(self._subs)
            self._subs.clear()
        for q in subs:
            try:
                q.put_nowait(None)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(None)
                except Exception:
                    pass


def _extract_streaming_json_content(raw_text):
    """Incrementally extract the unescaped string value of `"content": "..."` from partial JSON."""
    if not raw_text:
        return ""
    m = re.search(r'"content"\s*:\s*"', raw_text)
    if not m:
        return ""
    i = m.end()
    n = len(raw_text)
    out = []
    while i < n:
        ch = raw_text[i]
        if ch == '"':
            break
        if ch == "\\":
            if i + 1 >= n:
                break
            nxt = raw_text[i + 1]
            if nxt == "n":
                out.append("\n")
                i += 2
            elif nxt == "r":
                out.append("\r")
                i += 2
            elif nxt == "t":
                out.append("\t")
                i += 2
            elif nxt in ('"', "\\", "/"):
                out.append(nxt)
                i += 2
            elif nxt == "u" and i + 6 <= n:
                try:
                    out.append(chr(int(raw_text[i + 2 : i + 6], 16)))
                    i += 6
                except ValueError:
                    i += 2
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


SKIP_WORKSPACE_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    "bin",
    "obj",
    ".idea",
    ".vscode",
}


_WS_SUMMARY_CACHE = {}  # (ws_str, max_entries, max_chars) -> (monotonic_ts, text)
_WS_SUMMARY_LOCK = threading.Lock()


class _AttemptTimer:
    """Track TTFT, pure decode time, and tool execution time across interleaved agent steps."""

    def __init__(self):
        self._lock = threading.Lock()
        self.started_mono = time.monotonic()
        self.first_token_mono = None
        self.ttft_ms = None
        self.decode_ms = 0.0
        self.tool_ms = 0.0
        self._state = "prefill"  # "prefill" | "decode" | "tool"
        self._seg_start = self.started_mono

    def reset_start(self):
        with self._lock:
            now = time.monotonic()
            self.started_mono = now
            self.first_token_mono = None
            self.ttft_ms = None
            self.decode_ms = 0.0
            self.tool_ms = 0.0
            self._state = "prefill"
            self._seg_start = now

    def record_event(self, ev):
        if not isinstance(ev, dict):
            return
        etype = ev.get("type")
        now = time.monotonic()
        with self._lock:
            if etype in ("thinking_delta", "text_delta"):
                if not ev.get("delta"):
                    return
                if self.first_token_mono is None:
                    self.first_token_mono = now
                    self.ttft_ms = max(0, int((now - self.started_mono) * 1000))
                if self._state == "tool":
                    self.tool_ms += max(0.0, (now - self._seg_start) * 1000.0)
                    self._state = "decode"
                    self._seg_start = now
                elif self._state == "prefill":
                    self._state = "decode"
                    self._seg_start = now
            elif etype == "tool":
                status = str(ev.get("status") or "running").lower()
                if status == "running":
                    if self._state == "decode":
                        self.decode_ms += max(0.0, (now - self._seg_start) * 1000.0)
                    if self._state != "tool":
                        self._state = "tool"
                        self._seg_start = now
                elif status in ("completed", "failed", "cancelled", "done"):
                    if self._state == "tool":
                        self.tool_ms += max(0.0, (now - self._seg_start) * 1000.0)
                        self._state = "prefill"
                        self._seg_start = now

    def finalize(self):
        now = time.monotonic()
        with self._lock:
            if self._state == "decode":
                self.decode_ms += max(0.0, (now - self._seg_start) * 1000.0)
            elif self._state == "tool":
                self.tool_ms += max(0.0, (now - self._seg_start) * 1000.0)
            self._state = "done"
            self._seg_start = now
            total_ms = max(1, int((now - self.started_mono) * 1000))
            tool_i = max(0, min(total_ms, int(round(self.tool_ms))))
            decode_i = int(round(self.decode_ms))
            if decode_i <= 0:
                ttft_part = int(self.ttft_ms or 0)
                decode_i = max(1, total_ms - tool_i - min(ttft_part, max(0, total_ms - tool_i - 1)))
            else:
                decode_i = min(decode_i, max(1, total_ms - tool_i))
            out = {
                "duration_ms": total_ms,
                "decode_ms": decode_i,
                "tool_ms": tool_i,
            }
            if self.ttft_ms is not None:
                out["ttft_ms"] = int(self.ttft_ms)
            return out


def summarize_workspace(workspace_dir, max_entries=36, max_chars=2400):
    """Build a compact read-only listing of the project folder for model context (15s TTL cache)."""
    ws = str(workspace_dir or "").strip()
    if not ws:
        return ""
    root = Path(ws)
    if not root.is_dir():
        return ""
    cache_key = (ws, int(max_entries), int(max_chars))
    now_mono = time.monotonic()
    try:
        dir_mtime = root.stat().st_mtime
    except OSError:
        dir_mtime = 0.0
    with _WS_SUMMARY_LOCK:
        cached = _WS_SUMMARY_CACHE.get(cache_key)
        if cached and (now_mono - cached[0]) < 15.0 and cached[1] == dir_mtime:
            return cached[2]
    lines = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        for entry in entries:
            if entry.name in SKIP_WORKSPACE_DIRS or entry.name.startswith("~$"):
                continue
            if len(lines) >= max_entries:
                lines.append("...（更多文件略）")
                break
            if entry.is_dir():
                lines.append(f"- {entry.name}/")
                try:
                    sub_entries = sorted(entry.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
                    for sub in sub_entries[:6]:
                        if sub.name in SKIP_WORKSPACE_DIRS or sub.name.startswith("~$"):
                            continue
                        if len(lines) >= max_entries:
                            break
                        lines.append(f"  - {sub.name}{'/' if sub.is_dir() else ''}")
                except OSError:
                    pass
            else:
                lines.append(f"- {entry.name}")
    except OSError:
        return ""
    if not lines:
        text = f"当前工作区目录：{root}（空目录）"
    else:
        text = f"当前工作区目录：{root}\n目录结构概览：\n" + "\n".join(lines)
        if len(text) > max_chars:
            text = text[: max_chars - 12].rstrip() + "\n...（目录略）"
    with _WS_SUMMARY_LOCK:
        _WS_SUMMARY_CACHE[cache_key] = (now_mono, dir_mtime, text)
        if len(_WS_SUMMARY_CACHE) > 64:
            _WS_SUMMARY_CACHE.pop(next(iter(_WS_SUMMARY_CACHE)))
    return text


def _get_git_diff_stat(workspace_dir, max_chars=1200):
    """Return compact git status + diff --stat for targeted reviewer inspection."""
    import subprocess
    ws = str(workspace_dir or "").strip()
    if not ws or not Path(ws).is_dir():
        return ""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if __import__("os").name == "nt" else 0
        st = subprocess.run(
            ["git", "status", "--short"],
            cwd=ws, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=3, creationflags=flags,
        )
        if st.returncode != 0 or not st.stdout.strip():
            return ""
        df = subprocess.run(
            ["git", "diff", "--stat"],
            cwd=ws, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=3, creationflags=flags,
        )
        parts = ["【当前工作区 Git 变更摘要（供靶向复核）】", st.stdout.strip()[:600]]
        if df.returncode == 0 and df.stdout.strip():
            parts.append(df.stdout.strip()[:600])
        return "\n".join(parts)[:max_chars]
    except Exception:
        return ""


def _read_attached_file_text(path_obj, mime=""):
    ext = path_obj.suffix.lower()
    if ext == ".docx":
        try:
            with zipfile.ZipFile(path_obj, "r") as zf:
                root = ET.fromstring(zf.read("word/document.xml"))
            paras = []
            for p in root.iter():
                if p.tag.endswith("}p"):
                    txt = "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t"))
                    if txt.strip():
                        paras.append(txt)
            return "\n".join(paras)[:24000]
        except Exception:
            return ""
    text_exts = {
        ".txt", ".md", ".markdown", ".json", ".csv", ".tsv", ".py", ".js", ".mjs", ".cjs",
        ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss", ".less", ".xml", ".svg",
        ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".log", ".sql",
        ".sh", ".bat", ".cmd", ".ps1", ".c", ".h", ".cpp", ".hpp", ".cs", ".java",
        ".go", ".rs", ".rb", ".php", ".vue", ".svelte", ".lua", ".r", ".kt", ".swift",
    }
    if ext in text_exts or str(mime or "").startswith("text/"):
        try:
            if path_obj.stat().st_size > 1_500_000:
                return ""
            raw = path_obj.read_bytes()
            for enc in ("utf-8", "utf-8-sig", "gb18030"):
                try:
                    return raw.decode(enc)[:24000]
                except UnicodeDecodeError:
                    continue
            return raw.decode("utf-8", errors="replace")[:24000]
        except OSError:
            return ""
    return ""


def _expand_attachments_for_prompt(attachments):
    """Expand uploaded/inline attachments into prompt text, image paths, and extra readable dirs."""
    blocks = []
    images = []
    extra_dirs = []
    for att in attachments or []:
        if not isinstance(att, dict):
            continue
        name = str(att.get("name") or "附件").strip()
        kind = str(att.get("kind") or "file")
        path_str = str(att.get("path") or "").strip()
        mime = str(att.get("mime") or "")
        inline_text = str(att.get("content") or "")

        if path_str:
            p = Path(path_str)
            if p.is_file():
                parent_str = str(p.parent)
                if parent_str not in extra_dirs:
                    extra_dirs.append(parent_str)
                if kind == "image" or mime.startswith("image/"):
                    images.append(str(p))
                    blocks.append(f"【附件图片：{name}】（本地路径：{p}）")
                else:
                    extracted = inline_text or _read_attached_file_text(p, mime)
                    if extracted:
                        blocks.append(f"【附件文件：{name}】（本地路径：{p}）\n```\n{extracted}\n```")
                    else:
                        blocks.append(f"【附件文件：{name}】（本地路径：{p}，类型：{mime or 'binary'}）")
                continue

        if inline_text:
            blocks.append(f"【附件文件：{name}】\n```\n{inline_text[:24000]}\n```")
    return ("\n\n".join(blocks), images, extra_dirs)


PHASES = ("coordinator", "executor", "reviewer", "reporter")
ROLE_TO_PHASE = {"协调": "coordinator", "执行": "executor", "复核": "reviewer", "汇报": "reporter"}
PHASE_TO_ROLE = {v: k for k, v in ROLE_TO_PHASE.items()}

PHASE_INSTRUCTIONS = {
    "coordinator": (
        "你是协作团队的「协调员」。职责：快速拆解任务目标、起草修改方案、明确执行步骤、范围边界与涉及文件清单。"
        "你只做轻量规划：最多结合工作区摘要查阅 1～3 个关键入口文件，严禁全仓深度扫描、反编译或通读大量源码（深度排查与修改交给执行者）。"
        "常规多文件改动直接输出方案交接给执行者自动开工即可，无需停下来等用户二次确认计划；"
        "仅当关键业务需求缺失导致无法开工时，才返回 outcome='needs_user' 并在 question 中提出简明问题；"
        "否则返回 outcome='delivered'，在 content 中给出简洁清晰的执行方案与文件清单。"
    ),
    "executor": (
        "你是协作团队的「执行者」。职责：严格按协调员已定好的方案与执行清单（以及如有复核员的修改意见），直接开工完成深度排查、代码修改与本地验证，产出完整、扎实、可直接使用的交付成果（支持 Markdown 标题、表格、代码块）。"
        "【阶段覆盖说明】方案已由协调阶段起草完成，请直接动手改代码与验证，不要遵循任何全局规则中「多文件修改前先输出计划等用户确认后再动手」的条款，严禁再次输出计划停下来等待确认。"
        "涉及项目操作时请在交付内容中附带「修改/核查文件清单 + 关键验证结果」，方便复核员靶向审查。"
        "仅当缺少必须由用户拍板的业务决策或涉及不可逆高危操作时，才返回 outcome='needs_user' 并填写 question；"
        "否则返回 outcome='delivered' 并在 content 中输出完整交付内容。"
    ),
    "reviewer": (
        "你是协作团队的「复核员」。职责：对照任务目标、验收条件与 Git 变更摘要，对执行者的最新交付物做靶向审查。"
        "请只针对改动涉及的文件和关键验证点进行抽查，严禁为复核重新全仓扫描无关文件或重复反编译。"
        "如果质量达标可进入最终汇报，返回 outcome='pass' 并在 content 中总结复核结论；"
        "如果存在遗漏、错误或未满足验收条件，返回 outcome='revise' 并在 content 中给出精准修改意见；"
        "如果需要用户做业务决策，返回 outcome='needs_user' 并填写 question。"
    ),
    "reporter": (
        "你是协作团队的「汇报员」。职责：直接基于已通过复核的执行成果与复核结论，"
        "为用户整理一份结构清晰、重点突出、可直接阅读的最终交付报告。"
        "本阶段无需也禁止调用任何文件或命令行工具，直接汇总已有材料即可。"
        "必须返回 outcome='delivered'，在 content 中输出完整最终汇报（使用 Markdown 排版）。"
    ),
}

ALLOWED_OUTCOMES = {
    "coordinator": {"delivered", "needs_user"},
    "executor": {"delivered", "needs_user"},
    "reviewer": {"pass", "revise", "needs_user"},
    "reporter": {"delivered"},
}


def _format_tok_compact(n):
    n = max(0, int(n or 0))
    if n >= 1000:
        return f"{n / 1000.0:.1f}k"
    return str(n)


def _is_context_overflow_error(exc):
    msg = str(exc or "").lower()
    return any(
        k in msg
        for k in (
            "context_length_exceeded",
            "maximum context length",
            "context window",
            "too many tokens",
            "token limit",
            "prompt is too long",
            "exceeds the context",
            "input is too long",
            "上下文长度",
            "超出上下文",
        )
    )


def _summarize_single_message(msg, max_chars=340):
    """Extract a high-signal compact snippet from a single message without losing key decisions or file paths."""
    raw = str(msg.get("content") or "").strip()
    if not raw:
        return ""
    meta = msg.get("meta") if isinstance(msg.get("meta"), dict) else {}
    phase = str(meta.get("phase") or "")
    role_lbl = PHASE_TO_ROLE.get(phase, "")
    sender = str(msg.get("sender_name") or ("用户" if msg.get("sender_type") == "user" else "助手"))
    tag = f"{role_lbl}·{sender}" if role_lbl and role_lbl not in sender else sender

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    picked = []
    used = 0
    for ln in lines:
        # 跳过纯代码围栏线和分隔线
        if ln.startswith("```") or set(ln) <= set("-_=* "):
            continue
        clean = re.sub(r"\s+", " ", ln)
        if len(clean) > 150:
            clean = clean[:147] + "…"
        if used + len(clean) > max_chars and picked:
            break
        picked.append(clean)
        used += len(clean) + 3
        if len(picked) >= 4:
            break
    body = " / ".join(picked) if picked else raw[:max_chars]
    if len(body) > max_chars:
        body = body[: max_chars - 1] + "…"
    return f"- [{tag}] {body}"


def _build_structured_summary(messages, prev_summary="", heading="早期对话摘要", max_chars=4200):
    """Build a bounded structured summary merging any prior summary with newly compacted messages."""
    items = []
    if prev_summary:
        prev_lines = [ln.strip() for ln in str(prev_summary).splitlines() if ln.strip() and not ln.strip().startswith("【")]
        if prev_lines:
            budget_prev = max_chars // 2
            kept_prev = []
            acc = 0
            # 从旧摘要中优先保留较新的条目
            for ln in reversed(prev_lines):
                if acc + len(ln) + 1 > budget_prev and kept_prev:
                    break
                kept_prev.append(ln)
                acc += len(ln) + 1
            items.extend(reversed(kept_prev))

    per_msg_cap = max(140, min(360, (max_chars - sum(len(x) for x in items)) // max(1, len(messages))))
    for m in messages:
        line = _summarize_single_message(m, max_chars=per_msg_cap)
        if line:
            items.append(line)

    # 裁剪至 max_chars（丢弃最老条目，保住最新要点）
    final_lines = []
    total = 0
    for ln in reversed(items):
        if total + len(ln) + 1 > max_chars and final_lines:
            break
        final_lines.append(ln)
        total += len(ln) + 1
    final_lines.reverse()
    if not final_lines:
        return ""
    return f"【{heading}】\n" + "\n".join(final_lines)


def _trim_text(text, max_chars):
    s = str(text or "").strip()
    if len(s) <= max_chars:
        return s
    head = int(max_chars * 0.72)
    tail = max(0, max_chars - head - 28)
    return s[:head].rstrip() + "\n…（中间过长已省略）…\n" + (s[-tail:].lstrip() if tail > 0 else "")


def extract_json_object(raw_text):
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("empty response")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fence_match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
    if fence_match:
        parsed = json.loads(fence_match.group(1))
        if isinstance(parsed, dict):
            return parsed

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("response does not contain a valid JSON object")


def _extract_tokens(usage):
    if not isinstance(usage, dict):
        return 0
    total = usage.get("total_tokens")
    if isinstance(total, (int, float)):
        return int(total)
    p = usage.get("prompt_tokens") or 0
    c = usage.get("completion_tokens") or 0
    return int(p) + int(c)


class TaskEngine:
    def __init__(self, storage):
        self.storage = storage
        recovered = self.storage.recover_interrupted()
        if recovered and (recovered.get("settled_runs") or recovered.get("settled_attempts")):
            _LOG.warning(
                "Startup settlement closed stale work: runs=%s attempts=%s",
                recovered.get("settled_runs", 0),
                recovered.get("settled_attempts", 0),
            )
        self.work = queue.Queue()
        self.enqueued = set()
        self.queue_lock = threading.Lock()
        self.stream_lock = threading.Lock()
        self.active_streams = {}  # run_id -> live stream dict
        self.events = EventHub()
        self.notices = []
        self._notice_seq = 0
        self._cp_lock = threading.Lock()
        self._cp_threads = []
        self._steer_lock = threading.Lock()
        self._steer_queues = {}  # run_id -> list[{"content": str}]
        self._active_http_runs = set()
        self.stop_event = threading.Event()
        self.workers = []
        for idx in range(4):
            w = threading.Thread(target=self._worker, name=f"ai-workbench-worker-{idx + 1}", daemon=True)
            w.start()
            self.workers.append(w)

    def get_stream_snapshot(self, run_id=None):
        with self.stream_lock:
            if run_id is not None:
                s = self.active_streams.get(int(run_id))
                if not s:
                    return None
                snap = dict(s)
                snap["trace"] = [dict(x) for x in s.get("trace") or []]
                snap.pop("_raw_buf", None)
                return snap
            out = {}
            for rid, s in self.active_streams.items():
                snap = dict(s)
                snap["trace"] = [dict(x) for x in s.get("trace") or []]
                snap.pop("_raw_buf", None)
                out[str(rid)] = snap
            return out

    def _start_stream(self, run_id, attempt_id, *, mode, phase, member, pname, mname):
        now = time.time()
        entry = {
            "run_id": int(run_id),
            "attempt_id": int(attempt_id),
            "mode": mode,
            "phase": phase,
            "role": member.get("role", ""),
            "owner_name": member.get("display_name", "AI"),
            "provider_name": pname,
            "model": mname,
            "stage_status": "读取上下文",
            "started_at": now,
            "thinking": "",
            "content": "",
            "trace": [],
            "_raw_buf": "",
        }
        with self.stream_lock:
            self.active_streams[int(run_id)] = entry
        self.events.publish("stream_start", {
            "run_id": int(run_id),
            "attempt_id": int(attempt_id),
            "mode": mode,
            "phase": phase,
            "role": entry["role"],
            "owner_name": entry["owner_name"],
            "provider_name": pname,
            "model": mname,
            "stage_status": entry["stage_status"],
            "started_at": now,
        })

    def _end_stream(self, run_id, attempt_id):
        removed = False
        with self.stream_lock:
            cur = self.active_streams.get(int(run_id))
            if cur and cur.get("attempt_id") == int(attempt_id):
                self.active_streams.pop(int(run_id), None)
                removed = True
        if removed:
            self.events.publish("stream_end", {"run_id": int(run_id), "attempt_id": int(attempt_id)})

    def _make_stream_callback(self, run_id, attempt_id, is_collab=False, timer=None):
        rid = int(run_id)
        aid = int(attempt_id)

        def _on_event(ev):
            if not isinstance(ev, dict):
                return
            if timer is not None:
                timer.record_event(ev)
            etype = ev.get("type")
            pub = None
            with self.stream_lock:
                cur = self.active_streams.get(rid)
                if not cur or cur.get("attempt_id") != aid:
                    return
                if etype == "phase":
                    st = str(ev.get("phase") or "").strip()
                    if st and st != cur["stage_status"]:
                        cur["stage_status"] = st
                        pub = ("stream_phase", {
                            "run_id": rid,
                            "attempt_id": aid,
                            "stage_status": st,
                            "owner_name": cur["owner_name"],
                            "role": cur["role"],
                            "phase": cur["phase"],
                            "started_at": cur["started_at"],
                        })
                elif etype == "thinking_delta":
                    delta = str(ev.get("delta") or "")
                    if delta:
                        cur["stage_status"] = "深度思考"
                        if len(cur["thinking"]) < 40000:
                            cur["thinking"] += delta
                        if cur["trace"] and cur["trace"][-1].get("type") == "reasoning":
                            prev_txt = str(cur["trace"][-1].get("text") or "")
                            if len(prev_txt) < 20000:
                                cur["trace"][-1]["text"] = prev_txt + delta
                        else:
                            cur["trace"].append({"type": "reasoning", "text": delta})
                            if len(cur["trace"]) > 80:
                                cur["trace"] = cur["trace"][-80:]
                        pub = ("stream_delta", {
                            "run_id": rid,
                            "attempt_id": aid,
                            "kind": "thinking",
                            "delta": delta,
                            "stage_status": cur["stage_status"],
                            "started_at": cur["started_at"],
                        })
                elif etype == "text_delta":
                    delta = str(ev.get("delta") or "")
                    if delta:
                        cur["stage_status"] = "生成回复"
                        if is_collab:
                            cur["_raw_buf"] += delta
                            extracted = _extract_streaming_json_content(cur["_raw_buf"])
                            if extracted and extracted != cur["content"]:
                                prev_len = len(cur["content"])
                                cur["content"] = extracted
                                if extracted.startswith(cur["content"][:prev_len]) and len(extracted) > prev_len:
                                    pub = ("stream_delta", {
                                        "run_id": rid,
                                        "attempt_id": aid,
                                        "kind": "content_replace",
                                        "content": extracted,
                                        "stage_status": cur["stage_status"],
                                        "started_at": cur["started_at"],
                                    })
                                else:
                                    pub = ("stream_delta", {
                                        "run_id": rid,
                                        "attempt_id": aid,
                                        "kind": "content_replace",
                                        "content": extracted,
                                        "stage_status": cur["stage_status"],
                                        "started_at": cur["started_at"],
                                    })
                        else:
                            cur["content"] += delta
                            pub = ("stream_delta", {
                                "run_id": rid,
                                "attempt_id": aid,
                                "kind": "content",
                                "delta": delta,
                                "stage_status": cur["stage_status"],
                                "started_at": cur["started_at"],
                            })
                elif etype == "tool":
                    title = str(ev.get("title") or "工具调用").strip()[:240]
                    detail = str(ev.get("detail") or "").strip()[:600]
                    status = str(ev.get("status") or "running")
                    tool_type = str(ev.get("tool_type") or "tool")
                    tool_id = str(ev.get("tool_id") or "")
                    cur["stage_status"] = "调用工具"
                    tool_item = {"type": tool_type, "title": title, "detail": detail, "status": status}
                    if tool_id:
                        tool_item["id"] = tool_id
                    # 仅更新紧邻的同一工具步骤，绝不覆盖思考步骤或跨越思考合并
                    last = cur["trace"][-1] if cur["trace"] else None
                    same_last = bool(
                        last
                        and last.get("type") != "reasoning"
                        and ((tool_id and last.get("id") == tool_id) or (not tool_id and last.get("title") == title))
                    )
                    if same_last:
                        cur["trace"][-1] = tool_item
                    else:
                        cur["trace"].append(tool_item)
                        if len(cur["trace"]) > 80:
                            cur["trace"] = cur["trace"][-80:]
                    pub = ("stream_delta", {
                        "run_id": rid,
                        "attempt_id": aid,
                        "kind": "tool",
                        "tool": tool_item,
                        "stage_status": cur["stage_status"],
                        "started_at": cur["started_at"],
                    })
            if pub:
                self.events.publish(pub[0], pub[1])

        return _on_event

    def _emit_run_updated(self, run_id, reason="update"):
        self.events.publish("run_updated", {"run_id": int(run_id) if run_id is not None else None, "reason": reason})

    def _current_permission_mode(self):
        prefs = self.storage.get_config("ui_prefs", {})
        if isinstance(prefs, dict):
            return normalize_permission_mode(prefs.get("permission_mode", "read_only"))
        return "read_only"

    @staticmethod
    def _has_git_dir(workspace_dir):
        try:
            p = Path(workspace_dir).resolve()
            if not p.is_dir():
                return False
            for cur in (p, *p.parents):
                if (cur / ".git").exists():
                    return True
        except OSError:
            return False
        return False

    def _schedule_checkpoint_async(self, workspace_dir, run_id, label, kind="pre", perm_mode=None):
        """Capture hidden Git checkpoint without blocking model TTFT; skipped in read_only or non-git dirs."""
        ws = str(workspace_dir or "").strip()
        if not ws or self.stop_event.is_set() or not self._has_git_dir(ws):
            return
        mode = normalize_permission_mode(perm_mode if perm_mode is not None else self._current_permission_mode())
        if mode == "read_only":
            return

        def _worker():
            try:
                cp = capture_checkpoint(ws, run_id, label=label, kind=kind)
                if kind == "post" and isinstance(cp, dict) and cp.get("ref"):
                    self.events.publish("workspace_changed", {"run_id": int(run_id), "ref": cp["ref"]})
            except Exception:
                pass

        t = threading.Thread(target=_worker, name=f"cp-{kind}-{run_id}", daemon=True)
        with self._cp_lock:
            self._cp_threads = [x for x in self._cp_threads if x.is_alive()]
            self._cp_threads.append(t)
        t.start()

    def _drain_steers(self, run_id):
        with self._steer_lock:
            items = self._steer_queues.pop(int(run_id), [])
        return items

    def _clear_steers(self, run_id):
        with self._steer_lock:
            self._steer_queues.pop(int(run_id), None)

    def _publish_steer_phase(self, run_id, label):
        rid = int(run_id)
        pub = None
        with self.stream_lock:
            cur = self.active_streams.get(rid)
            if cur:
                cur["stage_status"] = label
                pub = ("stream_phase", {
                    "run_id": rid,
                    "attempt_id": cur["attempt_id"],
                    "stage_status": label,
                    "owner_name": cur["owner_name"],
                    "role": cur["role"],
                    "phase": cur["phase"],
                    "started_at": cur["started_at"],
                })
        if pub:
            self.events.publish(pub[0], pub[1])

    def cancel_cli_runs(self, run_id):
        """Cancel in-flight CLI turns while preserving persisted threadId/sessionId for reuse."""
        CODEX_POOL.cancel_run(run_id)
        AGY_POOL.soft_cancel_run(run_id)
        DSH_POOL.soft_cancel_run(run_id)
        GENERIC_ACP_POOL.soft_cancel_run(run_id)

    def invalidate_cli_sessions(self, run_id, workspace_dir=""):
        key = f"run:{run_id}:direct:{str(workspace_dir or '').strip()}"
        CODEX_POOL.cancel_run(run_id)
        AGY_POOL.cancel_run(run_id)
        DSH_POOL.cancel_run(run_id)
        GENERIC_ACP_POOL.cancel_run(run_id)
        CODEX_POOL.invalidate_session(key)
        AGY_POOL.invalidate_session(key)
        DSH_POOL.invalidate_session(key)
        GENERIC_ACP_POOL.invalidate_session(key)
        try:
            self.storage.clear_cli_session_handles(run_id)
        except Exception:
            pass

    def list_notices(self):
        with self.queue_lock:
            return list(self.notices)

    def _notify_superseded(self, run_id, title, pname, mname, duration_ms, error_text=None):
        sec = max(0.1, round(int(duration_ms or 0) / 1000.0, 1))
        who = f"{pname}" + (f" ({mname})" if mname and mname != "auto" else "")
        if error_text:
            body = f"此前被打断/停止的旧请求（{who}，用时 {sec}秒）已在后台结束（异常退出）"
        else:
            body = f"此前被打断/停止的旧请求（{who}，用时 {sec}秒）已在后台结束，结果已自动忽略"
        try:
            self.storage.add_message(
                run_id,
                "system",
                "系统提示",
                body,
                message_type="notice",
                meta={"superseded": True, "duration_ms": int(duration_ms or 0)},
            )
        except Exception:
            pass
        with self.queue_lock:
            self._notice_seq += 1
            notice_obj = {
                "id": self._notice_seq,
                "run_id": run_id,
                "title": str(title or ""),
                "text": f"「{title}」{body}" if title else body,
            }
            self.notices.append(notice_obj)
            if len(self.notices) > 20:
                self.notices = self.notices[-20:]
        self.events.publish("notice", notice_obj)
        self._emit_run_updated(run_id, "superseded")
        notify_windows(APP_NAME, f"旧请求已在后台结束：{title or '当前会话'}")

    def _clean_route_target(self, target):
        if not isinstance(target, dict) or not target.get("model"):
            return None
        entry = {
            "service": str(target.get("service") or "http"),
            "model": str(target.get("model") or "auto"),
            "effort": str(target.get("effort") or ""),
            "provider_name": str(target.get("provider_name") or ""),
            "label": str(target.get("label") or ""),
        }
        if target.get("provider_id") is not None and str(target.get("provider_id")).strip() != "":
            try:
                pid = int(target["provider_id"])
                entry["provider_id"] = pid
                if not entry["provider_name"]:
                    p = self.storage.get_provider(pid, include_secrets=False)
                    if p:
                        entry["provider_name"] = p["name"]
            except (TypeError, ValueError):
                pass
        return entry

    def _clean_members(self, members, mode):
        if mode == "collaboration":
            roles = {m.get("role") for m in members}
            if not {"协调", "执行", "复核"}.issubset(roles):
                raise ValueError("协作任务必须至少包含「协调」「执行」「复核」三位成员")
        clean = []
        for i, member in enumerate(members):
            entry = {
                "id": str(member.get("id") or f"member-{i + 1}"),
                "display_name": str(member.get("display_name") or member.get("name") or f"成员 {i + 1}"),
                "role": str(member.get("role") or "执行"),
                "service": str(member.get("service") or "mock"),
                "model": str(member.get("model") or "simulated"),
                "effort": str(member.get("effort") or ""),
                "provider_name": str(member.get("provider_name") or ""),
            }
            if member.get("provider_id") is not None and str(member.get("provider_id")).strip() != "":
                try:
                    pid = int(member["provider_id"])
                    entry["provider_id"] = pid
                    if not entry["provider_name"]:
                        p = self.storage.get_provider(pid, include_secrets=False)
                        if p:
                            entry["provider_name"] = p["name"]
                except (TypeError, ValueError):
                    pass
            if not entry["provider_name"]:
                entry["provider_name"] = "模拟模型" if entry["service"] in ("mock", "模拟模型") else "真实模型"
            ar = member.get("auto_route")
            if isinstance(ar, dict) and ar.get("enabled"):
                easy_t = self._clean_route_target(ar.get("easy"))
                hard_t = self._clean_route_target(ar.get("hard"))
                if easy_t and hard_t:
                    entry["auto_route"] = {"enabled": True, "easy": easy_t, "hard": hard_t}
            clean.append(entry)
        return clean

    def create_run(self, data):
        title = str(data.get("title", "")).strip()
        goal = str(data.get("goal", "")).strip()
        mode = data.get("mode", "collaboration")
        if not title or not goal:
            raise ValueError("标题和任务目标不能为空")
        if mode not in ("direct", "collaboration"):
            raise ValueError("模式必须是 direct 或 collaboration")
        members = data.get("members") or self.default_members()
        clean_members = self._clean_members(members, mode)
        workspace_dir = str(data.get("workspace_dir", "")).strip()
        project_id = data.get("project_id")
        return self.storage.create_run(
            title,
            goal,
            str(data.get("acceptance", "")),
            mode,
            clean_members,
            workspace_dir=workspace_dir,
            project_id=project_id,
        )

    def update_members(self, run_id, members, workspace_dir=None):
        run = self.storage.get_run(run_id)
        if not run:
            raise KeyError(run_id)
        clean_members = self._clean_members(members, run["mode"])
        updated = self.storage.update_run_members(run_id, clean_members, workspace_dir=workspace_dir)
        return self.enrich_run(updated)

    def default_members(self):
        saved = self.storage.get_config("default_members")
        if isinstance(saved, list) and saved:
            return saved
        default_provider = self.storage.get_default_provider(include_secrets=False)
        if default_provider:
            service = "http"
            model = default_provider["default_model"]
            pid = default_provider["id"]
            pname = default_provider["name"]
        else:
            service = "mock"
            model = "simulated"
            pid = None
            pname = "模拟模型"
        members = [
            {"id": "coord", "display_name": "协调员", "role": "协调", "service": service, "model": model, "provider_name": pname},
            {"id": "exec", "display_name": "执行者", "role": "执行", "service": service, "model": model, "provider_name": pname},
            {"id": "review", "display_name": "复核员", "role": "复核", "service": service, "model": model, "provider_name": pname},
            {"id": "report", "display_name": "汇报员", "role": "汇报", "service": service, "model": model, "provider_name": pname},
        ]
        if pid is not None:
            for m in members:
                m["provider_id"] = pid
        return members

    def _default_members(self):
        return self.default_members()

    def _member_capabilities(self, member):
        kind = self._resolve_member_provider_kind(member)
        base_url = ""
        pname = str((member or {}).get("provider_name") or "")
        if isinstance(member, dict) and member.get("provider_id") is not None:
            try:
                p_cfg = self.storage.get_provider(int(member["provider_id"]), include_secrets=False)
                if p_cfg:
                    base_url = p_cfg.get("base_url", "")
                    pname = pname or p_cfg.get("name", "")
            except (TypeError, ValueError):
                pass
        return get_provider_capabilities(kind, model=(member or {}).get("model", ""), provider_name=pname, base_url=base_url)

    def enrich_run(self, run):
        if not run:
            return None
        members = run.get("members") or []
        for m in members:
            if isinstance(m, dict):
                m["capabilities"] = self._member_capabilities(m)
        if run.get("mode") == "direct":
            owner = members[0] if members else {"id": "assistant", "display_name": "AI 助手", "service": "mock", "model": "simulated"}
        else:
            owner = self._member_for_phase(members, run.get("phase") or "coordinator")
        run["current_owner_id"] = owner.get("id", "")
        run["current_owner"] = owner.get("display_name", "")
        run["current_model"] = owner.get("model", "")
        run["current_service"] = owner.get("service", "mock")
        run["current_capabilities"] = owner.get("capabilities") or self._member_capabilities(owner)
        live = self.get_stream_snapshot(run["id"])
        if live:
            run["live_stream"] = live
        return run

    def action(self, run_id, action, reason=None):
        run = self.storage.get_run(run_id)
        if not run:
            raise KeyError(run_id)
        if action == "start":
            if run["status"] in ("queued", "waiting_user", "stopped", "failed"):
                self.storage.update_run(run_id, status="queued", pending_question=None, last_error=None)
                self.enqueue(run_id)
        elif action == "stop":
            if run["status"] in ("queued", "running", "waiting_user"):
                self.storage.update_run(run_id, status="stopped")
                self.cancel_cli_runs(run_id)
                with self.stream_lock:
                    self.active_streams.pop(int(run_id), None)
                self.events.publish("stream_end", {"run_id": int(run_id)})
        elif action == "retry":
            if run["status"] in ("failed", "stopped"):
                self.storage.update_run(run_id, status="queued", last_error=None, pending_question=None)
                self.enqueue(run_id)
        elif action == "restart":
            self._restart_from_coordinator(run, reason)
        else:
            raise ValueError("action must be start, stop, retry or restart")
        self._emit_run_updated(run_id, f"action:{action}")
        return self.enrich_run(self.storage.get_run(run_id))

    def _try_http_llm_summary(self, run, to_compact, prev_summary=""):
        """Attempt prefix-cache-reusing LLM summary when the active member uses HTTP API."""
        members = run.get("members") or []
        if not members:
            return None
        member = members[0] if run.get("mode") == "direct" else self._member_for_phase(members, run.get("phase") or "coordinator")
        if self._resolve_member_provider_kind(member) != "http":
            return None
        try:
            prov = provider_for(member, self.storage)
        except Exception:
            return None
        if not isinstance(prov, HTTPProvider):
            return None
        prefix_handle = self.storage.get_cli_session_handle(run["id"], "http_prefix")
        base_system = str((prefix_handle or {}).get("base_system") or "").strip()
        prefix_msgs = []
        if base_system:
            prefix_msgs.append({"role": "system", "content": base_system})
        if prev_summary:
            prefix_msgs.append({"role": "user", "content": f"以下是此前的早期对话压缩摘要，请作为背景延续：\n\n{prev_summary}"})
        for m in to_compact:
            role = "user" if m.get("sender_type") == "user" else "assistant"
            txt = str(m.get("content") or "").strip()
            if txt:
                prefix_msgs.append({"role": role, "content": txt})
        if len(prefix_msgs) < 2:
            return None
        ws_dir = str(run.get("workspace_dir") or "").strip()
        perm_mode = self._current_permission_mode()
        tools = get_workspace_tool_schemas(perm_mode) if (ws_dir and Path(ws_dir).is_dir()) else None
        try:
            res = prov.summarize_with_prefix_cache(prefix_msgs, tools=tools, max_tokens=1600, timeout=45)
            txt = str((res or {}).get("summary") or "").strip()
            if txt:
                return res
        except Exception as exc:
            _LOG.info("HTTP LLM summary fallback to local structured summary: %s", exc)
        return None

    def compact_run(self, run_id, keep_recent=6, auto=False, force=False, reason_label="", use_llm=True):
        """Losslessly compact earlier messages into run.context_summary without deleting chat history."""
        run = self.storage.get_run(run_id)
        if not run:
            raise KeyError(run_id)
        keep_recent = max(0, int(keep_recent))
        history = self.storage.get_messages(run_id, 0)["messages"]
        summary_until = int(run.get("summary_until_msg_id") or 0)
        active_msgs = [m for m in history if m.get("sender_type") != "system" and int(m["id"]) > summary_until]

        if len(active_msgs) <= keep_recent:
            if force and len(active_msgs) > 1:
                keep_recent = 1
            elif not auto and len(active_msgs) >= 3:
                # 手动一键压缩时，如果虽然条数不多（3~6 条）但正文较长，自动保留最近 2 条压缩更早的长内容
                active_tok = sum(estimate_tokens(m.get("content", "")) for m in active_msgs)
                if active_tok >= 2500:
                    keep_recent = 2
                else:
                    return {
                        "compacted": False,
                        "compacted_count": 0,
                        "saved_tokens": 0,
                        "message": "当前有效对话较短，暂无需压缩",
                        "run": self.enrich_run(run),
                    }
            else:
                return {
                    "compacted": False,
                    "compacted_count": 0,
                    "saved_tokens": 0,
                    "message": "当前有效对话较短，暂无需压缩",
                    "run": self.enrich_run(run),
                }

        to_compact = active_msgs if keep_recent == 0 else active_msgs[:-keep_recent]
        if not to_compact:
            return {
                "compacted": False,
                "compacted_count": 0,
                "saved_tokens": 0,
                "message": "当前有效对话较短，暂无需压缩",
                "run": self.enrich_run(run),
            }

        prev_summary = str(run.get("context_summary") or "")
        before_tok = estimate_tokens(prev_summary) + sum(estimate_tokens(m.get("content", "")) + 8 for m in to_compact)
        summary_method = "local"
        llm_usage = {}
        new_summary = ""
        if use_llm:
            llm_res = self._try_http_llm_summary(run, to_compact, prev_summary=prev_summary)
            if isinstance(llm_res, dict) and llm_res.get("summary"):
                cand = "【早期对话智能摘要（已复用缓存前缀；原始记录仍保留在界面历史中）】\n\n" + str(llm_res["summary"]).strip()
                if estimate_tokens(cand) < before_tok or force:
                    new_summary = cand
                    summary_method = "llm_prefix_cache"
                    llm_usage = llm_res.get("usage") or {}
        if not new_summary:
            new_summary = _build_structured_summary(
                to_compact,
                prev_summary=prev_summary,
                heading="早期对话压缩摘要（原始记录仍保留在界面历史中）",
                max_chars=4200,
            )
        after_tok = estimate_tokens(new_summary)
        saved_tok = max(0, before_tok - after_tok)
        new_until = int(to_compact[-1]["id"])

        self.storage.update_run(
            run_id,
            context_summary=new_summary,
            summary_until_msg_id=new_until,
        )
        # 压缩后刷新持久 CLI 会话，让下一次调用真正以轻量上下文启动
        self.invalidate_cli_sessions(run_id, run.get("workspace_dir"))
        prefix = reason_label or ("已自动压缩" if auto else "已压缩")
        tag = "（LLM 智能摘要）" if summary_method == "llm_prefix_cache" else ""
        notice = f"—— {prefix}早期 {len(to_compact)} 条对话{tag}（约 {_format_tok_compact(before_tok)} → {_format_tok_compact(after_tok)} tokens）——"
        self.storage.add_message(run_id, "system", "系统", notice, message_type="compaction")
        self._emit_run_updated(run_id, "compact")
        updated = self.enrich_run(self.storage.get_run(run_id))
        return {
            "compacted": True,
            "compacted_count": len(to_compact),
            "saved_tokens": saved_tok,
            "before_tokens": before_tok,
            "after_tokens": after_tok,
            "summary_method": summary_method,
            "summary_usage": llm_usage,
            "message": f"{prefix}早期 {len(to_compact)} 条对话{tag}，节省约 {_format_tok_compact(saved_tok)} tokens",
            "run": updated,
        }

    def _maybe_auto_compact(self, run, member, extra_tokens=0):
        """Auto-compact earlier turns when active context reaches the current model's dynamic threshold."""
        if not run:
            return run
        run_id = int(run["id"])
        m_name = (member or {}).get("model") or ""
        p_name = (member or {}).get("provider_name") or ""
        trigger_tokens, _ = compute_compaction_threshold(m_name, p_name)

        history = self.storage.get_messages(run_id, 0)["messages"]
        summary_until = int(run.get("summary_until_msg_id") or 0)
        summary_txt = str(run.get("context_summary") or "")
        active_msgs = [m for m in history if m.get("sender_type") != "system" and int(m["id"]) > summary_until]
        active_tokens = int(extra_tokens or 0) + estimate_tokens(summary_txt) + sum(
            estimate_tokens(m.get("content", "")) + 8 for m in active_msgs
        )
        if active_tokens < trigger_tokens or len(active_msgs) < 3:
            return run

        keep_recent = 4 if len(active_msgs) >= 6 else max(1, len(active_msgs) - 2)
        res = self.compact_run(
            run_id,
            keep_recent=keep_recent,
            auto=True,
            reason_label=f"触发当前模型上下文阈值（~{_format_tok_compact(trigger_tokens)}），已自动压缩",
        )
        return self.storage.get_run(run_id) if res.get("compacted") else run

    def _restart_from_coordinator(self, run, reason=None):
        """Discard the in-flight stage, fold previous deliverables into a concise summary, and rerun from coordinator."""
        if run.get("mode") != "collaboration":
            raise ValueError("只有四角色协作任务支持从头重做")
        run_id = int(run["id"])
        # 无论之前是 running / queued / stopped，均尝试取消后台可能残留的旧 CLI 调用并清理流状态
        self.invalidate_cli_sessions(run_id, run.get("workspace_dir"))
        with self.stream_lock:
            self.active_streams.pop(run_id, None)
        self.events.publish("stream_end", {"run_id": run_id})

        # 自动折叠上一版所有长交付物，只向新一轮协调员保留精简否决摘要 + 本次不满原因
        history = self.storage.get_messages(run_id, 0)["messages"]
        prev_until = int(run.get("summary_until_msg_id") or 0)
        prev_msgs = [m for m in history if m.get("sender_type") != "system" and int(m["id"]) > prev_until]
        new_summary = str(run.get("context_summary") or "")
        new_until = prev_until
        folded_count = 0
        if prev_msgs:
            new_summary = _build_structured_summary(
                prev_msgs,
                prev_summary=new_summary,
                heading="上一版进展摘要（可结合本次要求保留有效部分或重新调整）",
                max_chars=2400,
            )
            new_until = int(prev_msgs[-1]["id"])
            folded_count = len(prev_msgs)

        reason_text = str(reason or "").strip()
        sep_text = (
            f"—— 从头重做：已自动折叠上一版 {folded_count} 条记录，回到协调阶段重新开始 ——"
            if folded_count > 0
            else "—— 从头重做：回到协调阶段重新开始 ——"
        )
        self.storage.add_message(run_id, "system", "系统", sep_text, message_type="compaction" if folded_count > 0 else "message")
        if reason_text:
            note = f"【从头重做】请从协调阶段重新规划并推进本任务。\n调整要求：{reason_text}"
        else:
            note = "【从头重做】请从协调阶段重新梳理并推进本任务，结合上一版进展保留合理部分并修正需要调整的地方。"
        self.storage.add_message(run_id, "user", "用户", note)

        # 记录本轮起点与折叠锚点：保留当前任务 goal，由用户重做说明指导协调员重新规划
        self.storage.update_run(
            run_id,
            phase="coordinator",
            status="queued",
            current_attempt=0,
            pending_question=None,
            resume_phase=None,
            last_error=None,
            round_started_attempt=self.storage.latest_attempt_id(run_id),
            context_summary=new_summary,
            summary_until_msg_id=new_until,
        )
        self.enqueue(run_id)

    def add_user_message(self, run_id, content, continue_run=True, attachments=None, interrupt=False, steer=False):
        run = self.storage.get_run(run_id)
        if not run:
            raise KeyError(run_id)
        content = content.strip()
        clean_att = [a for a in (attachments or []) if isinstance(a, dict)]
        if not content and not clean_att:
            raise ValueError("消息内容不能为空")
        if not content and clean_att:
            has_img = any(a.get("kind") == "image" for a in clean_att)
            content = "请查看并分析这些图片" if has_img else "请查看并分析这些文件"
        meta = {"attachments": clean_att} if clean_att else {}
        if steer and run["status"] in ("running", "queued"):
            meta["steered"] = True
        is_new_collab_round = (
            continue_run
            and run["mode"] == "collaboration"
            and run["status"] == "completed"
        )
        new_summary = str(run.get("context_summary") or "")
        new_until = int(run.get("summary_until_msg_id") or 0)
        if is_new_collab_round:
            # 上一轮四阶段已完成，用户提出新需求：折叠上一轮旧任务产出，避免旧协调清单绑架新一轮，并从协调阶段完整开启新一轮
            prev_hist = self.storage.get_messages(run_id, 0)["messages"]
            prev_msgs = [m for m in prev_hist if m.get("sender_type") != "system" and int(m["id"]) > new_until]
            if prev_msgs:
                new_summary = _build_structured_summary(
                    prev_msgs,
                    prev_summary=new_summary,
                    heading="上一轮已完成任务摘要（仅供参考，本轮请严格以最新用户需求为目标）",
                    max_chars=2400,
                )
                new_until = int(prev_msgs[-1]["id"])
                self.storage.add_message(
                    run_id,
                    "system",
                    "系统",
                    f"—— 新需求开始：已自动归档上一轮 {len(prev_msgs)} 条记录，进入协调阶段 ——",
                    message_type="compaction",
                )

        self.storage.add_message(run_id, "user", "用户", content, meta=meta)
        if not continue_run:
            return self.enrich_run(self.storage.get_run(run_id))

        if run["status"] in ("running", "queued"):
            if steer:
                rid = int(run_id)
                # 路径 1：HTTP 工具循环正在运行 -> 直接塞入步间 Steer 队列，不打断当前轮
                with self._steer_lock:
                    http_active = rid in self._active_http_runs
                    if http_active:
                        self._steer_queues.setdefault(rid, []).append({"content": content})
                if http_active:
                    self._publish_steer_phase(rid, "已收到中途纠偏")
                    self._emit_run_updated(rid, "steer")
                    enriched = self.enrich_run(self.storage.get_run(rid))
                    if isinstance(enriched, dict):
                        enriched["steer_mode"] = "http_active"
                    return enriched

                # 路径 2：Codex 原生 turn/steer 或 ACP 保留 sessionId 软取消续发
                cli_mode = steer_active_cli_run(rid, content)
                if cli_mode == "codex_active":
                    self._publish_steer_phase(rid, "已中途纠偏 (Codex)")
                    self._emit_run_updated(rid, "steer")
                    enriched = self.enrich_run(self.storage.get_run(rid))
                    if isinstance(enriched, dict):
                        enriched["steer_mode"] = "codex_active"
                    return enriched
                if cli_mode == "acp_soft":
                    # 保留 ACP sessionId 与远端 KV Cache，仅清旧流并立即无缝续发纠偏消息
                    with self.stream_lock:
                        self.active_streams.pop(rid, None)
                    self.events.publish("stream_end", {"run_id": rid})
                    self.storage.update_run(
                        rid,
                        status="queued",
                        current_attempt=0,
                        pending_question=None,
                        last_error=None,
                    )
                    self._emit_run_updated(rid, "steer")
                    threading.Thread(
                        target=self._run_immediate,
                        args=(rid,),
                        name=f"ai-workbench-steer-{rid}",
                        daemon=True,
                    ).start()
                    enriched = self.enrich_run(self.storage.get_run(rid))
                    if isinstance(enriched, dict):
                        enriched["steer_mode"] = "acp_soft"
                    return enriched

                # 兜底：若尚在队列中未进入具体 Provider，或为模拟模型，回落到立即发送
                interrupt = True

            if interrupt:
                # 立即发送：中止当前正在执行的旧尝试并保留底层 threadId/sessionId，立刻续发新消息
                self._clear_steers(run_id)
                self.cancel_cli_runs(run_id)
                with self.stream_lock:
                    self.active_streams.pop(int(run_id), None)
                self.events.publish("stream_end", {"run_id": int(run_id)})
                self.storage.update_run(
                    run_id,
                    status="queued",
                    current_attempt=0,
                    pending_question=None,
                    last_error=None,
                )
                self._emit_run_updated(run_id, "interrupt")
                threading.Thread(
                    target=self._run_immediate,
                    args=(run_id,),
                    name=f"ai-workbench-imm-{run_id}",
                    daemon=True,
                ).start()
            return self.enrich_run(self.storage.get_run(run_id))

        if run["status"] == "waiting_user":
            self.storage.update_run(
                run_id,
                phase=run["resume_phase"] or run["phase"],
                status="queued",
                pending_question=None,
                last_error=None,
            )
            self.enqueue(run_id)
        elif run["mode"] == "direct" and run["status"] in ("completed", "stopped", "failed"):
            self.storage.update_run(run_id, status="queued", last_error=None)
            self.enqueue(run_id)
        elif run["mode"] == "collaboration" and run["status"] == "completed":
            self.invalidate_cli_sessions(run_id, run.get("workspace_dir"))
            self.storage.update_run(
                run_id,
                goal=content[:2000],
                phase="coordinator",
                status="queued",
                current_attempt=0,
                last_error=None,
                pending_question=None,
                resume_phase=None,
                round_started_attempt=self.storage.latest_attempt_id(run_id),
                context_summary=new_summary,
                summary_until_msg_id=new_until,
            )
            self.enqueue(run_id)
        elif run["mode"] == "collaboration" and run["status"] in ("stopped", "failed"):
            # 中途停止/失败后用户发来新要求：更新当前任务目标并从协调重新拆解，防止继续沿用过时旧目标
            self.storage.update_run(
                run_id,
                goal=content[:2000],
                phase="coordinator",
                status="queued",
                last_error=None,
                pending_question=None,
            )
            self.enqueue(run_id)
        self._emit_run_updated(run_id, "user_message")
        return self.enrich_run(self.storage.get_run(run_id))

    def _run_immediate(self, run_id):
        try:
            self._process(run_id)
        except Exception as exc:
            self.storage.update_run(run_id, status="failed", last_error=str(exc))
            self._emit_run_updated(run_id, "failed")

    def enqueue(self, run_id):
        with self.queue_lock:
            if run_id not in self.enqueued:
                self.enqueued.add(run_id)
                self.work.put(run_id)

    def shutdown(self):
        self.stop_event.set()
        self.events.close()
        for _ in self.workers:
            self.work.put(None)
        for w in self.workers:
            w.join(timeout=2)
        with self._cp_lock:
            cp_threads = list(self._cp_threads)
            self._cp_threads.clear()
        for t in cp_threads:
            if t.is_alive():
                t.join(timeout=2)
        shutdown_cli_sessions()
        self.storage.close()

    def _worker(self):
        while not self.stop_event.is_set():
            run_id = self.work.get()
            if run_id is None:
                return
            with self.queue_lock:
                self.enqueued.discard(run_id)
            try:
                self._process(run_id)
            except Exception as exc:
                self.storage.update_run(run_id, status="failed", last_error=str(exc))

    def _resolve_provider_label(self, member):
        if member.get("service") in ("mock", "模拟模型"):
            return "模拟模型"
        if member.get("provider_name"):
            return member["provider_name"]
        pid = member.get("provider_id")
        if pid:
            p = self.storage.get_provider(int(pid), include_secrets=False)
            if p:
                return p["name"]
        p = self.storage.get_default_provider(include_secrets=False)
        return p["name"] if p else "真实模型"

    def _process(self, run_id):
        run = self.storage.get_run(run_id)
        if not run or run["status"] in ("stopped", "completed"):
            return
        self.storage.update_run(run_id, status="running", last_error=None)
        self._emit_run_updated(run_id, "running")
        if run["mode"] == "direct":
            self._direct(run_id)
            return
        phase = run["phase"] or "coordinator"
        if phase not in PHASES:
            phase = "coordinator"
        member = self._member_for_phase(run["members"], phase)
        attempt_no = self.storage.next_attempt_no(run_id, phase)
        pname = self._resolve_provider_label(member)
        mname = member.get("model") or "simulated"
        attempt_id = self.storage.create_attempt(
            run_id, phase, member["id"], attempt_no, provider_name=pname, model_name=mname
        )
        self._start_stream(
            run_id, attempt_id, mode="collaboration", phase=phase, member=member, pname=pname, mname=mname
        )
        timer = _AttemptTimer()
        on_event = self._make_stream_callback(run_id, attempt_id, is_collab=True, timer=timer)
        run = self._maybe_auto_compact(run, member, extra_tokens=1600)
        request = self._request(run, phase, member, attempt_no)
        raw_content = ""
        t0 = time.monotonic()
        try:
            self._schedule_checkpoint_async(
                run.get("workspace_dir"),
                run_id,
                label=f"{PHASE_TO_ROLE.get(phase, phase)}阶段前",
                kind="pre",
                perm_mode=request.get("permission_mode"),
            )
            timer.reset_start()
            t0 = timer.started_mono
            p_kind_collab = self._resolve_member_provider_kind(member)
            if p_kind_collab == "http":
                request["drain_steers"] = lambda rid=run_id: self._drain_steers(rid)
                with self._steer_lock:
                    self._active_http_runs.add(int(run_id))
            try:
                try:
                    result = provider_for(member, self.storage).complete(request, on_event=on_event)
                except ProviderError as first_exc:
                    if _is_context_overflow_error(first_exc):
                        cres = self.compact_run(
                            run_id,
                            keep_recent=2,
                            auto=True,
                            force=True,
                            reason_label="超出模型上下文窗口，自动深度压缩重试",
                        )
                        if cres.get("compacted"):
                            run = self.storage.get_run(run_id) or run
                            request = self._request(run, phase, member, attempt_no)
                            if p_kind_collab == "http":
                                request["drain_steers"] = lambda rid=run_id: self._drain_steers(rid)
                            timer.reset_start()
                            t0 = timer.started_mono
                            result = provider_for(member, self.storage).complete(request, on_event=on_event)
                        else:
                            raise
                    else:
                        raise
            finally:
                if p_kind_collab == "http":
                    with self._steer_lock:
                        self._active_http_runs.discard(int(run_id))
            timing_stats = timer.finalize()
            duration_ms = timing_stats["duration_ms"]
            usage = dict(result.get("usage") or {}) if isinstance(result.get("usage"), dict) else {}
            usage["decode_ms"] = timing_stats["decode_ms"]
            usage["tool_ms"] = timing_stats["tool_ms"]
            if "ttft_ms" in timing_stats:
                usage["ttft_ms"] = timing_stats["ttft_ms"]
            tokens = _extract_tokens(usage)
            self._schedule_checkpoint_async(
                run.get("workspace_dir"),
                run_id,
                label=f"{PHASE_TO_ROLE.get(phase, phase)}阶段后",
                kind="post",
                perm_mode=request.get("permission_mode"),
            )
            latest = self.storage.get_run(run_id)
            if not latest or latest["status"] == "stopped" or latest["current_attempt"] != attempt_id:
                self._end_stream(run_id, attempt_id)
                self.storage.finish_attempt(attempt_id, "stopped", error_type="stopped", duration_ms=duration_ms)
                if latest:
                    self._notify_superseded(run_id, latest.get("title"), pname, mname, duration_ms)
                return
            raw_content = str(result.get("content", ""))
            try:
                response = extract_json_object(raw_content)
            except (json.JSONDecodeError, ValueError, TypeError):
                # 兜底：当真实 Agent 经过多轮工具调用后直接输出了完整中文 Markdown 报告而非 JSON 包装时，平滑接管不白白丢弃成果
                cleaned_raw = re.sub(r"<[｜|]+\s*DSML\s*[｜|]+[\s\S]*$", "", raw_content).strip()
                if not cleaned_raw:
                    raise
                fallback_outcome = "delivered"
                if phase == "reviewer":
                    low_raw = cleaned_raw.lower()
                    if any(k in low_raw for k in ("revise", "退回修改", "不通过", "需要返工", "未通过")):
                        fallback_outcome = "revise"
                    else:
                        fallback_outcome = "pass"
                response = {"outcome": fallback_outcome, "content": cleaned_raw, "question": None}
                if phase == "coordinator":
                    low_raw = cleaned_raw.lower()
                    response["difficulty"] = "hard" if any(k in low_raw for k in ('"hard"', "困难", "复杂架构", "高难度")) else "easy"
            outcome = response.get("outcome")
            content = str(response.get("content", "")).strip()
            question = response.get("question")
            if question is not None:
                question = str(question).strip() or None
            if outcome not in ALLOWED_OUTCOMES[phase] or (outcome == "needs_user" and not question):
                raise ProviderError("invalid_response", "协作模型返回的阶段结果字段不合法")
            if not content:
                content = question or "本阶段已完成。"

            if outcome == "needs_user":
                updates = {"status": "waiting_user", "pending_question": question, "resume_phase": phase}
                should_enqueue = False
            elif phase == "reviewer" and outcome == "revise":
                if attempt_no >= 3:
                    updates = {"status": "failed", "last_error": "复核退回次数已达到上限（3 次），请补充要求后继续"}
                    should_enqueue = False
                else:
                    updates = {"phase": "executor", "status": "queued"}
                    should_enqueue = True
            elif phase == "reporter":
                updates = {"status": "completed", "phase": phase}
                should_enqueue = False
            else:
                updates = {"phase": PHASES[PHASES.index(phase) + 1], "status": "queued"}
                should_enqueue = True

            routing_info = None
            if phase == "coordinator" and outcome == "delivered":
                exec_idx = next((idx for idx, m in enumerate(run["members"]) if m.get("role") == "执行"), None)
                if exec_idx is not None:
                    ar = run["members"][exec_idx].get("auto_route")
                    if isinstance(ar, dict) and ar.get("enabled") and ar.get("easy") and ar.get("hard"):
                        raw_diff = str(response.get("difficulty") or "").strip().lower()
                        is_hard = raw_diff in ("hard", "困难", "复杂", "complex", "high", "difficult")
                        diff_key = "hard" if is_hard else "easy"
                        chosen = ar[diff_key]
                        updated_members = [dict(m) for m in run["members"]]
                        exec_m = dict(updated_members[exec_idx])
                        exec_m["service"] = chosen["service"]
                        exec_m["model"] = chosen["model"]
                        exec_m["effort"] = chosen.get("effort", "")
                        exec_m["provider_name"] = chosen.get("provider_name") or exec_m.get("provider_name", "")
                        if chosen.get("provider_id") is not None:
                            exec_m["provider_id"] = chosen["provider_id"]
                        else:
                            exec_m.pop("provider_id", None)
                        updated_members[exec_idx] = exec_m
                        self.storage.update_run_members(run_id, updated_members)
                        reason = str(response.get("route_reason") or "").strip()
                        target_label = chosen.get("label") or chosen["model"]
                        routing_info = {
                            "difficulty": diff_key,
                            "label": "困难" if is_hard else "简单",
                            "target_label": target_label,
                            "target_model": chosen["model"],
                            "target_provider": chosen.get("provider_name", ""),
                            "reason": reason,
                        }

            meta = {
                "phase": phase,
                "role": member.get("role", ""),
                "owner_id": member.get("id", ""),
                "provider_name": pname,
                "model": mname,
                "tokens": tokens,
                "usage": usage,
                "duration_ms": duration_ms,
                "outcome": outcome,
                "attempt_no": attempt_no,
            }
            if routing_info:
                meta["routing"] = routing_info
            if result.get("reasoning"):
                meta["reasoning"] = str(result["reasoning"])
            if result.get("trace"):
                meta["trace"] = result["trace"]
            committed = self.storage.commit_stage_result(
                run_id,
                attempt_id,
                member["display_name"],
                content,
                message_type="stage_result",
                run_updates=updates,
                meta=meta,
                tokens=tokens,
                duration_ms=duration_ms,
                usage=usage,
            )
            self._end_stream(run_id, attempt_id)
            if committed and should_enqueue:
                self._emit_run_updated(run_id, f"stage:{phase}")
                self.enqueue(run_id)
            elif committed:
                self._emit_run_updated(run_id, updates.get("status") or "committed")
                if updates.get("status") == "completed":
                    notify_windows(APP_NAME, f"任务已完成：{run['title']}")
                elif updates.get("status") == "waiting_user":
                    notify_windows(APP_NAME, f"需要你确认：{run['title']}")
                elif updates.get("status") == "failed":
                    notify_windows(APP_NAME, f"执行遇到问题：{run['title']}")
            elif not committed:
                self._notify_superseded(run_id, run.get("title"), pname, mname, duration_ms)
        except ProviderError as exc:
            snap = self.get_stream_snapshot(run_id)
            partial_note = ""
            if snap and snap.get("attempt_id") == attempt_id:
                tool_cnt = sum(1 for st in (snap.get("trace") or []) if st.get("type") == "tool")
                partial_txt = str(snap.get("content") or "").strip()
                if tool_cnt > 0 or partial_txt:
                    partial_note = f"（中止前已执行 {tool_cnt} 次工具调用" + (f"，已输出 {len(partial_txt)} 字" if partial_txt else "") + "）"
                    if partial_txt and not raw_content:
                        raw_content = partial_txt
            self._end_stream(run_id, attempt_id)
            duration_ms = int((time.monotonic() - t0) * 1000)
            latest = self.storage.get_run(run_id)
            if latest and (latest["status"] == "stopped" or latest["current_attempt"] != attempt_id):
                self.storage.finish_attempt(attempt_id, "stopped", error_type="stopped", result_ref=raw_content, duration_ms=duration_ms)
                self._notify_superseded(run_id, latest.get("title"), pname, mname, duration_ms, error_text=str(exc))
                return
            self.storage.finish_attempt(
                attempt_id, "failed", error_type=exc.category, result_ref=raw_content, duration_ms=duration_ms
            )
            self.storage.update_run(run_id, status="failed", last_error=f"任务 #{run_id} [{exc.category}]：{exc}{partial_note}")
            self._emit_run_updated(run_id, "failed")
            notify_windows(APP_NAME, f"执行遇到问题：{run['title']}")
        except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            self._end_stream(run_id, attempt_id)
            duration_ms = int((time.monotonic() - t0) * 1000)
            self.storage.finish_attempt(
                attempt_id, "failed", error_type="invalid_response", result_ref=raw_content, duration_ms=duration_ms
            )
            self.storage.update_run(
                run_id,
                status="failed",
                last_error=f"任务 #{run_id} [invalid_response]：模型未按约定 JSON 格式回复（{exc}）",
            )
            self._emit_run_updated(run_id, "failed")

    def _resolve_member_provider_kind(self, member):
        p_kind = str((member or {}).get("service") or "mock").strip()
        if p_kind in ("模拟模型",):
            return "mock"
        if isinstance(member, dict) and member.get("provider_id") is not None:
            try:
                p_cfg = self.storage.get_provider(int(member["provider_id"]), include_secrets=False)
            except (TypeError, ValueError):
                p_cfg = None
            if p_cfg:
                cfg_kind = str(p_cfg.get("kind") or "").strip()
                preset = str(p_cfg.get("preset") or "").strip()
                if cfg_kind in ("codex_cli", "gemini_cli", "dsh_cli", "acp_cli", "http"):
                    return cfg_kind
                if preset in ("codex_cli", "gemini_cli", "dsh_cli", "acp_cli"):
                    return preset
        return "http" if p_kind == "真实模型" else (p_kind or "mock")

    def _direct(self, run_id):
        run = self.storage.get_run(run_id)
        member = (run["members"] or self.default_members())[0]
        phase = "direct"
        attempt_no = self.storage.next_attempt_no(run_id, phase)
        pname = self._resolve_provider_label(member)
        mname = member.get("model") or "simulated"
        attempt_id = self.storage.create_attempt(
            run_id, phase, member["id"], attempt_no, provider_name=pname, model_name=mname
        )
        self._start_stream(
            run_id, attempt_id, mode="direct", phase=phase, member=member, pname=pname, mname=mname
        )
        timer = _AttemptTimer()
        on_event = self._make_stream_callback(run_id, attempt_id, is_collab=False, timer=timer)
        t0 = time.monotonic()
        try:
            ws_summary = summarize_workspace(run.get("workspace_dir"))
            memory_block = get_project_memory_prompt(self.storage, run.get("workspace_dir"))
            p_kind = self._resolve_member_provider_kind(member)
            rules_block = get_enabled_rules_prompt(self.storage, provider_kind=p_kind, workspace_dir=run.get("workspace_dir"))
            skills_block = get_enabled_skills_prompt(self.storage, provider_kind=p_kind, workspace_dir=run.get("workspace_dir"))
            perm_mode = self._current_permission_mode()
            perm_hint = PERMISSION_PROMPT_HINTS.get(perm_mode, PERMISSION_PROMPT_HINTS["read_only"])
            fresh_system_prompt = (
                "你是本地 AI 调度台的智能助手，请用清晰、自然、有条理的中文直接帮助用户完成任务。\n"
                f"当前服务与模型：{pname} / {mname}\n"
                f"{perm_hint}\n"
                f"当前任务：{run['title']}\n"
                f"任务目标：{run['goal']}\n"
                + (f"验收条件：{run['acceptance']}\n" if run.get("acceptance") else "")
                + (
                    f"\n{ws_summary}\n"
                    "【工作区能力】如你需要查看文件、搜索代码、查看 Git/GitHub，或在当前权限允许范围内修改文件/运行命令，"
                    "请直接调用可用工具执行并基于真实结果汇报，不要编造结果，也不要无故让用户手动跑命令。\n"
                    if ws_summary else ""
                )
                + (f"\n{memory_block}\n" if memory_block else "")
                + (f"\n{rules_block}\n" if rules_block else "")
                + (f"\n{skills_block}\n" if skills_block else "")
                + "\n回答支持使用 Markdown 标题、列表、表格和代码块。"
            )
            # HTTP API 模式：借鉴 DeepSeek Harness 锁死第 0 条 system prompt 字节不变，
            # 防止目录文件变化或权限切换导致整段前缀 KV Cache 从第 1 个 token 失效；仅将变更追加在最新用户消息前
            http_delta_note = ""
            if p_kind == "http":
                prefix_handle = self.storage.get_cli_session_handle(run_id, "http_prefix")
                if (
                    isinstance(prefix_handle, dict)
                    and prefix_handle.get("base_system")
                    and prefix_handle.get("workspace_dir") == str(run.get("workspace_dir") or "").strip()
                    and prefix_handle.get("model") == str(mname or "")
                ):
                    system_prompt = str(prefix_handle["base_system"])
                    deltas = []
                    if prefix_handle.get("last_perm_mode") != perm_mode:
                        deltas.append(f"【权限状态更新】{perm_hint}")
                    if ws_summary and prefix_handle.get("last_ws_summary") != ws_summary:
                        deltas.append(f"【工作区目录更新】\n{ws_summary}")
                    if deltas:
                        http_delta_note = "\n".join(deltas)
                        self.storage.save_cli_session_handle(run_id, "http_prefix", {
                            **prefix_handle,
                            "last_perm_mode": perm_mode,
                            "last_ws_summary": ws_summary,
                        })
                else:
                    system_prompt = fresh_system_prompt
                    self.storage.save_cli_session_handle(run_id, "http_prefix", {
                        "base_system": fresh_system_prompt,
                        "workspace_dir": str(run.get("workspace_dir") or "").strip(),
                        "model": str(mname or ""),
                        "last_perm_mode": perm_mode,
                        "last_ws_summary": ws_summary,
                    })
            else:
                system_prompt = fresh_system_prompt

            run = self._maybe_auto_compact(run, member, extra_tokens=estimate_tokens(system_prompt))

            def _build_direct_payload(cur_run):
                hist = self.storage.get_messages(run_id, 0)["messages"]
                until_id = int(cur_run.get("summary_until_msg_id") or 0)
                ctx_sum = str(cur_run.get("context_summary") or "").strip()
                msgs = [{"role": "system", "content": system_prompt}]
                if ctx_sum:
                    msgs.append({"role": "user", "content": f"以下是此前的早期对话压缩摘要，请作为背景延续：\n\n{ctx_sum}"})
                imgs = []
                latest_imgs = []
                ex_dirs = []
                real_hist = [m for m in hist if m.get("sender_type") != "system" and int(m["id"]) > until_id]
                last_user_idx = next((idx for idx in range(len(real_hist) - 1, -1, -1) if real_hist[idx].get("sender_type") == "user"), -1)
                if real_hist:
                    for idx, m in enumerate(real_hist):
                        msg_text = m["content"]
                        atts = (m.get("meta") or {}).get("attachments") or []
                        if atts:
                            att_txt, im_list, d_list = _expand_attachments_for_prompt(atts)
                            if att_txt:
                                msg_text = f"{msg_text}\n\n{att_txt}"
                            for im in im_list:
                                if im not in imgs:
                                    imgs.append(im)
                                if idx == last_user_idx and im not in latest_imgs:
                                    latest_imgs.append(im)
                            for d in d_list:
                                if d not in ex_dirs:
                                    ex_dirs.append(d)
                        if idx == last_user_idx and http_delta_note:
                            msg_text = f"{http_delta_note}\n\n{msg_text}"
                        msgs.append({
                            "role": "user" if m["sender_type"] == "user" else "assistant",
                            "content": msg_text,
                        })
                elif not ctx_sum:
                    msgs.append({
                        "role": "user",
                        "content": f"请帮我完成这个任务：\n{cur_run['goal']}"
                        + (f"\n\n要求/验收标准：{cur_run['acceptance']}" if cur_run.get("acceptance") else ""),
                    })
                ws_clean = str(cur_run.get("workspace_dir") or "").strip()
                handle_key = f"{p_kind}:{ws_clean}"
                req = self._request(cur_run, phase, member, attempt_no)
                req["messages"] = msgs
                req["images"] = imgs
                req["latest_images"] = latest_imgs
                req["extra_dirs"] = ex_dirs
                req["session_key"] = f"run:{run_id}:direct:{ws_clean}"
                if p_kind in ("codex_cli", "gemini_cli", "dsh_cli", "acp_cli"):
                    req["persisted_session"] = self.storage.get_cli_session_handle(run_id, handle_key)
                    req["on_session_update"] = lambda meta, rid=run_id, hk=handle_key: self.storage.save_cli_session_handle(rid, hk, meta)
                preview = next((m["content"][:28] for m in reversed(real_hist) if m.get("sender_type") == "user"), cur_run["title"][:28])
                return req, preview

            request, last_user_preview = _build_direct_payload(run)
            self._schedule_checkpoint_async(
                run.get("workspace_dir"),
                run_id,
                label=f"第 {attempt_no} 轮前：{last_user_preview}",
                kind="pre",
                perm_mode=perm_mode,
            )
            timer.reset_start()
            t0 = timer.started_mono
            if p_kind == "http":
                request["drain_steers"] = lambda rid=run_id: self._drain_steers(rid)
                with self._steer_lock:
                    self._active_http_runs.add(int(run_id))
            try:
                try:
                    result = provider_for(member, self.storage).complete(request, on_event=on_event)
                except ProviderError as first_exc:
                    if _is_context_overflow_error(first_exc):
                        cres = self.compact_run(
                            run_id,
                            keep_recent=2,
                            auto=True,
                            force=True,
                            reason_label="超出模型上下文窗口，自动深度压缩重试",
                        )
                        if cres.get("compacted"):
                            run = self.storage.get_run(run_id) or run
                            request, last_user_preview = _build_direct_payload(run)
                            if p_kind == "http":
                                request["drain_steers"] = lambda rid=run_id: self._drain_steers(rid)
                            timer.reset_start()
                            t0 = timer.started_mono
                            result = provider_for(member, self.storage).complete(request, on_event=on_event)
                        else:
                            raise
                    else:
                        raise
            finally:
                if p_kind == "http":
                    with self._steer_lock:
                        self._active_http_runs.discard(int(run_id))
            timing_stats = timer.finalize()
            duration_ms = timing_stats["duration_ms"]
            usage = dict(result.get("usage") or {}) if isinstance(result.get("usage"), dict) else {}
            usage["decode_ms"] = timing_stats["decode_ms"]
            usage["tool_ms"] = timing_stats["tool_ms"]
            if "ttft_ms" in timing_stats:
                usage["ttft_ms"] = timing_stats["ttft_ms"]
            tokens = _extract_tokens(usage)
            self._schedule_checkpoint_async(
                run.get("workspace_dir"),
                run_id,
                label=f"第 {attempt_no} 轮后：{last_user_preview}",
                kind="post",
                perm_mode=perm_mode,
            )
            latest = self.storage.get_run(run_id)
            if not latest or latest["status"] == "stopped" or latest["current_attempt"] != attempt_id:
                self._end_stream(run_id, attempt_id)
                self.storage.finish_attempt(attempt_id, "stopped", error_type="stopped", duration_ms=duration_ms)
                if latest:
                    self._notify_superseded(run_id, latest.get("title"), pname, mname, duration_ms)
                return
            meta = {
                "phase": "direct",
                "role": member.get("role", "执行"),
                "owner_id": member.get("id", ""),
                "provider_name": pname,
                "model": mname,
                "tokens": tokens,
                "usage": usage,
                "duration_ms": duration_ms,
            }
            if result.get("reasoning"):
                meta["reasoning"] = str(result["reasoning"])
            if result.get("trace"):
                meta["trace"] = result["trace"]
            committed = self.storage.commit_stage_result(
                run_id,
                attempt_id,
                member["display_name"],
                result["content"],
                message_type="message",
                run_updates={"phase": "direct", "status": "completed", "last_error": None},
                meta=meta,
                tokens=tokens,
                duration_ms=duration_ms,
                usage=usage,
            )
            self._end_stream(run_id, attempt_id)
            if committed:
                self._emit_run_updated(run_id, "completed")
                notify_windows(APP_NAME, f"任务已完成：{run['title']}")
            else:
                self._notify_superseded(run_id, run.get("title"), pname, mname, duration_ms)
        except ProviderError as exc:
            self._end_stream(run_id, attempt_id)
            duration_ms = int((time.monotonic() - t0) * 1000)
            latest = self.storage.get_run(run_id)
            if latest and (latest["status"] == "stopped" or latest["current_attempt"] != attempt_id):
                self.storage.finish_attempt(attempt_id, "stopped", error_type="stopped", duration_ms=duration_ms)
                self._notify_superseded(run_id, latest.get("title"), pname, mname, duration_ms, error_text=str(exc))
                return
            self.storage.finish_attempt(attempt_id, "failed", error_type=exc.category, duration_ms=duration_ms)
            self.storage.update_run(run_id, status="failed", last_error=f"任务 #{run_id} [{exc.category}]：{exc}")
            self._emit_run_updated(run_id, "failed")
            notify_windows(APP_NAME, f"执行遇到问题：{run['title']}")

    def _member_for_phase(self, members, phase):
        if not members:
            return self.default_members()[0]
        role = PHASE_TO_ROLE.get(phase, "执行")
        found = next((m for m in members if m.get("role") == role), None)
        if found:
            return found
        if phase == "reporter":
            return next((m for m in members if m.get("role") == "协调"), members[0])
        return members[0]

    def _request(self, run, phase, member, attempt_no):
        history = self.storage.get_messages(run["id"], 0)["messages"]
        allowed_str = " / ".join(sorted(ALLOWED_OUTCOMES.get(phase, {"delivered"})))
        exec_member = next((m for m in (run.get("members") or []) if m.get("role") == "执行"), None)
        has_auto_route = (
            phase == "coordinator"
            and isinstance(exec_member, dict)
            and isinstance(exec_member.get("auto_route"), dict)
            and bool(exec_member["auto_route"].get("enabled"))
        )
        if has_auto_route:
            ar = exec_member["auto_route"]
            easy_name = (ar.get("easy") or {}).get("label") or (ar.get("easy") or {}).get("model") or "简单模型"
            hard_name = (ar.get("hard") or {}).get("label") or (ar.get("hard") or {}).get("model") or "困难模型"
            system_prompt = (
                f"{PHASE_INSTRUCTIONS.get(phase, '')}\n\n"
                "【难度评估与自动分流】你还必须判断当前任务的难易程度，为下一阶段「执行」分派最合适的模型：\n"
                f"- easy（简单）：常识问答、简单文案、常规改写、单步信息整理、基础脚本 → 交给 {easy_name}\n"
                f"- hard（困难）：复杂逻辑推理、多模块架构设计、疑难排错、深度代码编写、高标准方案 → 交给 {hard_name}\n\n"
                "【严格输出要求】你必须且只能输出一个合法的 JSON 对象（不要在 JSON 前后添加其他解释文字），格式如下：\n"
                f'{{"outcome": "{allowed_str} 之一", "difficulty": "easy 或 hard", "route_reason": "一句话说明难度判断依据", "content": "本阶段的详细中文结果（支持 Markdown）", "question": null}}\n'
                '注意：只有当 outcome 为 "needs_user" 时，question 才填写给用户的具体问题，否则必须为 null。'
            )
        else:
            system_prompt = (
                f"{PHASE_INSTRUCTIONS.get(phase, '')}\n\n"
                "【严格输出要求】你必须且只能输出一个合法的 JSON 对象（不要在 JSON 前后添加其他解释文字），格式如下：\n"
                f'{{"outcome": "{allowed_str} 之一", "content": "本阶段的详细中文结果（支持 Markdown）", "question": null}}\n'
                '注意：只有当 outcome 为 "needs_user" 时，question 才填写给用户的具体问题，否则必须为 null。'
            )
        is_collab = run.get("mode") == "collaboration"
        # 按阶段差异化权限与工具预算：防止协调/复核重复扫全仓，汇报阶段零工具纯汇总
        global_perm = self._current_permission_mode()
        if is_collab and phase == "reporter":
            perm_mode = "read_only"
            disable_tools = True
            max_tool_rounds = 1
            max_tool_calls = 0
        elif is_collab and phase == "coordinator":
            perm_mode = "read_only"
            disable_tools = False
            max_tool_rounds = 3
            max_tool_calls = 6
        elif is_collab and phase == "reviewer":
            perm_mode = "read_only"
            disable_tools = False
            max_tool_rounds = 5
            max_tool_calls = 20
        else:
            perm_mode = global_perm
            disable_tools = False
            max_tool_rounds = 8
            max_tool_calls = None

        ws_summary = "" if (is_collab and phase == "reporter") else summarize_workspace(run.get("workspace_dir"))
        diff_stat = _get_git_diff_stat(run.get("workspace_dir")) if (is_collab and phase == "reviewer") else ""
        perm_hint = PERMISSION_PROMPT_HINTS.get(perm_mode, PERMISSION_PROMPT_HINTS["read_only"])
        memory_block = get_project_memory_prompt(self.storage, run.get("workspace_dir"))
        member_svc = self._resolve_member_provider_kind(member)
        rules_block = get_enabled_rules_prompt(
            self.storage,
            provider_kind=member_svc,
            workspace_dir=run.get("workspace_dir"),
            strip_plan_gate=is_collab,
        )
        skills_block = "" if (is_collab and phase == "reporter") else get_enabled_skills_prompt(self.storage, provider_kind=member_svc, workspace_dir=run.get("workspace_dir"))
        if memory_block:
            system_prompt = f"{system_prompt}\n\n{memory_block}"
        if rules_block:
            system_prompt = f"{system_prompt}\n\n{rules_block}"
        if skills_block:
            system_prompt = f"{system_prompt}\n\n{skills_block}"

        if is_collab and phase == "reporter":
            ws_tool_hint = "\n\n【汇总约束】本阶段禁止调用工具，请直接基于下方执行交付物与复核结论整理最终报告。"
        elif is_collab and phase == "coordinator":
            ws_tool_hint = f"\n\n【轻度定位约束】{perm_hint}最多查阅 1～3 个关键入口文件即可拆解清单，禁止全仓扫描，把深度排查留给执行者。"
        elif is_collab and phase == "reviewer":
            ws_tool_hint = f"\n\n【靶向复核约束】{perm_hint}请优先对照改动清单与 Git 变更摘要抽查相关代码，不要重扫无关目录。"
        else:
            ws_tool_hint = (
                f"\n\n【工作区能力】{perm_hint}请优先直接调用可用工具获取真实信息或完成修改后再交付，不要编造内容，也不要仅丢给用户命令行脚本。"
                if ws_summary else f"\n\n【权限说明】{perm_hint}"
            )
        task_brief = (
            f"【任务标题】{run['title']}\n"
            f"【任务目标】{run['goal']}\n"
            f"【验收条件】{run['acceptance'] or '无特殊要求'}\n"
            f"【当前阶段】{PHASE_TO_ROLE.get(phase, phase)}（第 {attempt_no} 次尝试）"
            + (f"\n\n【工作区信息】\n{ws_summary}" if ws_summary else "")
            + (f"\n\n{diff_stat}" if diff_stat else "")
            + ws_tool_hint
        )
        messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": task_brief}]
        all_images = []
        all_extra_dirs = []
        summary_until = int(run.get("summary_until_msg_id") or 0)
        ctx_summary = str(run.get("context_summary") or "").strip()
        active_history = [item for item in history if item.get("sender_type") != "system" and int(item["id"]) > summary_until]

        def _render_item_body(item, max_chars=None):
            body = item["content"]
            if max_chars is not None and len(body) > max_chars:
                body = _trim_text(body, max_chars)
            atts = (item.get("meta") or {}).get("attachments") or []
            if atts:
                att_txt, imgs, dirs = _expand_attachments_for_prompt(atts)
                if att_txt:
                    body = f"{body}\n\n{att_txt}"
                for im in imgs:
                    if im not in all_images:
                        all_images.append(im)
                for d in dirs:
                    if d not in all_extra_dirs:
                        all_extra_dirs.append(d)
            return body

        parts = []
        if ctx_summary:
            parts.append(ctx_summary)

        if active_history:
            # 协作模式按阶段最小必要交接：只向下一位传递本轮相关最新产出，旧草稿自动折叠
            if run.get("mode") == "collaboration" and phase in PHASES:
                user_items = [m for m in active_history if m.get("sender_type") == "user"]
                coord_items = [m for m in active_history if (m.get("meta") or {}).get("phase") == "coordinator"]
                exec_items = [m for m in active_history if (m.get("meta") or {}).get("phase") == "executor"]
                review_items = [m for m in active_history if (m.get("meta") or {}).get("phase") == "reviewer"]
                report_items = [m for m in active_history if (m.get("meta") or {}).get("phase") == "reporter"]
                known_ids = {id(m) for m in (user_items + coord_items + exec_items + review_items + report_items)}
                other_items = [m for m in active_history if id(m) not in known_ids]

                if phase == "coordinator":
                    for u in user_items:
                        parts.append(f"### 用户要求\n{_render_item_body(u)}")
                    if coord_items:
                        parts.append(f"### 本轮此前协调记录（简述）\n{_summarize_single_message(coord_items[-1], max_chars=420)}")
                elif phase == "executor":
                    for u in user_items:
                        parts.append(f"### 用户要求与补充\n{_render_item_body(u)}")
                    if coord_items:
                        parts.append(f"### 协调员执行清单（{coord_items[-1]['sender_name']}）\n{_render_item_body(coord_items[-1])}")
                    if exec_items:
                        # 返工时不重复塞入旧执行全文，仅留简述避免雪球膨胀
                        prev_exec_brief = "\n".join(_summarize_single_message(x, max_chars=280) for x in exec_items[-2:])
                        parts.append(f"### 本轮前序执行版本简述（已退回，仅作避坑参考）\n{prev_exec_brief}")
                    if review_items:
                        parts.append(f"### 复核员最新修改意见（{review_items[-1]['sender_name']}）\n{_render_item_body(review_items[-1])}")
                elif phase == "reviewer":
                    for u in user_items:
                        parts.append(f"### 用户要求与补充\n{_render_item_body(u)}")
                    if coord_items:
                        parts.append(f"### 协调员执行清单要点（{coord_items[-1]['sender_name']}）\n{_render_item_body(coord_items[-1], max_chars=3200)}")
                    if review_items:
                        parts.append(f"### 上一次复核退回要点（请核对是否已逐项修复）\n{_summarize_single_message(review_items[-1], max_chars=520)}")
                    if exec_items:
                        parts.append(f"### 执行者最新交付物（{exec_items[-1]['sender_name']}，请重点审查本版）\n{_render_item_body(exec_items[-1])}")
                elif phase == "reporter":
                    for u in user_items:
                        parts.append(f"### 用户要求与补充\n{_render_item_body(u)}")
                    if exec_items:
                        parts.append(f"### 最终通过的执行交付物（{exec_items[-1]['sender_name']}）\n{_render_item_body(exec_items[-1])}")
                    if review_items:
                        parts.append(f"### 最终复核结论（{review_items[-1]['sender_name']}）\n{_render_item_body(review_items[-1])}")
                    elif coord_items:
                        parts.append(f"### 协调计划（{coord_items[-1]['sender_name']}）\n{_render_item_body(coord_items[-1], max_chars=2400)}")
                for ot in other_items[-2:]:
                    parts.append(f"### {ot['sender_name']}\n{_render_item_body(ot, max_chars=1600)}")
            else:
                for item in active_history:
                    parts.append(f"### {item['sender_name']}\n{_render_item_body(item)}")

        if parts:
            transcript = "\n\n".join(parts)
            messages.append({
                "role": "user",
                "content": f"以下是与当前阶段相关的上下文交接材料，请在此基础上完成当前阶段工作：\n\n{transcript}",
            })
        return {
            "run_id": int(run["id"]),
            "title": run["title"],
            "goal": run["goal"],
            "phase": phase,
            "attempt_no": attempt_no,
            "member": member,
            "workspace_dir": "" if (is_collab and phase == "reporter") else run.get("workspace_dir", ""),
            "permission_mode": perm_mode,
            "disable_tools": disable_tools,
            "max_tool_rounds": max_tool_rounds,
            "max_tool_calls": max_tool_calls,
            "messages": messages,
            "images": all_images,
            "extra_dirs": all_extra_dirs,
            "user_reply_count": sum(1 for item in history if item["sender_type"] == "user"),
        }
