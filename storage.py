import base64
import ctypes
from ctypes import wintypes
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

DPAPI_PREFIX = "dpapi:v1:"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def protect_secret(plaintext):
    """Encrypt a secret at rest using Windows DPAPI (current-user scope). No-op on non-Windows."""
    raw = str(plaintext or "").strip()
    if not raw or raw.startswith(DPAPI_PREFIX):
        return raw
    if os.name != "nt":
        return raw
    try:
        data = raw.encode("utf-8")
        buf = ctypes.create_string_buffer(data, len(data))
        in_blob = _DATA_BLOB(len(data), buf)
        out_blob = _DATA_BLOB()
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        if ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)
        ):
            try:
                enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                return DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")
            finally:
                ctypes.windll.kernel32.LocalFree(out_blob.pbData)
    except Exception:
        pass
    return raw


def unprotect_secret(stored):
    """Decrypt a DPAPI-protected secret (transparently returning legacy plaintext if not prefixed)."""
    raw = str(stored or "").strip()
    if not raw or not raw.startswith(DPAPI_PREFIX):
        return raw
    if os.name != "nt":
        return ""
    try:
        enc = base64.b64decode(raw[len(DPAPI_PREFIX) :].encode("ascii"))
        buf = ctypes.create_string_buffer(enc, len(enc))
        in_blob = _DATA_BLOB(len(enc), buf)
        out_blob = _DATA_BLOB()
        if ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)
        ):
            try:
                return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
            finally:
                ctypes.windll.kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return ""
    return ""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def mask_secret(secret):
    value = str(secret or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}****{value[-4:]}"


def estimate_tokens(text):
    """Lightweight CJK-aware token count estimate for context breakdown."""
    s = str(text or "")
    if not s:
        return 0
    cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef")
    other = len(s) - cjk
    return max(1, int(round(cjk * 0.72 + other * 0.26)))


def infer_context_limit(model_name, provider_name=""):
    """Infer model context window size (tokens) from model/provider name."""
    m = str(model_name or "").lower()
    p = str(provider_name or "").lower()
    if "gemini" in m or "deepseek-flash" in m or "deepseek-v4" in m or ("antigravity" in p and m in ("", "auto", "default")):
        return 1_000_000
    if "claude" in m:
        return 200_000
    if "gpt-6" in m or "gpt-5" in m or ("codex" in p and m in ("", "auto", "default")):
        return 400_000
    if "o3" in m or "o4" in m or "o1" in m:
        return 200_000
    if "ollama" in p or any(k in m for k in ("llama", "mistral", "gemma", "phi-", "qwen2.5:")):
        return 32_000
    if "deepseek" in m or "qwen" in m or "kimi" in m or "moonshot" in m or "glm" in m or "gpt-4" in m:
        return 128_000
    return 128_000


def compute_compaction_threshold(model_name, provider_name="", quality_cap=120_000):
    """Return (trigger_tokens, model_limit) using min(70% of model window, quality_cap)."""
    limit = infer_context_limit(model_name, provider_name)
    trigger = min(int(limit * 0.70), int(quality_cap))
    return max(8_000, trigger), limit


class Storage:
    def __init__(self, path):
        self.path = str(path)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS projects (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT NOT NULL,
              path TEXT NOT NULL,
              section TEXT NOT NULL DEFAULT '默认',
              pinned INTEGER NOT NULL DEFAULT 0,
              collapsed INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              title TEXT NOT NULL,
              goal TEXT NOT NULL,
              acceptance TEXT NOT NULL DEFAULT '',
              mode TEXT NOT NULL,
              members_json TEXT NOT NULL,
              phase TEXT NOT NULL DEFAULT 'coordinator',
              status TEXT NOT NULL DEFAULT 'queued',
              current_attempt INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              pending_question TEXT,
              resume_phase TEXT,
              workspace_dir TEXT NOT NULL DEFAULT '',
              project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
              archived INTEGER NOT NULL DEFAULT 0,
              total_tokens INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
              sender_type TEXT NOT NULL,
              sender_name TEXT NOT NULL,
              content TEXT NOT NULL,
              message_type TEXT NOT NULL DEFAULT 'message',
              meta_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS attempts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
              phase TEXT NOT NULL,
              owner_id TEXT NOT NULL,
              attempt_no INTEGER NOT NULL,
              status TEXT NOT NULL,
              error_type TEXT,
              input_ref TEXT,
              result_ref TEXT,
              provider_name TEXT NOT NULL DEFAULT '',
              model_name TEXT NOT NULL DEFAULT '',
              tokens INTEGER NOT NULL DEFAULT 0,
              duration_ms INTEGER NOT NULL DEFAULT 0,
              usage_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL,
              finished_at TEXT
            );
            CREATE TABLE IF NOT EXISTS providers (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT NOT NULL,
              kind TEXT NOT NULL DEFAULT 'http',
              preset TEXT NOT NULL DEFAULT 'custom',
              base_url TEXT NOT NULL,
              api_key TEXT NOT NULL DEFAULT '',
              default_model TEXT NOT NULL,
              models_json TEXT NOT NULL DEFAULT '[]',
              is_default INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_config (
              key TEXT PRIMARY KEY,
              value_json TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            """)
            self._migrate()
            self.conn.commit()
            self._maybe_auto_optimize()

    def _maybe_auto_optimize(self):
        """Lightweight periodic maintenance on startup (runs at most once every 7 days)."""
        try:
            last_raw = self.get_config("last_db_maintenance_ts", 0)
            now_ts = int(datetime.now(timezone.utc).timestamp())
            if now_ts - int(last_raw or 0) >= 7 * 86400:
                self.conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                self.conn.execute("PRAGMA optimize")
                self.set_config("last_db_maintenance_ts", now_ts)
        except Exception:
            pass

    def _migrate(self):
        """Safely add newly introduced columns to existing databases."""
        migrations = [
            ("runs", "workspace_dir", "TEXT NOT NULL DEFAULT ''"),
            ("runs", "project_id", "INTEGER"),
            ("runs", "archived", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "pinned", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "unread", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "section", "TEXT NOT NULL DEFAULT ''"),
            ("runs", "total_tokens", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "round_started_attempt", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "context_summary", "TEXT NOT NULL DEFAULT ''"),
            ("runs", "summary_until_msg_id", "INTEGER NOT NULL DEFAULT 0"),
            ("runs", "worktree_json", "TEXT NOT NULL DEFAULT ''"),
            ("runs", "cli_sessions_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("messages", "meta_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("attempts", "provider_name", "TEXT NOT NULL DEFAULT ''"),
            ("attempts", "model_name", "TEXT NOT NULL DEFAULT ''"),
            ("attempts", "tokens", "INTEGER NOT NULL DEFAULT 0"),
            ("attempts", "duration_ms", "INTEGER NOT NULL DEFAULT 0"),
            ("attempts", "usage_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("providers", "kind", "TEXT NOT NULL DEFAULT 'http'"),
        ]
        for table, col, ddl in migrations:
            cols = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        # 透明升级存量明文 API Key 为 Windows DPAPI 密文
        if os.name == "nt":
            rows = self.conn.execute("SELECT id, api_key FROM providers WHERE api_key != ''").fetchall()
            for row in rows:
                cur_key = str(row["api_key"] or "").strip()
                if cur_key and not cur_key.startswith(DPAPI_PREFIX):
                    enc = protect_secret(cur_key)
                    if enc.startswith(DPAPI_PREFIX):
                        self.conn.execute("UPDATE providers SET api_key=? WHERE id=?", (enc, row["id"]))

    def _run_dict(self, row):
        if not row:
            return None
        d = dict(row)
        d["members"] = json.loads(d.pop("members_json"))
        d["archived"] = bool(d.get("archived", 0))
        d["pinned"] = bool(d.get("pinned", 0))
        d["unread"] = bool(d.get("unread", 0))
        d["section"] = str(d.get("section") or "")
        d["context_summary"] = str(d.get("context_summary") or "")
        d["summary_until_msg_id"] = int(d.get("summary_until_msg_id") or 0)
        raw_wt = d.pop("worktree_json", "")
        try:
            wt = json.loads(raw_wt) if raw_wt else None
            d["worktree"] = wt if isinstance(wt, dict) and wt.get("active") else None
        except Exception:
            d["worktree"] = None
        d.pop("cli_sessions_json", None)
        return d

    def get_cli_session_handle(self, run_id, handle_key):
        with self.lock:
            row = self.conn.execute("SELECT cli_sessions_json FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            try:
                data = json.loads(row["cli_sessions_json"] or "{}")
            except Exception:
                return None
            if not isinstance(data, dict):
                return None
            val = data.get(str(handle_key))
            return dict(val) if isinstance(val, dict) else None

    def save_cli_session_handle(self, run_id, handle_key, handle_dict):
        with self.lock:
            row = self.conn.execute("SELECT cli_sessions_json FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return
            try:
                data = json.loads(row["cli_sessions_json"] or "{}")
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
            data[str(handle_key)] = dict(handle_dict)
            self.conn.execute(
                "UPDATE runs SET cli_sessions_json=? WHERE id=?",
                (json.dumps(data, ensure_ascii=False), run_id),
            )
            self.conn.commit()

    def clear_cli_session_handles(self, run_id):
        with self.lock:
            self.conn.execute("UPDATE runs SET cli_sessions_json='{}' WHERE id=?", (run_id,))
            self.conn.commit()

    def _project_dict(self, row):
        if not row:
            return None
        d = dict(row)
        d["pinned"] = bool(d.get("pinned", 0))
        d["collapsed"] = bool(d.get("collapsed", 0))
        return d

    def _msg_dict(self, row):
        d = dict(row)
        try:
            d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
        except Exception:
            d["meta"] = {}
        return d

    def _provider_dict(self, row, include_secrets=False):
        if not row:
            return None
        d = dict(row)
        d["models"] = json.loads(d.pop("models_json") or "[]")
        d["is_default"] = bool(d.get("is_default"))
        raw_key = unprotect_secret(d.get("api_key", ""))
        d["has_api_key"] = bool(raw_key)
        d["api_key_masked"] = mask_secret(raw_key)
        if include_secrets:
            d["api_key"] = raw_key
        else:
            d.pop("api_key", None)
        return d

    def create_run(self, title, goal, acceptance, mode, members, workspace_dir="", project_id=None):
        stamp = now_iso()
        initial_phase = "direct" if mode == "direct" else "coordinator"
        with self.lock:
            ws = str(workspace_dir or "").strip()
            pid = int(project_id) if project_id is not None and str(project_id).strip() != "" else None
            if pid and not ws:
                proj = self.conn.execute("SELECT path FROM projects WHERE id=?", (pid,)).fetchone()
                if proj:
                    ws = proj["path"]
            cur = self.conn.execute(
                "INSERT INTO runs(title, goal, acceptance, mode, members_json, phase, workspace_dir, project_id, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    title,
                    goal,
                    acceptance,
                    mode,
                    json.dumps(members, ensure_ascii=False),
                    initial_phase,
                    ws,
                    pid,
                    stamp,
                    stamp,
                ),
            )
            if pid:
                self.conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (stamp, pid))
            self.conn.commit()
            return cur.lastrowid

    def get_run(self, run_id):
        with self.lock:
            row = self.conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            result = self._run_dict(row)
            if result:
                result["message_count"] = self.conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE run_id=?", (run_id,)
                ).fetchone()[0]
                result["next_message_id"] = self.conn.execute(
                    "SELECT COALESCE(MAX(id),0)+1 FROM messages WHERE run_id=?", (run_id,)
                ).fetchone()[0]
                result["review_rounds"] = self.conn.execute(
                    "SELECT COUNT(*) FROM attempts WHERE run_id=? AND phase='reviewer' AND status='success' AND id > ?",
                    (run_id, int(result.get("round_started_attempt") or 0)),
                ).fetchone()[0]
                attempt_rows = self.conn.execute(
                    "SELECT id, phase, owner_id, attempt_no, status, error_type, provider_name, model_name, tokens, duration_ms, usage_json, created_at, finished_at "
                    "FROM attempts WHERE run_id=? ORDER BY id ASC",
                    (run_id,),
                ).fetchall()
                attempts_list = [dict(r) for r in attempt_rows]
                result["attempts"] = list(reversed(attempts_list[-20:]))

                # 计算完整的会话统计、Token 用量与上下文占用
                msg_rows = self.conn.execute(
                    "SELECT id, sender_type, content, message_type, created_at FROM messages WHERE run_id=? ORDER BY id ASC", (run_id,)
                ).fetchall()
                user_turns = sum(1 for r in msg_rows if r["sender_type"] == "user")
                if user_turns == 0 and (msg_rows or attempts_list):
                    user_turns = 1
                success_steps = sum(1 for a in attempts_list if a["status"] == "success")
                total_steps = len(attempts_list)
                model_duration_ms = sum(int(a.get("duration_ms") or 0) for a in attempts_list)
                avg_step_ms = int(round(model_duration_ms / success_steps)) if success_steps > 0 else 0

                tot_tokens = 0
                tot_input = 0
                tot_uncached = 0
                tot_cached = 0
                tot_output = 0
                tot_reasoning = 0
                tot_decode_ms = 0
                tot_tool_ms = 0
                decode_output_tokens = 0
                ttft_samples = []
                latest_input = 0
                latest_output = 0
                latest_input_at = ""
                latest_input_cached = 0
                last_model = ""
                last_provider = ""

                for a in attempts_list:
                    if a.get("model_name"):
                        last_model = a["model_name"]
                    if a.get("provider_name"):
                        last_provider = a["provider_name"]
                    u = {}
                    try:
                        u = json.loads(a.get("usage_json") or "{}")
                    except Exception:
                        u = {}
                    if not isinstance(u, dict):
                        u = {}
                    a_tot = int(u.get("total_tokens") or a.get("tokens") or 0)
                    a_in = int(u.get("input_tokens") or 0)
                    a_cached = int(u.get("cached_tokens") or 0)
                    a_uncached = int(u.get("uncached_input_tokens") or max(0, a_in - a_cached))
                    a_out = int(u.get("output_tokens") or 0)
                    a_reason = int(u.get("reasoning_tokens") or 0)
                    a_dec_ms = int(u.get("decode_ms") or 0)
                    a_tool_ms = int(u.get("tool_ms") or 0)
                    a_ttft = u.get("ttft_ms")

                    tot_tokens += a_tot
                    tot_input += a_in
                    tot_cached += a_cached
                    tot_uncached += a_uncached
                    tot_output += a_out
                    tot_reasoning += a_reason
                    if a_dec_ms > 0:
                        tot_decode_ms += a_dec_ms
                        decode_output_tokens += a_out if a_out > 0 else a_tot
                    if a_tool_ms > 0:
                        tot_tool_ms += a_tool_ms
                    if a_ttft is not None:
                        try:
                            ttft_samples.append(max(0, int(a_ttft)))
                        except (TypeError, ValueError):
                            pass
                    if a_in > 0:
                        latest_input = a_in
                        latest_output = a_out
                        latest_input_at = str(a.get("created_at") or "")
                        latest_input_cached = a_cached

                if tot_tokens == 0 and int(result.get("total_tokens") or 0) > 0:
                    tot_tokens = int(result["total_tokens"])

                cache_hit_pct = int(round(tot_cached / tot_input * 100)) if tot_input > 0 else None
                latest_cache_hit_pct = (
                    int(round(latest_input_cached / latest_input * 100)) if latest_input > 0 else None
                )
                e2e_tps = 0
                if model_duration_ms > 0:
                    tps_basis = tot_output if tot_output > 0 else tot_tokens
                    e2e_tps = int(round(tps_basis / (model_duration_ms / 1000.0))) if tps_basis > 0 else 0
                if tot_decode_ms > 0 and decode_output_tokens > 0:
                    tps = int(round(decode_output_tokens / (tot_decode_ms / 1000.0)))
                else:
                    tps = e2e_tps
                avg_ttft_ms = int(round(sum(ttft_samples) / len(ttft_samples))) if ttft_samples else None

                # 上下文拆解（按当前阶段模型上限 + 有效上下文锚点计算）
                members = result.get("members") or []
                phase_role_map = {"coordinator": "协调", "executor": "执行", "reviewer": "复核", "reporter": "汇报"}
                cur_phase = str(result.get("phase") or "coordinator")
                if result.get("mode") == "collaboration":
                    want_role = phase_role_map.get(cur_phase, "协调")
                    active_member = next((m for m in members if m.get("role") == want_role), members[0] if members else {})
                else:
                    active_member = members[0] if members else {}
                ctx_model = active_member.get("model") or last_model or ""
                ctx_provider = active_member.get("provider_name") or last_provider or ""
                trigger_tokens, limit_tokens = compute_compaction_threshold(ctx_model, ctx_provider)

                sys_est = 160 + estimate_tokens(result.get("title", "")) + estimate_tokens(result.get("goal", "")) + estimate_tokens(result.get("acceptance", ""))
                mem_est = 0
                try:
                    from checkpoints import read_project_memory
                    mem_info = read_project_memory(self, result.get("workspace_dir"))
                    mem_est = int(mem_info.get("tokens") or 0)
                except Exception:
                    mem_est = 0
                ext_est = 0
                try:
                    from extensions import get_injected_context_tokens
                    ext_est = int(get_injected_context_tokens(self, workspace_dir=result.get("workspace_dir")) or 0)
                except Exception:
                    ext_est = 0
                tools_est = (260 if result.get("workspace_dir") else 0) + (240 if result.get("mode") == "collaboration" else 60) + mem_est + ext_est

                summary_until = int(result.get("summary_until_msg_id") or 0)
                summary_txt = str(result.get("context_summary") or "")
                summary_est = estimate_tokens(summary_txt) if summary_txt else 0
                compacted_count = sum(1 for r in msg_rows if r["sender_type"] != "system" and int(r["id"]) <= summary_until)
                active_msg_rows = [r for r in msg_rows if r["sender_type"] != "system" and int(r["id"]) > summary_until]
                msgs_est = summary_est + sum(estimate_tokens(r["content"]) + 8 for r in active_msg_rows)
                est_total = sys_est + tools_est + msgs_est

                # 上下文窗口占用估算：
                # 1) 协作模式每阶段均为独立新上下文（ephemeral），不沿用上一阶段多轮工具循环的累计计费 input_tokens
                # 2) 直连模式下，CLI/Agent 单次 attempt 内若有多次内部工具调用，usage.input_tokens 是多步累计计费值而非单次窗口大小，
                #    因此仅在非累计、且发生在最近一次压缩之后时做有界系统开销校正，避免把几十万累计计费 Token 误算为“系统提示词”
                last_compact_at = ""
                for r in reversed(msg_rows):
                    if r["message_type"] == "compaction":
                        last_compact_at = str(r["created_at"] or "")
                        break
                has_fresh_compaction = bool(last_compact_at and (not latest_input_at or last_compact_at >= latest_input_at))

                if result.get("mode") == "direct" and latest_input > 0 and not has_fresh_compaction:
                    raw_used = latest_input + latest_output
                    # 超过本地估算 16k 且超过 2 倍的通常是单次 Agent 内多轮工具调用的累计计费，不覆盖窗口占用
                    likely_cumulative_tool_loop = raw_used > max(est_total * 2.2, est_total + 16_000) and latest_input_cached > est_total
                    if not likely_cumulative_tool_loop and raw_used > est_total:
                        overhead = min(raw_used - est_total, 14_000)
                        sys_est += overhead
                        used_tokens = est_total + overhead
                    else:
                        used_tokens = est_total
                else:
                    used_tokens = est_total

                ctx_pct = round(min(100.0, (used_tokens / limit_tokens) * 100.0), 1) if limit_tokens > 0 else 0.0

                result["stats"] = {
                    "turns": user_turns,
                    "steps": success_steps,
                    "total_attempts": total_steps,
                    "model_duration_ms": model_duration_ms,
                    "decode_duration_ms": tot_decode_ms,
                    "tool_duration_ms": tot_tool_ms,
                    "avg_ttft_ms": avg_ttft_ms,
                    "avg_step_ms": avg_step_ms,
                    "tps": tps,
                    "e2e_tps": e2e_tps,
                    "tokens": {
                        "total": tot_tokens,
                        "input": tot_input,
                        "uncached_input": tot_uncached,
                        "cached": tot_cached,
                        "output": tot_output,
                        "reasoning": tot_reasoning,
                        "cache_hit_pct": cache_hit_pct,
                        "latest_cache_hit_pct": latest_cache_hit_pct,
                    },
                    "context": {
                        "used": used_tokens,
                        "limit": limit_tokens,
                        "trigger_tokens": trigger_tokens,
                        "percent": ctx_pct,
                        "system": sys_est,
                        "tools": tools_est,
                        "memory": mem_est,
                        "messages": msgs_est,
                        "compacted_count": compacted_count,
                        "active_messages": len(active_msg_rows),
                        "model": ctx_model or "auto",
                    },
                }
            return result

    def list_runs(self, include_archived=False):
        with self.lock:
            if include_archived:
                rows = self.conn.execute(
                    "SELECT * FROM runs ORDER BY COALESCE(pinned, 0) DESC, updated_at DESC, id DESC"
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM runs WHERE COALESCE(archived, 0)=0 "
                    "ORDER BY COALESCE(pinned, 0) DESC, updated_at DESC, id DESC"
                ).fetchall()
            return [self._run_dict(r) for r in rows]

    def search_all(self, query, limit=20):
        q = str(query or "").strip()
        if not q:
            return {"runs": [], "messages": []}
        like = f"%{q}%"
        q_low = q.lower()

        def make_snippet(text):
            s = " ".join(str(text or "").split())
            idx = s.lower().find(q_low)
            if idx == -1:
                return s[:120]
            start = max(0, idx - 32)
            end = min(len(s), idx + len(q) + 64)
            prefix = "…" if start > 0 else ""
            suffix = "…" if end < len(s) else ""
            return f"{prefix}{s[start:end]}{suffix}"

        with self.lock:
            run_rows = self.conn.execute(
                "SELECT id, title, goal, mode, status, updated_at, archived FROM runs "
                "WHERE title LIKE ? OR goal LIKE ? ORDER BY updated_at DESC, id DESC LIMIT ?",
                (like, like, int(limit)),
            ).fetchall()
            runs_out = [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "mode": r["mode"],
                    "status": r["status"],
                    "updated_at": r["updated_at"],
                    "archived": bool(r["archived"]),
                    "snippet": make_snippet(r["goal"] or r["title"]),
                }
                for r in run_rows
            ]

            msg_rows = self.conn.execute(
                "SELECT m.id, m.run_id, m.sender_type, m.sender_name, m.content, m.created_at, r.title AS run_title "
                "FROM messages m JOIN runs r ON r.id = m.run_id "
                "WHERE m.sender_type != 'system' AND m.content LIKE ? "
                "ORDER BY m.id DESC LIMIT ?",
                (like, int(limit)),
            ).fetchall()
            msgs_out = [
                {
                    "message_id": m["id"],
                    "run_id": m["run_id"],
                    "run_title": m["run_title"],
                    "sender_type": m["sender_type"],
                    "sender_name": m["sender_name"],
                    "created_at": m["created_at"],
                    "snippet": make_snippet(m["content"]),
                }
                for m in msg_rows
            ]
            return {"runs": runs_out, "messages": msgs_out}

    def delete_run(self, run_id):
        with self.lock:
            cur = self.conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
            self.conn.commit()
            return cur.rowcount > 0

    def update_run(self, run_id, **changes):
        allowed = {
            "phase",
            "status",
            "current_attempt",
            "last_error",
            "pending_question",
            "resume_phase",
            "title",
            "goal",
            "workspace_dir",
            "project_id",
            "archived",
            "pinned",
            "unread",
            "section",
            "total_tokens",
            "round_started_attempt",
            "context_summary",
            "summary_until_msg_id",
            "worktree_json",
        }
        touch_updated = changes.pop("_touch_updated", True)
        changes = {k: v for k, v in changes.items() if k in allowed}
        if not changes:
            return self.get_run(run_id)
        for flag in ("archived", "pinned", "unread"):
            if flag in changes:
                changes[flag] = 1 if changes[flag] else 0
        if "section" in changes:
            changes["section"] = str(changes["section"] or "").strip()[:40]
        if "title" in changes:
            changes["title"] = str(changes["title"] or "").strip()[:120] or "未命名会话"
        if "project_id" in changes:
            raw_pid = changes["project_id"]
            changes["project_id"] = int(raw_pid) if raw_pid is not None and str(raw_pid).strip() != "" else None
        if touch_updated:
            changes["updated_at"] = now_iso()
        assignments = ", ".join(f"{k}=?" for k in changes)
        with self.lock:
            self.conn.execute(f"UPDATE runs SET {assignments} WHERE id=?", (*changes.values(), run_id))
            self.conn.commit()
        return self.get_run(run_id)

    def branch_run(self, run_id, branch_mode="full", title=None):
        """Clone an existing conversation into an independent branch."""
        src = self.get_run(run_id)
        if not src:
            return None
        stamp = now_iso()
        base_title = str(title or "").strip() or f"{src['title']} (分支)"
        base_title = base_title[:120]
        src_msgs = (self.get_messages(run_id, after=0) or {}).get("messages") or []
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO runs(title, goal, acceptance, mode, members_json, phase, status, workspace_dir, project_id, section, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    base_title,
                    src["goal"],
                    src.get("acceptance", ""),
                    src["mode"],
                    json.dumps(src["members"], ensure_ascii=False),
                    "direct" if src["mode"] == "direct" else "coordinator",
                    "completed",
                    src.get("workspace_dir", ""),
                    src.get("project_id"),
                    src.get("section", ""),
                    stamp,
                    stamp,
                ),
            )
            new_id = cur.lastrowid
            if branch_mode == "summary":
                non_sys = [m for m in src_msgs if m.get("sender_type") != "system"]
                tail = non_sys[-4:] if non_sys else []
                parts = [f"从会话「{src['title']}」创建的精简上下文分支。"]
                for m in tail:
                    who = "用户" if m.get("sender_type") == "user" else (m.get("sender_name") or "AI")
                    snippet = str(m.get("content") or "").strip()[:600]
                    if snippet:
                        parts.append(f"**{who}**：{snippet}")
                self.conn.execute(
                    "INSERT INTO messages(run_id, sender_type, sender_name, content, message_type, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (new_id, "system", "系统", "\n\n".join(parts), "branch_summary", "{}", stamp),
                )
            else:
                for m in src_msgs:
                    if m.get("sender_type") == "system":
                        continue
                    self.conn.execute(
                        "INSERT INTO messages(run_id, sender_type, sender_name, content, message_type, meta_json, created_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (
                            new_id,
                            m["sender_type"],
                            m["sender_name"],
                            m["content"],
                            m.get("message_type", "message"),
                            json.dumps(m.get("meta") or {}, ensure_ascii=False),
                            m.get("created_at") or stamp,
                        ),
                    )
                self.conn.execute(
                    "INSERT INTO messages(run_id, sender_type, sender_name, content, message_type, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (new_id, "system", "系统", f"已从「{src['title']}」创建聊天分支，可在此独立继续对话。", "branch_notice", "{}", stamp),
                )
            self.conn.commit()
            return new_id

    # ---- Projects ----

    def list_projects(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM projects ORDER BY pinned DESC, updated_at DESC, id DESC"
            ).fetchall()
            return [self._project_dict(r) for r in rows]

    def get_project(self, project_id):
        with self.lock:
            row = self.conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            return self._project_dict(row)

    def create_project(self, name, path, section="默认", pinned=False):
        name = str(name or "").strip()
        path = str(path or "").strip()
        section = str(section or "默认").strip() or "默认"
        if not name:
            raise ValueError("请填写项目名称")
        if not path:
            raise ValueError("请选择或填写工作区路径")
        stamp = now_iso()
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO projects(name, path, section, pinned, collapsed, created_at, updated_at) VALUES(?,?,?,?,0,?,?)",
                (name, path, section, 1 if pinned else 0, stamp, stamp),
            )
            self.conn.commit()
            return self.get_project(cur.lastrowid)

    def update_project(self, project_id, **changes):
        allowed = {"name", "path", "section", "pinned", "collapsed"}
        clean = {}
        for k, v in changes.items():
            if k not in allowed:
                continue
            if k in ("pinned", "collapsed"):
                clean[k] = 1 if v else 0
            else:
                val = str(v or "").strip()
                if k in ("name", "path") and not val:
                    raise ValueError("项目名称和路径不能为空")
                clean[k] = val or ("默认" if k == "section" else val)
        if not clean:
            return self.get_project(project_id)
        clean["updated_at"] = now_iso()
        assignments = ", ".join(f"{k}=?" for k in clean)
        with self.lock:
            cur = self.conn.execute(f"UPDATE projects SET {assignments} WHERE id=?", (*clean.values(), project_id))
            if cur.rowcount == 0:
                raise KeyError(project_id)
            if "path" in clean:
                self.conn.execute("UPDATE runs SET workspace_dir=? WHERE project_id=?", (clean["path"], project_id))
            self.conn.commit()
        return self.get_project(project_id)

    def delete_project(self, project_id):
        with self.lock:
            self.conn.execute("UPDATE runs SET project_id=NULL WHERE project_id=?", (project_id,))
            cur = self.conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
            self.conn.commit()
            return cur.rowcount > 0

    def archive_project_runs(self, project_id):
        stamp = now_iso()
        with self.lock:
            cur = self.conn.execute(
                "UPDATE runs SET archived=1, updated_at=? WHERE project_id=? AND COALESCE(archived, 0)=0",
                (stamp, project_id),
            )
            self.conn.commit()
            return cur.rowcount

    def update_run_members(self, run_id, members, workspace_dir=None):
        stamp = now_iso()
        with self.lock:
            if workspace_dir is not None:
                self.conn.execute(
                    "UPDATE runs SET members_json=?, workspace_dir=?, updated_at=? WHERE id=?",
                    (json.dumps(members, ensure_ascii=False), str(workspace_dir).strip(), stamp, run_id),
                )
            else:
                self.conn.execute(
                    "UPDATE runs SET members_json=?, updated_at=? WHERE id=?",
                    (json.dumps(members, ensure_ascii=False), stamp, run_id),
                )
            self.conn.commit()
        return self.get_run(run_id)

    def add_message(self, run_id, sender_type, sender_name, content, message_type="message", meta=None):
        if not content:
            raise ValueError("message content is required")
        stamp = now_iso()
        meta_json = json.dumps(meta or {}, ensure_ascii=False)
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO messages(run_id,sender_type,sender_name,content,message_type,meta_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (run_id, sender_type, sender_name, content, message_type, meta_json, stamp),
            )
            self.conn.execute("UPDATE runs SET updated_at=? WHERE id=?", (stamp, run_id))
            self.conn.commit()
            return cur.lastrowid

    def get_messages(self, run_id, after=0):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM messages WHERE run_id=? AND id>? ORDER BY id", (run_id, after)
            ).fetchall()
            return {
                "messages": [self._msg_dict(r) for r in rows],
                "next_after": rows[-1]["id"] if rows else after,
            }

    def next_attempt_no(self, run_id, phase):
        """Next attempt number for a phase, counted only within the current round (since the last restart)."""
        with self.lock:
            row = self.conn.execute(
                "SELECT COALESCE(MAX(attempt_no),0)+1 FROM attempts WHERE run_id=? AND phase=? "
                "AND id > COALESCE((SELECT round_started_attempt FROM runs WHERE id=?), 0)",
                (run_id, phase, run_id),
            ).fetchone()
            return int(row[0])

    def latest_attempt_id(self, run_id):
        with self.lock:
            row = self.conn.execute("SELECT COALESCE(MAX(id),0) FROM attempts WHERE run_id=?", (run_id,)).fetchone()
            return int(row[0])

    def create_attempt(self, run_id, phase, owner_id, attempt_no, input_ref="", provider_name="", model_name=""):
        stamp = now_iso()
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO attempts(run_id,phase,owner_id,attempt_no,status,input_ref,provider_name,model_name,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (run_id, phase, owner_id, attempt_no, "running", input_ref, provider_name, model_name, stamp),
            )
            attempt_id = cur.lastrowid
            self.conn.execute(
                "UPDATE runs SET current_attempt=?, updated_at=? WHERE id=?",
                (attempt_id, stamp, run_id),
            )
            self.conn.commit()
            return attempt_id

    def finish_attempt(self, attempt_id, status, error_type=None, result_ref="", tokens=0, duration_ms=0, usage=None):
        usage_json = json.dumps(usage or {}, ensure_ascii=False)
        with self.lock:
            self.conn.execute(
                "UPDATE attempts SET status=?,error_type=?,result_ref=?,tokens=?,duration_ms=?,usage_json=?,finished_at=? WHERE id=?",
                (status, error_type, result_ref, int(tokens or 0), int(duration_ms or 0), usage_json, now_iso(), attempt_id),
            )
            self.conn.commit()

    def commit_stage_result(
        self,
        run_id,
        attempt_id,
        sender_name,
        content,
        message_type="stage_result",
        run_updates=None,
        meta=None,
        tokens=0,
        duration_ms=0,
        usage=None,
    ):
        """Atomically record attempt completion, output message, token stats, and next run state."""
        stamp = now_iso()
        allowed = {"phase", "status", "current_attempt", "last_error", "pending_question", "resume_phase"}
        updates = {k: v for k, v in (run_updates or {}).items() if k in allowed}
        updates["updated_at"] = stamp
        tok = int(tokens or 0)
        dur = int(duration_ms or 0)
        meta_json = json.dumps(meta or {}, ensure_ascii=False)
        usage_json = json.dumps(usage or {}, ensure_ascii=False)
        with self.lock:
            row = self.conn.execute(
                "SELECT status, current_attempt, total_tokens FROM runs WHERE id=?", (run_id,)
            ).fetchone()
            if not row or row["status"] == "stopped" or (row["current_attempt"] and row["current_attempt"] != attempt_id):
                self.conn.execute(
                    "UPDATE attempts SET status='stopped', error_type='stopped', duration_ms=?, finished_at=? WHERE id=?",
                    (dur, stamp, attempt_id),
                )
                self.conn.commit()
                return False
            self.conn.execute(
                "UPDATE attempts SET status='success', result_ref=?, tokens=?, duration_ms=?, usage_json=?, finished_at=? WHERE id=?",
                (content, tok, dur, usage_json, stamp, attempt_id),
            )
            self.conn.execute(
                "INSERT INTO messages(run_id,sender_type,sender_name,content,message_type,meta_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (run_id, "model", sender_name, content, message_type, meta_json, stamp),
            )
            updates["total_tokens"] = int(row["total_tokens"] or 0) + tok
            assignments = ", ".join(f"{k}=?" for k in updates)
            self.conn.execute(f"UPDATE runs SET {assignments} WHERE id=?", (*updates.values(), run_id))
            self.conn.commit()
            return True

    def usage_summary(self):
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT
                  COALESCE(NULLIF(provider_name, ''), '模拟模型') AS provider_name,
                  COALESCE(NULLIF(model_name, ''), 'simulated') AS model_name,
                  COUNT(*) AS calls,
                  SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS ok_calls,
                  COALESCE(SUM(tokens), 0) AS total_tokens,
                  MAX(finished_at) AS last_used
                FROM attempts
                GROUP BY provider_name, model_name
                ORDER BY total_tokens DESC, calls DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    # ---- Provider profiles ----

    def list_providers(self, include_secrets=False):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM providers ORDER BY is_default DESC, updated_at DESC, id DESC"
            ).fetchall()
            return [self._provider_dict(r, include_secrets=include_secrets) for r in rows]

    def get_provider(self, provider_id, include_secrets=False):
        with self.lock:
            row = self.conn.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
            return self._provider_dict(row, include_secrets=include_secrets)

    def get_default_provider(self, include_secrets=False):
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM providers ORDER BY is_default DESC, updated_at DESC, id DESC LIMIT 1"
            ).fetchone()
            return self._provider_dict(row, include_secrets=include_secrets)

    def save_provider(self, data):
        name = str(data.get("name", "")).strip()
        preset = str(data.get("preset", "custom")).strip() or "custom"
        kind = str(data.get("kind") or "").strip()
        if not kind:
            kind = preset if preset in ("codex_cli", "gemini_cli", "dsh_cli", "acp_cli") else "http"
        base_url = str(data.get("base_url", "")).strip()
        default_model = str(data.get("default_model", "")).strip()
        if kind in ("codex_cli", "gemini_cli", "dsh_cli"):
            base_url = base_url or f"cli://{kind}"
            default_model = default_model or ("deepseek-flash" if kind == "dsh_cli" else "auto")
        elif kind == "acp_cli":
            default_model = default_model or "auto"
            if not base_url:
                raise ValueError("请填写 ACP Agent 启动命令（例如 opencode acp）")
        raw_models = data.get("models")
        if isinstance(raw_models, list):
            models = [str(m).strip() for m in raw_models if str(m).strip()]
        else:
            models = []
        if default_model and default_model not in models:
            models.insert(0, default_model)
        if not name:
            raise ValueError("请填写配置名称")
        if kind == "http" and not base_url:
            raise ValueError("请填写接口地址（Base URL）")
        if kind == "http" and not default_model:
            raise ValueError("请填写默认模型名称")

        provider_id = data.get("id")
        api_key = "" if kind in ("codex_cli", "gemini_cli") else data.get("api_key")
        is_default = bool(data.get("is_default", False))
        stamp = now_iso()

        with self.lock:
            existing_count = self.conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
            if existing_count == 0:
                is_default = True

            if provider_id:
                existing = self.conn.execute("SELECT * FROM providers WHERE id=?", (provider_id,)).fetchone()
                if not existing:
                    raise KeyError(provider_id)
                if kind in ("codex_cli", "gemini_cli"):
                    final_key = ""
                else:
                    final_key = (
                        existing["api_key"]
                        if (api_key is None or str(api_key).strip() == "")
                        else protect_secret(str(api_key).strip())
                    )
                    if data.get("clear_api_key"):
                        final_key = ""
                if is_default:
                    self.conn.execute("UPDATE providers SET is_default=0")
                self.conn.execute(
                    "UPDATE providers SET name=?, kind=?, preset=?, base_url=?, api_key=?, default_model=?, models_json=?, is_default=?, updated_at=? WHERE id=?",
                    (
                        name,
                        kind,
                        preset,
                        base_url,
                        final_key,
                        default_model,
                        json.dumps(models, ensure_ascii=False),
                        1 if is_default else int(existing["is_default"]),
                        stamp,
                        provider_id,
                    ),
                )
                saved_id = int(provider_id)
            else:
                if is_default:
                    self.conn.execute("UPDATE providers SET is_default=0")
                cur = self.conn.execute(
                    "INSERT INTO providers(name, kind, preset, base_url, api_key, default_model, models_json, is_default, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        name,
                        kind,
                        preset,
                        base_url,
                        protect_secret(str(api_key or "").strip()),
                        default_model,
                        json.dumps(models, ensure_ascii=False),
                        1 if is_default else 0,
                        stamp,
                        stamp,
                    ),
                )
                saved_id = cur.lastrowid

            has_default = self.conn.execute("SELECT COUNT(*) FROM providers WHERE is_default=1").fetchone()[0]
            if not has_default:
                self.conn.execute("UPDATE providers SET is_default=1 WHERE id=?", (saved_id,))
            self.conn.commit()
            return self.get_provider(saved_id, include_secrets=False)

    def delete_provider(self, provider_id):
        with self.lock:
            cur = self.conn.execute("DELETE FROM providers WHERE id=?", (provider_id,))
            if cur.rowcount > 0:
                has_default = self.conn.execute("SELECT COUNT(*) FROM providers WHERE is_default=1").fetchone()[0]
                if not has_default:
                    row = self.conn.execute("SELECT id FROM providers ORDER BY updated_at DESC LIMIT 1").fetchone()
                    if row:
                        self.conn.execute("UPDATE providers SET is_default=1 WHERE id=?", (row["id"],))
            self.conn.commit()
            return cur.rowcount > 0

    # ---- App config ----

    def get_config(self, key, default=None):
        with self.lock:
            row = self.conn.execute("SELECT value_json FROM app_config WHERE key=?", (key,)).fetchone()
            if not row:
                return default
            return json.loads(row["value_json"])

    def set_config(self, key, value):
        stamp = now_iso()
        with self.lock:
            self.conn.execute(
                "INSERT INTO app_config(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), stamp),
            )
            self.conn.commit()
            return value

    def close(self):
        with self.lock:
            self.conn.close()

    def get_db_stats(self):
        """Return SQLite database size, WAL size, table counts, freelist, and maintenance metadata."""
        from pathlib import Path

        with self.lock:
            db_file = Path(self.path)
            wal_file = Path(self.path + "-wal")
            shm_file = Path(self.path + "-shm")
            db_bytes = db_file.stat().st_size if db_file.is_file() else 0
            wal_bytes = wal_file.stat().st_size if wal_file.is_file() else 0
            shm_bytes = shm_file.stat().st_size if shm_file.is_file() else 0
            journal_mode = str(self.conn.execute("PRAGMA journal_mode").fetchone()[0] or "")
            page_size = int(self.conn.execute("PRAGMA page_size").fetchone()[0] or 0)
            page_count = int(self.conn.execute("PRAGMA page_count").fetchone()[0] or 0)
            freelist_count = int(self.conn.execute("PRAGMA freelist_count").fetchone()[0] or 0)
            tables = {}
            for tbl in ("projects", "runs", "messages", "attempts", "providers"):
                tables[tbl] = int(self.conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0] or 0)
            return {
                "path": str(db_file.resolve()) if self.path != ":memory:" else ":memory:",
                "size_bytes": db_bytes,
                "wal_bytes": wal_bytes,
                "total_bytes": db_bytes + wal_bytes + shm_bytes,
                "journal_mode": journal_mode,
                "page_size": page_size,
                "page_count": page_count,
                "freelist_count": freelist_count,
                "reclaimable_bytes": page_size * freelist_count,
                "tables": tables,
                "last_maintenance": self.get_config("last_db_maintenance", ""),
                "last_backup": self.get_config("last_db_backup", ""),
            }

    def maintain_db(self, vacuum=True):
        """Run safe WAL checkpoint, PRAGMA optimize, optional VACUUM, and quick integrity check."""
        from pathlib import Path

        with self.lock:
            db_file = Path(self.path)
            wal_file = Path(self.path + "-wal")
            before_bytes = (db_file.stat().st_size if db_file.is_file() else 0) + (
                wal_file.stat().st_size if wal_file.is_file() else 0
            )
            self.conn.commit()
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.conn.execute("PRAGMA optimize")
            if vacuum and self.path != ":memory:":
                self.conn.execute("VACUUM")
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            check_row = self.conn.execute("PRAGMA quick_check(1)").fetchone()
            integrity = str(check_row[0] if check_row else "unknown")
            stamp = now_iso()
            self.set_config("last_db_maintenance", stamp)
            self.set_config("last_db_maintenance_ts", int(datetime.now(timezone.utc).timestamp()))
            after_bytes = (db_file.stat().st_size if db_file.is_file() else 0) + (
                wal_file.stat().st_size if wal_file.is_file() else 0
            )
            return {
                "ok": integrity.lower() == "ok",
                "integrity": integrity,
                "vacuumed": bool(vacuum and self.path != ":memory:"),
                "before_bytes": before_bytes,
                "after_bytes": after_bytes,
                "reclaimed_bytes": max(0, before_bytes - after_bytes),
                "maintained_at": stamp,
            }

    def backup_db(self, dest_path=None, redact_secrets=False):
        """Create a consistent online SQLite hot backup via sqlite3 backup API."""
        from pathlib import Path

        with self.lock:
            if not dest_path:
                base_dir = Path(self.path).resolve().parent if self.path != ":memory:" else Path.cwd()
                backup_dir = base_dir / "backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
                suffix = "-clean.db" if redact_secrets else ".db"
                dest = backup_dir / f"workbench-backup-{ts_tag}{suffix}"
            else:
                dest = Path(os.path.normpath(str(dest_path).strip()))
                dest.parent.mkdir(parents=True, exist_ok=True)
            if self.path != ":memory:" and dest.resolve() == Path(self.path).resolve():
                raise ValueError("备份目标路径不能与当前正在使用的数据库文件相同")

            self.conn.commit()
            dst_conn = sqlite3.connect(str(dest))
            try:
                self.conn.backup(dst_conn)
                if redact_secrets:
                    dst_conn.execute("UPDATE providers SET api_key=''")
                    dst_conn.commit()
                dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                dst_conn.commit()
            finally:
                dst_conn.close()

            stamp = now_iso()
            self.set_config("last_db_backup", {"path": str(dest), "at": stamp, "redacted": bool(redact_secrets)})
            return {
                "ok": True,
                "path": str(dest),
                "size_bytes": dest.stat().st_size if dest.is_file() else 0,
                "redacted": bool(redact_secrets),
                "backed_up_at": stamp,
            }

    def recover_interrupted(self):
        """Settle any runs/attempts left running or queued when the previous process exited."""
        with self.lock:
            stamp = now_iso()
            cur_att = self.conn.execute(
                "UPDATE attempts SET status='failed', error_type='interrupted', finished_at=? WHERE status='running'",
                (stamp,),
            )
            stale_runs = self.conn.execute(
                "SELECT id, status FROM runs WHERE status IN ('running', 'queued')"
            ).fetchall()
            for r in stale_runs:
                rid = r["id"]
                self.conn.execute(
                    "UPDATE runs SET status='stopped', last_error='程序曾关闭或重启，已自动中止未完成任务，可点击“继续”恢复', updated_at=? WHERE id=?",
                    (stamp, rid),
                )
                self.conn.execute(
                    "INSERT INTO messages(run_id, sender_type, sender_name, content, message_type, meta_json, created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        rid,
                        "system",
                        "系统提示",
                        "上次应用关闭或重启时该任务尚未结束，已自动收口为「已停止」；点击右上角「继续」可从中断阶段恢复。",
                        "notice",
                        json.dumps({"recovered": True, "prev_status": r["status"]}, ensure_ascii=False),
                        stamp,
                    ),
                )
            self.conn.commit()
            return {"settled_runs": len(stale_runs), "settled_attempts": int(cur_att.rowcount or 0)}
