import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from catalog import (
    CODEX_EFFORT_LABELS,
    EFFORT_LABELS,
    EFFORT_ORDER,
    PROVIDER_CAPABILITIES,
    PROVIDER_PRESETS,
    ProviderError,
    _fetch_agy_models,
    _group_agy_models,
    _is_local_url,
    _no_window_flags,
    _read_codex_models,
    _sanitize_error_text,
    find_cli_binary,
    get_cli_status,
    get_model_catalog,
    get_provider_capabilities,
    launch_cli_login,
)
from cli_sessions import AGY_POOL, CODEX_POOL, DSH_POOL, GENERIC_ACP_POOL, JsonRpcError
from observability import get_logger
from quota import (
    _format_codex_quota_bars,
    _read_antigravity_quota,
    _read_codex_quota,
    _read_codex_quota_live,
    _read_deepseek_balances,
    _ts_to_iso,
    get_quota_summary,
)
from workspace_tools import (
    execute_workspace_tool,
    format_tool_label,
    get_workspace_tool_schemas,
    normalize_permission_mode,
)

_LOG = get_logger("providers")

_COMPACTION_TAIL_INSTRUCTION = (
    "请现在作为对话上下文压缩引擎，仅基于上方已有对话内容输出一份精炼、准确、无遗漏的结构化交接摘要。\n"
    "严格要求：\n"
    "1. 绝对不要调用任何工具，也不要在输出中提及本次压缩指令本身；\n"
    "2. 必须完整保留：用户核心目标与约束、已确认的技术方案与结论、涉及的文件路径与关键标识符、未解决的问题或待办；\n"
    "3. 去除冗长探索过程与重复试错，用清晰中文要点输出，控制在 1200 字以内。"
)


def _estimate_messages_tokens(messages):
    total = 0
    for m in messages or []:
        c = m.get("content")
        if isinstance(c, str):
            text = c
        elif isinstance(c, list):
            text = " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
        else:
            text = str(c or "")
        cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        other = len(text) - cjk
        total += int(cjk / 1.45 + other / 3.8) + 8
    return total


def prune_large_tool_results(messages, *, keep_recent=4, min_chars=2400):
    """Prune oversized early tool outputs before invoking an LLM summarizer.

    Returns ``(new_messages, pruned_count, saved_chars)`` without mutating ``messages``.
    """
    if not messages:
        return [], 0, 0
    out = [dict(m) for m in messages]
    cutoff = max(0, len(out) - max(0, int(keep_recent)))
    pruned = 0
    saved = 0
    for idx in range(cutoff):
        m = out[idx]
        if m.get("role") != "tool":
            continue
        content = m.get("content")
        if not isinstance(content, str) or len(content) <= int(min_chars):
            continue
        if "早期工具输出已自动剪枝" in content:
            continue
        orig_len = len(content)
        head = content[:320].rstrip()
        tail = content[-220:].lstrip()
        compact = (
            f"{head}\n\n"
            f"...[早期工具输出已自动剪枝，原长 {orig_len} 字符；如需完整内容可按需重新读取]...\n\n"
            f"{tail}"
        )
        if len(compact) < orig_len:
            m["content"] = compact
            pruned += 1
            saved += orig_len - len(compact)
    return out, pruned, saved


def _format_messages_for_cli(messages):
    role_map = {"system": "系统指令", "user": "用户", "assistant": "助手"}
    blocks = []
    for m in messages or []:
        role = role_map.get(m.get("role", "user"), m.get("role", "用户"))
        content = str(m.get("content", "")).strip()
        if content:
            blocks.append(f"【{role}】\n{content}")
    return "\n\n".join(blocks)


def normalize_usage(raw):
    """Normalize token usage dicts from OpenAI/DeepSeek HTTP, Codex CLI, and Antigravity CLI."""
    if not isinstance(raw, dict) or not raw:
        return {}

    def _int(v):
        try:
            return max(0, int(v))
        except (TypeError, ValueError):
            return 0

    prompt_details = raw.get("prompt_tokens_details") if isinstance(raw.get("prompt_tokens_details"), dict) else {}
    input_details = raw.get("input_tokens_details") if isinstance(raw.get("input_tokens_details"), dict) else {}
    comp_details = raw.get("completion_tokens_details") if isinstance(raw.get("completion_tokens_details"), dict) else {}
    out_details = raw.get("output_tokens_details") if isinstance(raw.get("output_tokens_details"), dict) else {}

    cached = (
        _int(raw.get("cached_tokens"))
        or _int(raw.get("cached_input_tokens"))
        or _int(raw.get("prompt_cache_hit_tokens"))
        or _int(raw.get("cache_read_input_tokens"))
        or _int(raw.get("cached"))
        or _int(prompt_details.get("cached_tokens"))
        or _int(input_details.get("cached_tokens"))
    )

    input_tok = (
        _int(raw.get("input_tokens"))
        or _int(raw.get("prompt_tokens"))
        or _int(raw.get("input"))
        or _int(raw.get("prompt"))
    )

    uncached_explicit = _int(raw.get("uncached_input_tokens")) or _int(raw.get("prompt_cache_miss_tokens"))
    if uncached_explicit > 0:
        uncached = uncached_explicit
        if input_tok < uncached + cached:
            input_tok = uncached + cached
    else:
        if cached > input_tok:
            input_tok = cached
        uncached = max(0, input_tok - cached)

    reasoning = (
        _int(raw.get("reasoning_tokens"))
        or _int(raw.get("thoughts"))
        or _int(raw.get("thought_tokens"))
        or _int(comp_details.get("reasoning_tokens"))
        or _int(out_details.get("reasoning_tokens"))
    )

    output_tok = (
        _int(raw.get("output_tokens"))
        or _int(raw.get("completion_tokens"))
        or _int(raw.get("candidates"))
        or _int(raw.get("output"))
    )

    total = _int(raw.get("total_tokens")) or _int(raw.get("total"))
    if total <= 0:
        total = input_tok + output_tok
    elif input_tok == 0 and output_tok == 0:
        # 仅返回总数的旧格式或极简响应
        pass

    if total <= 0 and input_tok <= 0 and output_tok <= 0:
        return {}

    return {
        "input_tokens": input_tok,
        "uncached_input_tokens": uncached,
        "cached_tokens": cached,
        "output_tokens": output_tok,
        "reasoning_tokens": reasoning,
        "total_tokens": total,
    }


class SimulatedProvider:
    kind = "mock"
    name = "模拟模型"

    @property
    def capabilities(self):
        return get_provider_capabilities(self.kind, model="simulated", provider_name=self.name)

    def complete(self, request, on_event=None):
        phase = request.get("phase", "direct")
        text = (request.get("goal", "") + " " + request.get("title", "")).lower()
        if "[fail]" in text:
            raise ProviderError("network", "模拟网络调用失败")
        if phase == "direct":
            reply = "模拟模型回复：已收到你的要求，并保留在当前任务历史中。（提示：点击左上角「设置」登录你的 ChatGPT / Gemini 订阅或填入 API Key，即可启用真实 AI。）"
            if on_event:
                on_event({"type": "phase", "phase": "深度思考"})
                on_event({"type": "thinking_delta", "delta": "正在整理你的问题并准备回复…"})
                on_event({"type": "phase", "phase": "生成回复"})
                on_event({"type": "text_delta", "delta": reply})
            return {
                "content": reply,
                "reasoning": "正在整理你的问题并准备回复…",
                "usage": normalize_usage({"input_tokens": 16, "output_tokens": 8, "total_tokens": 24}),
            }
        if "[confirm]" in text and phase == "coordinator" and request.get("user_reply_count", 0) == 0:
            return {
                "content": json.dumps(
                    {
                        "outcome": "needs_user",
                        "content": "资料已整理，等待确认后继续。",
                        "question": "是否按当前范围继续执行？",
                    },
                    ensure_ascii=False,
                )
            }
        if phase == "coordinator":
            return {
                "content": json.dumps(
                    {"outcome": "delivered", "content": "已拆解目标并形成执行清单。", "question": None},
                    ensure_ascii=False,
                )
            }
        if phase == "executor":
            return {
                "content": json.dumps(
                    {"outcome": "delivered", "content": "已完成执行并整理可核对的交付内容。", "question": None},
                    ensure_ascii=False,
                )
            }
        if phase == "reviewer":
            revise = ("[revise]" in text or "反馈" in text) and request.get("attempt_no", 1) == 1
            outcome = "revise" if revise else "pass"
            content = "请执行者合并重复反馈后重新提交。" if revise else "复核通过，可以汇报。"
            return {
                "content": json.dumps({"outcome": outcome, "content": content, "question": None}, ensure_ascii=False)
            }
        return {
            "content": json.dumps(
                {"outcome": "delivered", "content": "已汇总目标、交付物和复核结论。", "question": None},
                ensure_ascii=False,
            )
        }


class CodexCLIProvider:
    kind = "codex_cli"
    name = "ChatGPT 订阅 (Codex)"

    @property
    def capabilities(self):
        return get_provider_capabilities(self.kind, model=self.model, provider_name=self.name)

    def __init__(self, model="auto", timeout=180, binary=None, effort=None):
        self.model = str(model or "auto").strip()
        self.timeout = timeout
        self.binary = binary or find_cli_binary("codex")
        self.effort = str(effort or "").strip().lower()

    def _classify_cli_error(self, err_text, prefix="Codex CLI 调用失败"):
        err = _sanitize_error_text(err_text)
        low = err.lower()
        if any(k in low for k in ("login", "unauthorized", "401", "auth", "sign in", "not logged")):
            return ProviderError("auth", "ChatGPT 订阅尚未登录或登录已过期，请在「设置」点击「一键登录账号」")
        if any(k in low for k in ("rate limit", "quota", "429", "limit reached")):
            return ProviderError("quota", f"ChatGPT 订阅额度暂时受限：{err}")
        return ProviderError("network", f"{prefix}：{err}")

    def complete(self, request, on_event=None):
        if not self.binary:
            raise ProviderError("configuration", "未检测到 Codex CLI，请先安装 @openai/codex")

        use_app_server = (
            os.environ.get("AI_WORKBENCH_DISABLE_PERSISTENT_CLI") != "1"
            and Path(self.binary).is_file()
        )
        if use_app_server:
            try:
                eff = "low" if request.get("fast_test") else self.effort
                res = CODEX_POOL.complete_turn(
                    self.binary,
                    messages=request.get("messages") or [],
                    model=self.model,
                    effort=eff,
                    workspace_dir=request.get("workspace_dir") or "",
                    images=request.get("images") or [],
                    latest_images=request.get("latest_images"),
                    session_key=request.get("session_key"),
                    run_id=request.get("run_id"),
                    permission_mode=request.get("permission_mode", "read_only"),
                    ephemeral=bool(request.get("fast_test") or not request.get("session_key")),
                    persisted_session=request.get("persisted_session"),
                    on_session_update=request.get("on_session_update"),
                    timeout=self.timeout,
                    on_event=on_event,
                )
                content = str(res.get("content") or "").strip()
                if not content:
                    raise ProviderError("invalid_response", "Codex app-server 未返回正文内容")
                out = {
                    "content": content,
                    "usage": normalize_usage(res.get("usage") or {}),
                    "trace": res.get("trace") or [],
                }
                if res.get("reasoning"):
                    out["reasoning"] = str(res["reasoning"])
                return out
            except ProviderError:
                raise
            except TimeoutError as exc:
                raise ProviderError("network", str(exc)) from exc
            except (JsonRpcError, RuntimeError) as exc:
                low = str(exc).lower()
                if any(k in low for k in ("login", "unauthorized", "401", "auth", "rate limit", "quota", "429", "limit reached")):
                    raise self._classify_cli_error(exc) from exc
                # 非认证/额度异常时回退到 codex exec，确保高可用
            except OSError:
                pass

        return self._complete_via_exec(request, on_event=on_event)

    def _complete_via_exec(self, request, on_event=None):
        if on_event:
            on_event({"type": "phase", "phase": "连接模型"})
        prompt = _format_messages_for_cli(request.get("messages"))
        with tempfile.NamedTemporaryFile(prefix="codex_out_", suffix=".txt", delete=False) as tf:
            out_path = Path(tf.name)

        perm_mode = normalize_permission_mode(request.get("permission_mode", "read_only"))
        sandbox_arg = (
            "danger-full-access" if perm_mode == "full_access"
            else "workspace-write" if perm_mode == "workspace_write"
            else "read-only"
        )
        cmd = [
            self.binary,
            "exec",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            sandbox_arg,
            "--color",
            "never",
            "--json",
            "-o",
            str(out_path),
        ]
        if request.get("fast_test"):
            cmd.insert(3, "--ephemeral")
            cmd.extend(["-c", 'model_reasoning_effort="low"'])
        elif self.effort in ("low", "medium", "high", "xhigh"):
            cmd.extend(["-c", f'model_reasoning_effort="{self.effort}"'])
        if self.model and self.model.lower() not in ("auto", "default"):
            cmd.extend(["-m", self.model])
        ws = str(request.get("workspace_dir") or "").strip()
        run_cwd = None
        if ws and Path(ws).is_dir():
            cmd.extend(["-C", ws])
            run_cwd = ws
        for extra_dir in request.get("extra_dirs") or []:
            if extra_dir and Path(extra_dir).is_dir() and str(extra_dir) != ws:
                cmd.extend(["--add-dir", str(extra_dir)])
        for img_path in (request.get("images") or [])[:6]:
            if img_path and Path(img_path).is_file():
                cmd.extend(["-i", str(img_path)])
        cmd.append("-")

        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                cwd=run_cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                creationflags=_no_window_flags(),
            )
        except subprocess.TimeoutExpired as exc:
            out_path.unlink(missing_ok=True)
            raise ProviderError("network", f"Codex CLI 响应超时（超过 {self.timeout} 秒）") from exc
        except OSError as exc:
            out_path.unlink(missing_ok=True)
            raise ProviderError("configuration", f"无法启动 Codex CLI：{_sanitize_error_text(exc)}") from exc

        try:
            content = out_path.read_text(encoding="utf-8", errors="replace").strip() if out_path.is_file() else ""
        finally:
            out_path.unlink(missing_ok=True)

        usage = {}
        fallback_msg = ""
        trace = []
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if isinstance(ev, dict):
                if isinstance(ev.get("usage"), dict):
                    norm = normalize_usage(ev["usage"])
                    if norm:
                        usage = norm
                ev_type = str(ev.get("type") or "")
                item = ev.get("item")
                if isinstance(item, dict):
                    itype = str(item.get("type") or "")
                    if itype in ("agent_message", "message") and item.get("text"):
                        fallback_msg = str(item["text"]).strip()
                    elif ev_type in ("item.completed", "") and itype == "reasoning":
                        rtxt = str(item.get("text") or "").strip()
                        if not rtxt and isinstance(item.get("summary"), list):
                            rtxt = "\n".join(str(x) for x in item["summary"] if x).strip()
                        if rtxt:
                            trace.append({"type": "reasoning", "text": rtxt[:2000]})
                    elif ev_type in ("item.completed", "") and itype == "command_execution":
                        cmd_txt = str(item.get("command") or "").strip()
                        out_txt = str(item.get("aggregated_output") or "").strip()
                        if cmd_txt:
                            trace.append({
                                "type": "command",
                                "title": cmd_txt[:240],
                                "detail": out_txt[:400] if out_txt else "",
                            })
                    elif ev_type in ("item.completed", "") and itype in ("web_search", "mcp_tool_call", "file_change"):
                        title = str(item.get("query") or item.get("tool") or item.get("name") or itype).strip()
                        trace.append({"type": "tool", "title": title[:240], "detail": ""})

        if not content:
            content = fallback_msg

        if proc.returncode != 0 and not content:
            err = _sanitize_error_text(proc.stderr or proc.stdout)
            low = err.lower()
            if any(k in low for k in ("login", "unauthorized", "401", "auth", "sign in", "not logged")):
                raise ProviderError("auth", "ChatGPT 订阅尚未登录或登录已过期，请在「设置」点击「一键登录账号」")
            if any(k in low for k in ("rate limit", "quota", "429", "limit reached")):
                raise ProviderError("quota", f"ChatGPT 订阅额度暂时受限：{err}")
            raise ProviderError("network", f"Codex CLI 调用失败：{err or f'退出码 {proc.returncode}'}")

        if not content:
            raise ProviderError("invalid_response", "Codex CLI 未返回正文内容")

        return {"content": content, "usage": usage, "trace": trace}

    def test_connection(self):
        t0 = time.monotonic()
        res = self.complete({
            "messages": [{"role": "user", "content": "请只回复四个字：连接成功"}],
            "fast_test": True,
        })
        return {
            "ok": True,
            "model": self.model or "auto",
            "reply": res["content"].strip()[:120],
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }


class GeminiCLIProvider:
    kind = "gemini_cli"
    name = "Gemini 订阅 (Antigravity)"

    @property
    def capabilities(self):
        return get_provider_capabilities(self.kind, model=self.model, provider_name=self.name)

    def __init__(self, model="auto", timeout=180, binary=None):
        self.model = str(model or "auto").strip()
        self.timeout = timeout
        self.binary = binary or find_cli_binary("agy")

    def _classify_cli_error(self, err_text, prefix="Antigravity CLI 调用失败"):
        err = _sanitize_error_text(err_text)
        low = err.lower()
        if any(k in low for k in ("login", "oauth", "auth", "401", "403", "credential", "sign in")):
            return ProviderError("auth", "Antigravity 订阅尚未登录，请在「设置」点击「一键登录账号」")
        if any(k in low for k in ("quota", "429", "rate limit", "resource_exhausted", "credit")):
            return ProviderError("quota", f"Antigravity 订阅额度暂时受限：{err}")
        return ProviderError("network", f"{prefix}：{err}")

    def complete(self, request, on_event=None):
        if not self.binary:
            raise ProviderError("configuration", "未检测到 Antigravity CLI (agy)，请先安装官方 agy CLI")

        use_acp = (
            os.environ.get("AI_WORKBENCH_DISABLE_PERSISTENT_CLI") != "1"
            and Path(self.binary).is_file()
        )
        if use_acp:
            try:
                res = AGY_POOL.complete_turn(
                    self.binary,
                    messages=request.get("messages") or [],
                    model=self.model,
                    workspace_dir=request.get("workspace_dir") or "",
                    extra_dirs=request.get("extra_dirs") or [],
                    images=request.get("images") or [],
                    latest_images=request.get("latest_images"),
                    session_key=request.get("session_key"),
                    run_id=request.get("run_id"),
                    permission_mode=request.get("permission_mode", "read_only"),
                    max_tool_calls=request.get("max_tool_calls"),
                    ephemeral=bool(request.get("fast_test") or not request.get("session_key")),
                    persisted_session=request.get("persisted_session"),
                    on_session_update=request.get("on_session_update"),
                    timeout=self.timeout,
                    on_event=on_event,
                )
                content = str(res.get("content") or "").strip()
                if not content:
                    raise ProviderError("invalid_response", "Antigravity ACP 未返回正文内容")
                out = {
                    "content": content,
                    "usage": normalize_usage(res.get("usage") or {}),
                }
                if res.get("reasoning"):
                    out["reasoning"] = str(res["reasoning"])
                if res.get("trace"):
                    out["trace"] = res["trace"]
                return out
            except ProviderError:
                raise
            except TimeoutError as exc:
                raise ProviderError("network", str(exc)) from exc
            except (JsonRpcError, RuntimeError) as exc:
                low = str(exc).lower()
                if any(k in low for k in ("login", "oauth", "auth", "401", "403", "quota", "429", "rate limit", "resource_exhausted", "credit")):
                    raise self._classify_cli_error(exc) from exc
                # 非认证/额度异常时回退到 agy --print，确保高可用
            except OSError:
                pass

        return self._complete_via_print(request, on_event=on_event)

    def _complete_via_print(self, request, on_event=None):
        if on_event:
            on_event({"type": "phase", "phase": "连接模型"})
        prompt = _format_messages_for_cli(request.get("messages"))
        # Windows CreateProcessW 命令行有 32KB 上限，保护超长上下文不溢出
        if len(prompt) > 26000:
            prompt = prompt[:4000] + "\n\n...（中间历史已省略以适应命令行长度限制）...\n\n" + prompt[-21000:]

        cmd = [
            self.binary,
            "--output-format",
            "json",
            "--disable-slash-commands",
        ]
        if self.model and self.model.lower() not in ("auto", "default"):
            cmd.extend(["--model", self.model])
        ws = str(request.get("workspace_dir") or "").strip()
        run_cwd = None
        if ws and Path(ws).is_dir():
            cmd.extend(["--add-dir", ws])
            run_cwd = ws
        for extra_dir in request.get("extra_dirs") or []:
            if extra_dir and Path(extra_dir).is_dir() and str(extra_dir) != ws:
                cmd.extend(["--add-dir", str(extra_dir)])
        cmd.extend(["--print", prompt])

        try:
            proc = subprocess.run(
                cmd,
                cwd=run_cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                creationflags=_no_window_flags(),
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("network", f"Antigravity CLI 响应超时（超过 {self.timeout} 秒）") from exc
        except OSError as exc:
            raise ProviderError("configuration", f"无法启动 Antigravity CLI：{_sanitize_error_text(exc)}") from exc

        raw_out = (proc.stdout or "").strip()
        content = ""
        usage = {}
        err_from_json = ""

        if raw_out:
            parsed = None
            start = raw_out.find("{")
            end = raw_out.rfind("}")
            if start != -1 and end > start:
                try:
                    parsed = json.loads(raw_out[start : end + 1])
                except Exception:
                    parsed = None
            if isinstance(parsed, dict):
                if parsed.get("error"):
                    err_from_json = _sanitize_error_text(parsed["error"])
                if parsed.get("response") is not None:
                    content = str(parsed["response"]).strip()
                if isinstance(parsed.get("usage"), dict):
                    norm = normalize_usage(parsed["usage"])
                    if norm:
                        usage = norm
                elif isinstance(parsed.get("stats"), dict) and isinstance(parsed["stats"].get("models"), dict):
                    agg = {"input": 0, "cached": 0, "output": 0, "thoughts": 0, "total": 0}
                    for mstat in parsed["stats"]["models"].values():
                        if isinstance(mstat, dict) and isinstance(mstat.get("tokens"), dict):
                            tk = mstat["tokens"]
                            agg["input"] += int(tk.get("input") or tk.get("prompt") or 0)
                            agg["cached"] += int(tk.get("cached") or 0)
                            agg["output"] += int(tk.get("candidates") or tk.get("output") or 0)
                            agg["thoughts"] += int(tk.get("thoughts") or 0)
                            agg["total"] += int(tk.get("total") or 0)
                    norm = normalize_usage(agg)
                    if norm:
                        usage = norm
            if not content and not err_from_json and proc.returncode == 0:
                content = raw_out

        if err_from_json or (proc.returncode != 0 and not content):
            # 过滤纯环境警告行，保留真实错误
            err_lines = [
                ln.strip()
                for ln in (proc.stderr or "").splitlines()
                if ln.strip() and not ln.strip().lower().startswith("warning:")
            ]
            err = err_from_json or _sanitize_error_text(" ".join(err_lines) or proc.stderr or proc.stdout)
            low = err.lower()
            if any(k in low for k in ("login", "oauth", "auth", "401", "403", "credential", "sign in")):
                raise ProviderError("auth", "Antigravity 订阅尚未登录，请在「设置」点击「一键登录账号」")
            if any(k in low for k in ("quota", "429", "rate limit", "resource_exhausted", "credit")):
                raise ProviderError("quota", f"Antigravity 订阅额度暂时受限：{err}")
            raise ProviderError("network", f"Antigravity CLI 调用失败：{err or f'退出码 {proc.returncode}'}")

        if not content:
            raise ProviderError("invalid_response", "Antigravity CLI 未返回正文内容")

        return {"content": content, "usage": usage}

    def test_connection(self):
        t0 = time.monotonic()
        res = self.complete({
            "messages": [{"role": "user", "content": "请只回复四个字：连接成功"}],
            "fast_test": True,
        })
        return {
            "ok": True,
            "model": self.model or "auto",
            "reply": res["content"].strip()[:120],
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }


class DshCLIProvider:
    kind = "dsh_cli"
    name = "DeepSeek Harness (dsh)"

    @property
    def capabilities(self):
        return get_provider_capabilities(self.kind, model=self.model, provider_name=self.name)

    def __init__(self, model="deepseek-flash", timeout=180, binary=None):
        self.model = str(model or "deepseek-flash").strip()
        self.timeout = timeout
        self.binary = binary or find_cli_binary("dsh")

    def complete(self, request, on_event=None):
        if not self.binary:
            raise ProviderError("configuration", "未检测到 DeepSeek Harness CLI (dsh)，请先安装 @deepseek-ai/dsh")
        try:
            res = DSH_POOL.complete_turn(
                self.binary,
                messages=request.get("messages") or [],
                model=self.model,
                workspace_dir=request.get("workspace_dir") or "",
                session_key=request.get("session_key"),
                run_id=request.get("run_id"),
                permission_mode=request.get("permission_mode", "read_only"),
                max_tool_calls=request.get("max_tool_calls"),
                ephemeral=bool(request.get("fast_test") or not request.get("session_key")),
                persisted_session=request.get("persisted_session"),
                on_session_update=request.get("on_session_update"),
                timeout=self.timeout,
                on_event=on_event,
            )
            content = str(res.get("content") or "").strip()
            if not content:
                raise ProviderError("invalid_response", "DeepSeek Harness ACP 未返回正文内容")
            out = {
                "content": content,
                "usage": normalize_usage(res.get("usage") or {}),
            }
            if res.get("reasoning"):
                out["reasoning"] = str(res["reasoning"])
            if res.get("trace"):
                out["trace"] = res["trace"]
            return out
        except ProviderError:
            raise
        except TimeoutError as exc:
            raise ProviderError("network", str(exc)) from exc
        except (JsonRpcError, RuntimeError, OSError) as exc:
            err = _sanitize_error_text(exc)
            low = err.lower()
            if any(k in low for k in ("login", "unauthorized", "401", "auth", "credential")):
                raise ProviderError("auth", f"DeepSeek Harness 尚未登录或凭证无效：{err}") from exc
            if any(k in low for k in ("quota", "429", "rate limit", "balance", "insufficient")):
                raise ProviderError("quota", f"DeepSeek 账户额度或速率受限：{err}") from exc
            raise ProviderError("network", f"DeepSeek Harness ACP 调用失败：{err}") from exc

    def test_connection(self):
        t0 = time.monotonic()
        res = self.complete({
            "messages": [{"role": "user", "content": "请只回复四个字：连接成功"}],
            "fast_test": True,
        })
        return {
            "ok": True,
            "model": self.model or "deepseek-flash",
            "reply": res["content"].strip()[:120],
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }


class GenericAcpProvider:
    kind = "acp_cli"
    name = "通用 ACP Agent"

    def __init__(self, command="", model="auto", timeout=180, name=None):
        self.command = str(command or "").strip()
        self.model = str(model or "auto").strip()
        self.timeout = timeout
        if name:
            self.name = str(name)

    @property
    def capabilities(self):
        return get_provider_capabilities(self.kind, model=self.model, provider_name=self.name)

    def _resolve_argv(self):
        import shlex
        raw = self.command
        if raw.lower().startswith("acp://"):
            raw = raw[6:].strip()
        if not raw:
            raise ProviderError("configuration", "请在模型设置中填写 ACP Agent 启动命令（例如 opencode acp）")
        argv = shlex.split(raw, posix=(os.name != "nt"))
        if not argv:
            raise ProviderError("configuration", "ACP Agent 启动命令无效")
        exe = argv[0].strip('"')
        resolved = find_cli_binary(exe) if not Path(exe).is_file() else exe
        if not resolved:
            resolved = shutil.which(exe)
        if not resolved:
            raise ProviderError("configuration", f"未在本机 PATH 中找到可执行文件：{exe}")
        return [resolved] + argv[1:]

    def complete(self, request, on_event=None):
        argv = self._resolve_argv()
        try:
            res = GENERIC_ACP_POOL.complete_turn(
                argv,
                messages=request.get("messages") or [],
                model=self.model,
                workspace_dir=request.get("workspace_dir") or "",
                session_key=request.get("session_key"),
                run_id=request.get("run_id"),
                permission_mode=request.get("permission_mode", "read_only"),
                max_tool_calls=request.get("max_tool_calls"),
                ephemeral=bool(request.get("fast_test") or not request.get("session_key")),
                persisted_session=request.get("persisted_session"),
                on_session_update=request.get("on_session_update"),
                timeout=self.timeout,
                on_event=on_event,
            )
            content = str(res.get("content") or "").strip()
            if not content:
                raise ProviderError("invalid_response", f"{self.name} 未返回正文内容")
            out = {"content": content, "usage": normalize_usage(res.get("usage") or {})}
            if res.get("reasoning"):
                out["reasoning"] = str(res["reasoning"])
            if res.get("trace"):
                out["trace"] = res["trace"]
            return out
        except ProviderError:
            raise
        except TimeoutError as exc:
            raise ProviderError("network", str(exc)) from exc
        except (JsonRpcError, RuntimeError, OSError) as exc:
            raise ProviderError("network", f"{self.name} ACP 调用失败：{_sanitize_error_text(exc)}") from exc

    def test_connection(self):
        t0 = time.monotonic()
        res = self.complete({
            "messages": [{"role": "user", "content": "请只回复四个字：连接成功"}],
            "fast_test": True,
        })
        return {
            "ok": True,
            "model": self.model or "auto",
            "reply": res["content"].strip()[:120],
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }


class HTTPProvider:
    kind = "http"
    name = "真实模型"

    @property
    def capabilities(self):
        return get_provider_capabilities(self.kind, model=self.model, provider_name=self.name, base_url=self.base_url)

    def __init__(self, base_url=None, model=None, api_key=None, timeout=120, effort=None):
        self.base_url = (base_url or os.environ.get("AI_WORKBENCH_BASE_URL", "")).strip()
        self.model = (model or os.environ.get("AI_WORKBENCH_MODEL", "")).strip()
        self.api_key = (api_key if api_key is not None else os.environ.get("AI_WORKBENCH_API_KEY", "")).strip()
        self.timeout = timeout
        self.effort = str(effort or "").strip().lower()

    def _endpoint(self):
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def _merge_usage(self, total, part):
        if not isinstance(part, dict) or not part:
            return total
        if not total:
            return dict(part)
        merged = dict(total)
        for k in ("input_tokens", "uncached_input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens", "total_tokens"):
            merged[k] = int(merged.get(k) or 0) + int(part.get(k) or 0)
        return merged

    def complete(self, request, on_event=None):
        local = _is_local_url(self.base_url)
        if not self.base_url or not self.model or (not self.api_key and not local):
            raise ProviderError("configuration", "真实模型需要配置接口地址、模型名称和 API Key")

        url = self._endpoint()
        req_messages = [dict(m) for m in request["messages"]]
        images = [p for p in (request.get("images") or []) if p and Path(p).is_file()][:4]
        if images:
            # 将图片按 OpenAI 多模态协议附到最后一条用户消息
            for idx in range(len(req_messages) - 1, -1, -1):
                if req_messages[idx].get("role") == "user":
                    parts = [{"type": "text", "text": str(req_messages[idx].get("content") or "")}]
                    for img_p in images:
                        p_obj = Path(img_p)
                        if p_obj.stat().st_size <= 8 * 1024 * 1024:
                            mime = mimetypes.guess_type(p_obj.name)[0] or "image/png"
                            b64 = base64.b64encode(p_obj.read_bytes()).decode("ascii")
                            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                    req_messages[idx]["content"] = parts
                    break

        ws_dir = str(request.get("workspace_dir") or "").strip()
        perm_mode = normalize_permission_mode(request.get("permission_mode", "read_only"))
        tool_schemas = get_workspace_tool_schemas(perm_mode)
        enable_tools = (
            bool(ws_dir)
            and Path(ws_dir).is_dir()
            and not request.get("fast_test")
            and not request.get("disable_tools")
        )
        use_stream = on_event is not None and not request.get("disable_stream")

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AI-Workbench-Desktop/2.3",
        }
        if use_stream:
            headers["Accept"] = "text/event-stream"
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        elif local:
            headers["Authorization"] = "Bearer ollama"

        if on_event:
            on_event({"type": "phase", "phase": "连接模型"})

        def _do_open(body_dict):
            body = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers=headers)
            return urllib.request.urlopen(req, timeout=self.timeout)

        total_usage = {}
        all_reasoning = []
        trace = []
        allow_stream_options = True
        req_rounds = request.get("max_tool_rounds")
        max_rounds = max(1, min(12, int(req_rounds))) if (enable_tools and req_rounds is not None) else (8 if enable_tools else 1)
        dsml_retried = False
        tool_sig_counts = {}
        repeat_guard_hits = 0
        force_finish_next = False
        drain_steers = request.get("drain_steers")
        prune_threshold_tokens = int(request.get("prune_threshold_tokens") or 0)
        if prune_threshold_tokens <= 0:
            from storage import compute_compaction_threshold
            trig, _ = compute_compaction_threshold(self.model, self.name)
            prune_threshold_tokens = max(12000, int(trig * 0.75))

        def _inject_pending_steers():
            if not callable(drain_steers):
                return 0
            try:
                steers = drain_steers() or []
            except Exception:
                steers = []
            injected = 0
            for st in steers:
                st_txt = str(st.get("content") if isinstance(st, dict) else st or "").strip()
                if not st_txt:
                    continue
                req_messages.append({
                    "role": "user",
                    "content": f"【用户中途补充/纠偏（请优先按此调整后续步骤，无需从头重来）】\n{st_txt}",
                })
                snippet = st_txt[:400]
                trace.append({"type": "tool", "title": f"中途纠偏 · {st_txt[:60]}", "detail": snippet})
                if on_event:
                    on_event({"type": "phase", "phase": "已收到中途纠偏"})
                    on_event({"type": "tool", "tool_type": "tool", "title": f"中途纠偏 · {st_txt[:60]}", "detail": snippet, "status": "completed"})
                injected += 1
            return injected

        def _has_dsml_leak(text):
            s = str(text or "")
            return ("DSML｜" in s or "DSML|" in s) and ("invoke" in s or "calls" in s or "parameter" in s)

        def _strip_dsml(text):
            s = str(text or "")
            s = re.sub(r"<[｜|]+\s*DSML\s*[｜|]+[\s\S]*$", "", s).strip()
            return s

        for round_idx in range(max_rounds):
            _inject_pending_steers()
            # 续步前先无模型剪枝早期超大工具输出，降低上下文压力与 Token 消耗
            if round_idx > 0 and _estimate_messages_tokens(req_messages) >= prune_threshold_tokens:
                pruned_msgs, p_cnt, saved_ch = prune_large_tool_results(req_messages, keep_recent=4, min_chars=2400)
                if p_cnt > 0:
                    req_messages = pruned_msgs
                    _LOG.info("Pruned %d oversized early tool results (saved %d chars) before round %d", p_cnt, saved_ch, round_idx + 1)

            is_last_round = (round_idx >= max_rounds - 1) or force_finish_next
            round_msgs = list(req_messages)
            if enable_tools and is_last_round and trace:
                round_msgs.append({
                    "role": "user",
                    "content": "工具调用已结束，请直接基于以上全部工具返回结果输出最终完整答复（不要再输出或调用任何工具）。",
                })
            payload_body = {
                "model": self.model,
                "messages": round_msgs,
            }
            if self.effort in ("none", "low", "medium", "high", "xhigh", "max"):
                payload_body["reasoning_effort"] = self.effort
            if request.get("max_tokens"):
                payload_body["max_tokens"] = int(request["max_tokens"])
            if enable_tools and not is_last_round:
                payload_body["tools"] = tool_schemas
                payload_body["tool_choice"] = "auto"
            if use_stream:
                payload_body["stream"] = True
                if allow_stream_options:
                    payload_body["stream_options"] = {"include_usage": True}

            try:
                try:
                    response = _do_open(payload_body)
                except urllib.error.HTTPError as exc:
                    if exc.code == 400 and (allow_stream_options or "tools" in payload_body):
                        err_txt = ""
                        try:
                            err_txt = exc.read().decode("utf-8", errors="replace").lower()
                        except Exception:
                            pass
                        retry_body = dict(payload_body)
                        changed = False
                        if "stream_options" in retry_body and ("stream_options" in err_txt or not ("tool" in err_txt or "function" in err_txt)):
                            retry_body.pop("stream_options", None)
                            allow_stream_options = False
                            changed = True
                        if "tools" in retry_body and ("tool" in err_txt or "function" in err_txt):
                            retry_body.pop("tools", None)
                            retry_body.pop("tool_choice", None)
                            enable_tools = False
                            changed = True
                        if changed:
                            response = _do_open(retry_body)
                        else:
                            raise
                    else:
                        raise

                with response:
                    ctype = str(response.headers.get("Content-Type") or "").lower()
                    if use_stream and ("text/event-stream" in ctype or "event-stream" in ctype):
                        turn_res = self._consume_sse_stream(response, on_event)
                    else:
                        raw = response.read().decode("utf-8", errors="replace")
                        if use_stream and raw.lstrip().startswith("data:"):
                            turn_res = self._parse_sse_text(raw, on_event)
                        else:
                            turn_res = self._parse_json_turn(json.loads(raw))
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")
                    err_json = json.loads(err_body)
                    if isinstance(err_json, dict):
                        err_obj = err_json.get("error")
                        if isinstance(err_obj, dict) and err_obj.get("message"):
                            detail = _sanitize_error_text(err_obj["message"])
                        elif err_json.get("message"):
                            detail = _sanitize_error_text(err_json["message"])
                except Exception:
                    detail = ""

                if exc.code in (401, 403):
                    category = "auth"
                    base_msg = f"API Key 无效或无权限（HTTP {exc.code}）"
                elif exc.code == 429:
                    category = "quota"
                    base_msg = "请求过于频繁或账户额度不足（HTTP 429）"
                elif exc.code == 404:
                    category = "configuration"
                    base_msg = "接口地址或模型名称不存在（HTTP 404）"
                else:
                    category = "network"
                    base_msg = f"模型服务返回错误（HTTP {exc.code}）"
                msg = f"{base_msg}：{detail}" if detail else base_msg
                raise ProviderError(category, msg) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                reason = _sanitize_error_text(getattr(exc, "reason", exc))
                raise ProviderError("network", f"无法连接模型服务，请检查网络或接口地址（{reason}）") from exc
            except (ValueError, UnicodeError) as exc:
                raise ProviderError("invalid_response", "模型服务返回了无法解析的响应") from exc

            total_usage = self._merge_usage(total_usage, turn_res.get("usage"))
            turn_reasoning = str(turn_res.get("reasoning") or "").strip()
            if turn_reasoning:
                all_reasoning.append(turn_reasoning)
                trace.append({"type": "reasoning", "text": turn_reasoning})

            tool_calls = turn_res.get("tool_calls") or []
            if enable_tools and tool_calls and round_idx < max_rounds - 1:
                assistant_msg = {
                    "role": "assistant",
                    "content": turn_res.get("content") or "",
                    "tool_calls": tool_calls,
                }
                if turn_reasoning:
                    assistant_msg["reasoning_content"] = turn_reasoning
                req_messages.append(assistant_msg)

                for tc in tool_calls:
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    tname = str(fn.get("name") or "").strip()
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else (raw_args if isinstance(raw_args, dict) else {})
                    except Exception:
                        parsed_args = {}
                    label = format_tool_label(tname, parsed_args)
                    step_type = "command" if tname == "run_workspace_command" else "tool"
                    if on_event:
                        on_event({"type": "phase", "phase": "调用工具"})
                        on_event({"type": "tool", "tool_type": step_type, "title": label, "status": "running"})
                    result_txt = execute_workspace_tool(ws_dir, tname, parsed_args, permission_mode=perm_mode)
                    try:
                        norm_args = json.dumps(parsed_args, sort_keys=True, ensure_ascii=False)
                    except Exception:
                        norm_args = str(parsed_args)
                    sig = (tname, norm_args)
                    sig_cnt = tool_sig_counts.get(sig, 0) + 1
                    tool_sig_counts[sig] = sig_cnt
                    if sig_cnt >= 3:
                        repeat_guard_hits += 1
                        result_txt = (
                            f"{result_txt}\n\n"
                            f"【系统防循环提醒】你已第 {sig_cnt} 次以完全相同的参数调用 `{tname}`。"
                            "请勿陷入重复调用死循环；请更换排查思路，或直接基于已有信息输出结论。"
                        )
                        _LOG.info("Repeat-tool reminder triggered: %s count=%d", tname, sig_cnt)
                        if sig_cnt >= 5 or repeat_guard_hits >= 5:
                            force_finish_next = True
                    snippet = result_txt[:600].strip() if result_txt else ""
                    trace.append({"type": step_type, "title": label, "detail": snippet})
                    if on_event:
                        on_event({"type": "tool", "tool_type": step_type, "title": label, "detail": snippet, "status": "completed"})
                    req_messages.append({
                        "role": "tool",
                        "tool_call_id": str(tc.get("id") or f"call_{round_idx}_{len(trace)}"),
                        "content": result_txt,
                    })
                _inject_pending_steers()
                continue

            content = str(turn_res.get("content") or "")
            # 防护 DeepSeek 偶发把工具调用以 <｜DSML｜...> 原始文本泄露到 content 中的情况
            if _has_dsml_leak(content):
                cleaned = _strip_dsml(content)
                if not cleaned and not dsml_retried:
                    dsml_retried = True
                    enable_tools = False
                    req_messages.append({
                        "role": "user",
                        "content": "请不要再调用工具或输出任何 DSML/XML 工具标签，直接基于目前已经获取到的信息按要求的格式输出最终完整答复。",
                    })
                    continue
                content = cleaned

            used_reasoning_as_content = False
            if not content.strip() and all_reasoning:
                content = "\n\n".join(all_reasoning)
                used_reasoning_as_content = True
            if not content.strip():
                raise ProviderError("invalid_response", "模型返回的数据中缺少正文内容")

            out = {"content": content, "usage": total_usage}
            if all_reasoning and not used_reasoning_as_content:
                out["reasoning"] = "\n\n".join(all_reasoning)
            if trace:
                out["trace"] = trace
            return out

        raise ProviderError("invalid_response", "模型工具调用轮次超过上限且未输出最终内容")

    def _parse_json_turn(self, payload):
        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("invalid_response", "模型返回的数据中缺少正文内容") from exc
        content = message.get("content")
        reasoning = str(message.get("reasoning_content") or message.get("reasoning") or "").strip()
        tool_calls = message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else []
        return {
            "content": "" if content is None else str(content),
            "reasoning": reasoning,
            "tool_calls": tool_calls,
            "usage": normalize_usage(payload.get("usage", {})),
        }

    def _process_sse_lines(self, lines_iter, on_event):
        content_parts = []
        reasoning_parts = []
        tool_calls_map = {}  # index -> {"id", "type", "function": {"name", "arguments"}}
        usage = {}
        phase_sent = set()

        for raw_line in lines_iter:
            line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, (bytes, bytearray)) else str(raw_line)
            line = line.strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_str = line[5:].strip()
            else:
                continue
            if not data_str or data_str == "[DONE]":
                if data_str == "[DONE]":
                    break
                continue
            try:
                chunk = json.loads(data_str)
            except Exception:
                continue
            if not isinstance(chunk, dict):
                continue
            if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                norm = normalize_usage(chunk["usage"])
                if norm:
                    usage = norm
            choices = chunk.get("choices")
            if not isinstance(choices, list) or not choices:
                continue
            choice0 = choices[0] if isinstance(choices[0], dict) else {}
            delta = choice0.get("delta") if isinstance(choice0.get("delta"), dict) else {}

            r_delta = delta.get("reasoning_content")
            if r_delta is None:
                r_delta = delta.get("reasoning")
            if r_delta:
                r_str = str(r_delta)
                reasoning_parts.append(r_str)
                if on_event:
                    if "thinking" not in phase_sent:
                        phase_sent.add("thinking")
                        on_event({"type": "phase", "phase": "深度思考"})
                    on_event({"type": "thinking_delta", "delta": r_str})

            tc_deltas = delta.get("tool_calls")
            if isinstance(tc_deltas, list):
                for item in tc_deltas:
                    if not isinstance(item, dict):
                        continue
                    idx = int(item.get("index", 0))
                    slot = tool_calls_map.setdefault(idx, {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    })
                    if item.get("id"):
                        slot["id"] = str(item["id"])
                    if item.get("type"):
                        slot["type"] = str(item["type"])
                    fn = item.get("function")
                    if isinstance(fn, dict):
                        if fn.get("name"):
                            slot["function"]["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += str(fn["arguments"])

            c_delta = delta.get("content")
            if c_delta:
                c_str = str(c_delta)
                content_parts.append(c_str)
                if on_event:
                    if "text" not in phase_sent:
                        phase_sent.add("text")
                        on_event({"type": "phase", "phase": "生成回复"})
                    on_event({"type": "text_delta", "delta": c_str})

        tool_calls = [tool_calls_map[k] for k in sorted(tool_calls_map.keys()) if tool_calls_map[k]["function"]["name"]]
        return {
            "content": "".join(content_parts),
            "reasoning": "".join(reasoning_parts).strip(),
            "tool_calls": tool_calls,
            "usage": usage,
        }

    def _consume_sse_stream(self, response, on_event):
        return self._process_sse_lines(response, on_event)

    def _parse_sse_text(self, text, on_event):
        return self._process_sse_lines(text.splitlines(), on_event)

    def summarize_with_prefix_cache(self, messages, *, tools=None, max_tokens=1600, timeout=45):
        """Summarize conversation by replaying the exact warmed prefix (system + tools + history)
        and appending the compaction instruction as a trailing user message to preserve KV Cache.
        """
        local = _is_local_url(self.base_url)
        if not self.base_url or not self.model or (not self.api_key and not local):
            raise ProviderError("configuration", "HTTP 智能摘要需要有效模型配置")

        # 先无模型剪枝早期超大工具输出（若输入中包含 tool 消息）
        prefix_msgs, pruned_cnt, _ = prune_large_tool_results(messages, keep_recent=2, min_chars=2400)
        req_msgs = list(prefix_msgs) + [{"role": "user", "content": _COMPACTION_TAIL_INSTRUCTION}]

        payload_body = {
            "model": self.model,
            "messages": req_msgs,
            "max_tokens": int(max_tokens or 1600),
        }
        # 故意原样保留 tools schema，确保与刚预热过的请求在前缀 token 序列上字节对齐以命中 KV Cache
        if tools:
            payload_body["tools"] = tools

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AI-Workbench-Desktop/2.3",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        elif local:
            headers["Authorization"] = "Bearer ollama"

        url = self._endpoint()
        body = json.dumps(payload_body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=min(self.timeout, timeout)) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            turn = self._parse_json_turn(json.loads(raw))
        except urllib.error.HTTPError as exc:
            # 某些不兼容 tools 字段的端点回退一次不带 tools
            if exc.code == 400 and "tools" in payload_body:
                payload_body.pop("tools", None)
                body2 = json.dumps(payload_body, ensure_ascii=False).encode("utf-8")
                req2 = urllib.request.Request(url, data=body2, headers=headers)
                with urllib.request.urlopen(req2, timeout=min(self.timeout, timeout)) as resp2:
                    raw2 = resp2.read().decode("utf-8", errors="replace")
                turn = self._parse_json_turn(json.loads(raw2))
            else:
                raise ProviderError("network", f"HTTP 智能摘要失败（HTTP {exc.code}）") from exc
        except Exception as exc:
            raise ProviderError("network", f"HTTP 智能摘要失败：{exc}") from exc

        summary = str(turn.get("content") or "").strip()
        if not summary:
            raise ProviderError("invalid_response", "HTTP 智能摘要未返回正文")
        return {
            "summary": summary[:4200],
            "usage": turn.get("usage") or {},
            "pruned_tools": pruned_cnt,
        }

    def test_connection(self):
        t0 = time.monotonic()
        res = self.complete({
            "messages": [{"role": "user", "content": "请只回复四个字：连接成功"}],
            "max_tokens": 32,
        })
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": True,
            "model": self.model,
            "reply": res["content"].strip()[:120],
            "latency_ms": elapsed_ms,
        }


def provider_for(member, storage=None):
    service = str(member.get("service") or "mock").strip()
    effort = member.get("effort")
    if service in ("mock", "模拟模型"):
        return SimulatedProvider()
    if service == "codex_cli":
        return CodexCLIProvider(model=member.get("model") or "auto", effort=effort)
    if service == "gemini_cli":
        return GeminiCLIProvider(model=member.get("model") or "auto")
    if service == "dsh_cli":
        return DshCLIProvider(model=member.get("model") or "deepseek-flash")

    provider_id = member.get("provider_id")
    profile = None
    if storage is not None:
        if provider_id:
            try:
                profile = storage.get_provider(int(provider_id), include_secrets=True)
            except (TypeError, ValueError):
                profile = None
        if profile is None and service in ("http", "真实模型"):
            profile = storage.get_default_provider(include_secrets=True)

    if profile is not None:
        kind = profile.get("kind") or (
            "codex_cli" if profile.get("preset") == "codex_cli"
            else "gemini_cli" if profile.get("preset") == "gemini_cli"
            else "dsh_cli" if profile.get("preset") == "dsh_cli"
            else "acp_cli" if profile.get("preset") == "acp_cli"
            else "http"
        )
        chosen_model = member.get("model") or profile["default_model"]
        if kind == "codex_cli":
            return CodexCLIProvider(model=chosen_model, effort=effort)
        if kind == "gemini_cli":
            return GeminiCLIProvider(model=chosen_model)
        if kind == "dsh_cli":
            return DshCLIProvider(model=chosen_model)
        if kind == "acp_cli":
            return GenericAcpProvider(command=profile.get("base_url", ""), model=chosen_model, name=profile.get("name"))
        return HTTPProvider(
            base_url=profile["base_url"],
            model=chosen_model,
            api_key=profile.get("api_key", ""),
            effort=effort,
        )

    if service in ("http", "真实模型") or provider_id:
        return HTTPProvider(model=member.get("model"), effort=effort)

    return SimulatedProvider()
