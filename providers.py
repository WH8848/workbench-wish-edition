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
from urllib.parse import urlparse


PROVIDER_PRESETS = [
    {
        "id": "codex_cli",
        "kind": "codex_cli",
        "name": "ChatGPT 订阅 (Codex)",
        "base_url": "cli://codex_cli",
        "default_model": "gpt-6-astra",
        "models": [
            "gpt-6.2-sol",
            "gpt-6.2-astra",
            "gpt-6.1-terra",
            "gpt-6.1-sol",
            "gpt-6-astra",
            "gpt-6-sol",
            "gpt-6-luna",
            "gpt-5.6-sol",
            "gpt-5.6-terra",
            "gpt-5.6-luna",
        ],
        "needs_key": False,
        "hint": "直接消耗你的 ChatGPT Plus / Pro 订阅额度（自动同步本机 Codex 可用模型列表，无需 API Key）。",
    },
    {
        "id": "gemini_cli",
        "kind": "gemini_cli",
        "name": "Gemini 订阅 (Antigravity)",
        "base_url": "cli://gemini_cli",
        "default_model": "auto",
        "models": [
            "auto",
            "gemini-3.8-flash-high",
            "gemini-4-argon-high",
            "gemini-4-neon-high",
            "gemini-4-carbon-high",
            "claude-sonnet-5-5-high",
            "claude-opus-5-5-high",
        ],
        "needs_key": False,
        "hint": "通过官方 Antigravity CLI (agy) 直接调用你的 Gemini 订阅（自动复用 Antigravity 登录态，支持 Gemini 3.8 / Gemini 4 / Claude 等）。",
    },
    {
        "id": "dsh_cli",
        "kind": "dsh_cli",
        "name": "DeepSeek Harness (dsh)",
        "base_url": "cli://dsh_cli",
        "default_model": "deepseek-flash",
        "models": ["deepseek-flash", "deepseek-v4-pro"],
        "needs_key": False,
        "hint": "通过本机 DeepSeek Harness (dsh --profile acp) 调用，自动继承全套官方插件（文件编辑/终端/联网搜索/Office/MCP/技能）。",
    },
    {
        "id": "deepseek",
        "kind": "http",
        "name": "DeepSeek API",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-flash",
        "models": ["deepseek-flash", "deepseek-v4-pro"],
        "needs_key": True,
        "hint": "性价比高，中文能力强，在 platform.deepseek.com 获取 API Key（支持 DeepSeek-V4.1-Flash / DeepSeek-V4-Pro 及思考强度）",
    },
    {
        "id": "dashscope",
        "kind": "http",
        "name": "通义千问 API",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo", "qwq-32b"],
        "needs_key": True,
        "hint": "阿里云百炼平台，在 bailian.console.aliyun.com 获取 API Key",
    },
    {
        "id": "volcengine",
        "kind": "http",
        "name": "豆包 / 火山方舟",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-1-5-pro-32k-250115",
        "models": ["doubao-1-5-pro-32k-250115", "doubao-1-5-lite-32k-250115", "deepseek-v3-250324"],
        "needs_key": True,
        "hint": "在火山方舟控制台创建 API Key，模型可填模型名或接入点 ID（ep-...）",
    },
    {
        "id": "moonshot",
        "kind": "http",
        "name": "Kimi API",
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "kimi-k2-0711-preview"],
        "needs_key": True,
        "hint": "在 platform.moonshot.cn 获取 API Key",
    },
    {
        "id": "zhipu",
        "kind": "http",
        "name": "智谱 GLM API",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-plus", "glm-4-air"],
        "needs_key": True,
        "hint": "在 open.bigmodel.cn 获取 API Key（glm-4-flash 有免费额度）",
    },
    {
        "id": "siliconflow",
        "kind": "http",
        "name": "硅基流动 API",
        "base_url": "https://api.siliconflow.cn/v1",
        "default_model": "deepseek-ai/DeepSeek-V3",
        "models": ["deepseek-ai/DeepSeek-V3", "deepseek-ai/DeepSeek-R1", "Qwen/Qwen2.5-72B-Instruct"],
        "needs_key": True,
        "hint": "聚合多家开源大模型，在 cloud.siliconflow.cn 获取 API Key",
    },
    {
        "id": "openai",
        "kind": "http",
        "name": "OpenAI API",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "o3-mini"],
        "needs_key": True,
        "hint": "OpenAI 官方或中转兼容地址（按 API 余额计费）",
    },
    {
        "id": "gemini",
        "kind": "http",
        "name": "Gemini API",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
        "needs_key": True,
        "hint": "在 Google AI Studio 获取 API Key",
    },
    {
        "id": "ollama",
        "kind": "http",
        "name": "本地 Ollama (免费)",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:7b",
        "models": ["qwen2.5:7b", "deepseek-r1:8b", "llama3.1:8b"],
        "needs_key": False,
        "hint": "本机运行 Ollama 时无需 API Key，填本机已下载的模型名即可",
    },
    {
        "id": "acp_cli",
        "kind": "acp_cli",
        "name": "通用 ACP Agent",
        "base_url": "opencode acp",
        "default_model": "auto",
        "models": ["auto"],
        "needs_key": False,
        "hint": "接入任意支持标准 ACP 协议的本地 CLI Agent（在地址栏填写启动命令，例如 opencode acp、kimi acp、qwen acp 或 claude-agent-acp）。",
    },
    {
        "id": "custom",
        "kind": "http",
        "name": "自定义兼容接口",
        "base_url": "",
        "default_model": "",
        "models": [],
        "needs_key": True,
        "hint": "任何兼容 OpenAI /chat/completions 协议的服务商或中转站",
    },
]


PROVIDER_CAPABILITIES = {
    "codex_cli": {
        "kind": "codex_cli",
        "transport": "app_server",
        "streaming": True,
        "thinking": True,
        "images": True,
        "tools": True,
        "session_reuse": True,
        "steering": True,
        "native_rules": False,
        "needs_api_key": False,
        "effort_levels": ["low", "medium", "high", "xhigh"],
    },
    "gemini_cli": {
        "kind": "gemini_cli",
        "transport": "acp",
        "streaming": True,
        "thinking": True,
        "images": True,
        "tools": True,
        "session_reuse": True,
        "steering": True,
        "native_rules": True,
        "needs_api_key": False,
        "effort_levels": [],
    },
    "dsh_cli": {
        "kind": "dsh_cli",
        "transport": "acp",
        "streaming": True,
        "thinking": True,
        "images": False,
        "tools": True,
        "session_reuse": True,
        "steering": False,
        "native_rules": False,
        "needs_api_key": False,
        "effort_levels": [],
    },
    "acp_cli": {
        "kind": "acp_cli",
        "transport": "acp",
        "streaming": True,
        "thinking": True,
        "images": False,
        "tools": True,
        "session_reuse": True,
        "steering": False,
        "native_rules": False,
        "needs_api_key": False,
        "effort_levels": [],
    },
    "http": {
        "kind": "http",
        "transport": "http_sse",
        "streaming": True,
        "thinking": True,
        "images": True,
        "tools": True,
        "session_reuse": False,
        "steering": False,
        "native_rules": False,
        "needs_api_key": True,
        "effort_levels": [],
    },
    "mock": {
        "kind": "mock",
        "transport": "local",
        "streaming": True,
        "thinking": True,
        "images": False,
        "tools": False,
        "session_reuse": False,
        "steering": False,
        "native_rules": False,
        "needs_api_key": False,
        "effort_levels": [],
    },
}


def get_provider_capabilities(kind, model="", provider_name="", base_url=""):
    """Return normalized capability flags for a provider/model combination."""
    from storage import infer_context_limit

    k = str(kind or "http").strip().lower()
    if k in ("模拟模型",):
        k = "mock"
    elif k in ("真实模型",):
        k = "http"
    base = dict(PROVIDER_CAPABILITIES.get(k, PROVIDER_CAPABILITIES["http"]))
    m = str(model or "").strip().lower()
    p = str(provider_name or "").strip().lower()
    u = str(base_url or "").strip().lower()

    if k == "http":
        is_ds = "deepseek" in m or "deepseek" in p or "deepseek" in u
        if is_ds:
            base["effort_levels"] = ["none", "low", "medium", "high", "max"]
            base["images"] = False
        elif _is_local_url(u) or "ollama" in p:
            base["needs_api_key"] = False
            base["images"] = any(tok in m for tok in ("vl", "vision", "llava", "gemma3", "minicpm"))
        else:
            base["images"] = not any(tok in m for tok in ("deepseek-r1", "qwq"))
    base["context_window"] = infer_context_limit(model, provider_name or k)
    return base


def _sanitize_error_text(text):
    cleaned = re.sub(r"(?i)(bearer\s+)[a-z0-9._\-+/=]+", r"\1***", str(text or ""))
    cleaned = re.sub(r"\bsk-[a-zA-Z0-9_\-]{8,}\b", "sk-***", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:260]


def _is_local_url(url):
    try:
        host = (urlparse(url).hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1")
    except Exception:
        return False


def _no_window_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def find_cli_binary(name):
    """Locate an installed npm/system/Antigravity CLI binary on Windows or POSIX."""
    if os.name == "nt" and name == "codex":
        # 优先使用原生 codex.exe，避免 .cmd -> node -> codex.exe 套壳导致超时/管道挂起
        npm_roots = []
        if os.environ.get("APPDATA"):
            npm_roots.append(Path(os.environ["APPDATA"]) / "npm")
        npm_roots.append(Path.home() / "AppData" / "Roaming" / "npm")
        for root in npm_roots:
            for arch_pkg, target in (
                ("@openai/codex-win32-x64", "x86_64-pc-windows-msvc"),
                ("@openai/codex-win32-arm64", "aarch64-pc-windows-msvc"),
            ):
                native = root / "node_modules" / "@openai" / "codex" / "node_modules" / arch_pkg / "vendor" / target / "bin" / "codex.exe"
                if native.is_file():
                    return str(native)

    candidates = [f"{name}.exe", f"{name}.cmd", name] if os.name == "nt" else [name]
    for cand in candidates:
        found = shutil.which(cand)
        if found:
            return found

    extra_dirs = []
    if os.name == "nt":
        localappdata = os.environ.get("LOCALAPPDATA")
        if localappdata:
            extra_dirs.append(Path(localappdata) / "agy" / "bin")
        extra_dirs.append(Path.home() / "AppData" / "Local" / "agy" / "bin")
        appdata = os.environ.get("APPDATA")
        if appdata:
            extra_dirs.append(Path(appdata) / "npm")
        extra_dirs.append(Path.home() / "AppData" / "Roaming" / "npm")
    else:
        extra_dirs.append(Path.home() / ".local" / "bin")

    for folder in extra_dirs:
        for cand in candidates:
            p = folder / cand
            if p.is_file():
                return str(p)
    return None


def _format_messages_for_cli(messages):
    role_map = {"system": "系统指令", "user": "用户", "assistant": "助手"}
    blocks = []
    for m in messages or []:
        role = role_map.get(m.get("role", "user"), m.get("role", "用户"))
        content = str(m.get("content", "")).strip()
        if content:
            blocks.append(f"【{role}】\n{content}")
    return "\n\n".join(blocks)


def get_cli_status():
    """Return installation and login status for supported official subscription CLIs."""
    result = {}

    # 1. Codex CLI (ChatGPT Plus / Pro)
    codex_bin = find_cli_binary("codex")
    codex_info = {"installed": bool(codex_bin), "path": codex_bin or "", "logged_in": False, "detail": ""}
    if codex_bin:
        try:
            proc = subprocess.run(
                [codex_bin, "login", "status"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=_no_window_flags(),
            )
            out = (proc.stdout + " " + proc.stderr).strip()
            if proc.returncode == 0 and ("logged in" in out.lower() or "chatgpt" in out.lower() or "api key" in out.lower()):
                codex_info["logged_in"] = True
                codex_info["detail"] = _sanitize_error_text(out)
            else:
                codex_info["detail"] = _sanitize_error_text(out) or "尚未登录 ChatGPT 账号"
        except Exception as exc:
            codex_info["detail"] = f"检测状态失败：{_sanitize_error_text(exc)}"
    else:
        codex_info["detail"] = "未安装 Codex CLI（需运行 npm install -g @openai/codex）"
    result["codex_cli"] = codex_info

    # 2. Gemini / Antigravity CLI (Google Antigravity subscription)
    agy_bin = find_cli_binary("agy")
    gemini_info = {"installed": bool(agy_bin), "path": agy_bin or "", "logged_in": False, "detail": ""}
    if agy_bin:
        try:
            proc = subprocess.run(
                [agy_bin, "models"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=_no_window_flags(),
            )
            out = (proc.stdout or "").strip()
            model_lines = [ln for ln in out.splitlines() if "\t" in ln]
            if proc.returncode == 0 and model_lines:
                gemini_info["logged_in"] = True
                gemini_info["detail"] = f"已登录 Antigravity 账号（检测到 {len(model_lines)} 个可用订阅模型）"
            else:
                err = _sanitize_error_text(proc.stderr or out)
                gemini_info["detail"] = err or "尚未登录 Antigravity 账号（请点击“一键登录账号”）"
        except Exception as exc:
            gemini_info["detail"] = f"检测状态失败：{_sanitize_error_text(exc)}"
    else:
        gemini_info["detail"] = "未安装 Antigravity CLI (agy)"
    result["gemini_cli"] = gemini_info

    # 3. DeepSeek Harness CLI (dsh --profile acp)
    dsh_bin = find_cli_binary("dsh")
    dsh_info = {"installed": bool(dsh_bin), "path": dsh_bin or "", "logged_in": False, "detail": ""}
    if dsh_bin:
        dsh_home = Path.home() / ".dsh"
        has_auth = (dsh_home / ".credentials.yaml").is_file() or (dsh_home / "dsh-auth").exists() or (dsh_home / "profiles").is_dir()
        dsh_info["logged_in"] = bool(has_auth)
        dsh_info["detail"] = "已检测到本机 DeepSeek Harness (dsh --profile acp) 与完整插件环境" if has_auth else "已安装 dsh，但尚未完成登录配置"
    else:
        dsh_info["detail"] = "未安装 DeepSeek Harness CLI (dsh)"
    result["dsh_cli"] = dsh_info

    return result


def launch_cli_login(kind):
    """Open an interactive terminal window for the user to complete official CLI OAuth login."""
    if kind == "codex_cli":
        binary = find_cli_binary("codex")
        if not binary:
            raise ProviderError("configuration", "未检测到 Codex CLI，请先安装 @openai/codex")
        title = "登录 ChatGPT 订阅账号 (Codex CLI)"
        hint = "正在启动官方 ChatGPT 登录，请在自动打开的浏览器中完成授权，完成后可关闭本窗口。"
        exec_line = f'call "{binary}" login'
    elif kind == "gemini_cli":
        binary = find_cli_binary("agy")
        if not binary:
            raise ProviderError("configuration", "未检测到 Antigravity CLI (agy)")
        title = "登录 Google Antigravity 订阅账号 (agy)"
        hint = "正在启动官方 Antigravity CLI：请按提示完成 Google 账号授权登录，登录成功后按 Ctrl+D 或关闭本窗口即可。"
        exec_line = f'"{binary}"'
    else:
        raise ValueError("不支持的登录类型")

    if os.name == "nt":
        script_path = Path(tempfile.gettempdir()) / f"ai_workbench_login_{kind}.cmd"
        script_body = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            f"title {title}\r\n"
            f"echo {hint}\r\n"
            "echo.\r\n"
            f"{exec_line}\r\n"
            "echo.\r\n"
            "echo 登录流程已结束，现在可以关闭本窗口并回到 AI 调度台点「刷新状态」。\r\n"
            "pause\r\n"
        )
        script_path.write_text(script_body, encoding="utf-8")
        subprocess.Popen(
            ["cmd.exe", "/c", str(script_path)],
            cwd=str(Path.home()),
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )
        return {"ok": True, "kind": kind, "message": "已打开官方登录窗口，请按提示在浏览器完成登录。"}
    raise ProviderError("configuration", "当前仅在 Windows 上支持一键弹出登录窗口")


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


from cli_sessions import AGY_POOL, CODEX_POOL, DSH_POOL, GENERIC_ACP_POOL, JsonRpcError
from workspace_tools import (
    execute_workspace_tool,
    format_tool_label,
    get_workspace_tool_schemas,
    normalize_permission_mode,
)


class ProviderError(Exception):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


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
                    session_key=request.get("session_key"),
                    run_id=request.get("run_id"),
                    permission_mode=request.get("permission_mode", "read_only"),
                    ephemeral=bool(request.get("fast_test") or not request.get("session_key")),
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
                    session_key=request.get("session_key"),
                    run_id=request.get("run_id"),
                    permission_mode=request.get("permission_mode", "read_only"),
                    max_tool_calls=request.get("max_tool_calls"),
                    ephemeral=bool(request.get("fast_test") or not request.get("session_key")),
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

        def _has_dsml_leak(text):
            s = str(text or "")
            return ("DSML｜" in s or "DSML|" in s) and ("invoke" in s or "calls" in s or "parameter" in s)

        def _strip_dsml(text):
            s = str(text or "")
            s = re.sub(r"<[｜|]+\s*DSML\s*[｜|]+[\s\S]*$", "", s).strip()
            return s

        for round_idx in range(max_rounds):
            is_last_round = round_idx >= max_rounds - 1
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
                    snippet = result_txt[:600].strip() if result_txt else ""
                    trace.append({"type": step_type, "title": label, "detail": snippet})
                    if on_event:
                        on_event({"type": "tool", "tool_type": step_type, "title": label, "detail": snippet, "status": "completed"})
                    req_messages.append({
                        "role": "tool",
                        "tool_call_id": str(tc.get("id") or f"call_{round_idx}_{len(trace)}"),
                        "content": result_txt,
                    })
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


_AGY_MODELS_CACHE = {"ts": 0.0, "items": []}
_QUOTA_CACHE = {"ts": 0.0, "data": None}

EFFORT_LABELS = {"low": "低", "medium": "中", "high": "高", "xhigh": "超高"}
CODEX_EFFORT_LABELS = {"low": "低", "medium": "中", "high": "高", "xhigh": "极高"}
EFFORT_ORDER = ("low", "medium", "high", "xhigh")


def _read_codex_models():
    """Read visible models and standard 4 reasoning efforts (low/medium/high/xhigh) from ~/.codex/models_cache.json."""
    codex_dir = Path.home() / ".codex"
    for fname in ("models_cache.json", "models_cache.codex_work_desktop.json"):
        path = codex_dir / fname
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            models = data.get("models") if isinstance(data, dict) else data
            if not isinstance(models, list):
                continue
            parsed = []
            for m in models:
                if not isinstance(m, dict):
                    continue
                if m.get("visibility") == "hide":
                    continue
                slug = str(m.get("slug") or "").strip()
                if not slug:
                    continue
                raw_name = str(m.get("display_name") or slug).strip()
                pretty = re.sub(r"(?i)^(gpt-[0-9.]+)-", r"\1 ", raw_name)
                raw_effs = [
                    str(e.get("effort") or "").lower()
                    for e in (m.get("supported_reasoning_levels") or [])
                    if isinstance(e, dict) and e.get("effort")
                ]
                effs = [k for k in EFFORT_ORDER if k in raw_effs] or list(EFFORT_ORDER)
                parsed.append((slug, pretty, effs))
            if parsed:
                return parsed
        except Exception:
            continue
    return []


def _ts_to_iso(ts):
    if not ts:
        return ""
    try:
        from datetime import datetime, timezone
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return ""


def _format_codex_quota_bars(rl, updated_at):
    bars = []
    for key, default_label in (("primary", "5小时"), ("secondary", "每周")):
        win = rl.get(key)
        if not isinstance(win, dict):
            continue
        used_raw = win.get("usedPercent") if "usedPercent" in win else win.get("used_percent")
        if used_raw is None:
            continue
        used = float(used_raw)
        rem = round(max(0.0, min(100.0, 100.0 - used)), 1)
        mins = int(win.get("windowDurationMins") or win.get("window_minutes") or 0)
        if mins == 300:
            label = "5小时"
        elif mins == 10080:
            label = "每周"
        elif mins > 0:
            label = f"{mins // 60}小时"
        else:
            label = default_label
        resets_at = win.get("resetsAt") if "resetsAt" in win else win.get("resets_at")
        val_txt = f"余 {rem:.0f}%" if abs(rem - round(rem)) < 0.05 else f"余 {rem:.1f}%"
        bars.append({
            "label": label,
            "reset_at": _ts_to_iso(resets_at),
            "percent": rem,
            "mode": "remaining",
            "value_text": val_txt,
        })
    if not bars:
        return None
    plan = str(rl.get("planType") or rl.get("plan_type") or "").strip()
    title = f"Codex ({plan.capitalize()})" if plan else "Codex"
    return {
        "id": "codex",
        "title": title,
        "color": "blue",
        "updated_at": updated_at,
        "bars": bars,
    }


def _read_codex_quota_live():
    """Query live ChatGPT/Codex subscription rate limits via persistent `codex app-server` stdio JSON-RPC."""
    codex_bin = find_cli_binary("codex")
    if not codex_bin:
        return None
    if os.environ.get("AI_WORKBENCH_DISABLE_PERSISTENT_CLI") != "1" and Path(codex_bin).is_file():
        try:
            rl = CODEX_POOL.read_rate_limits(codex_bin, timeout=8.0)
            if isinstance(rl, dict):
                from datetime import datetime, timezone
                now_str = datetime.now(timezone.utc).isoformat(timespec="seconds")
                return _format_codex_quota_bars(rl, now_str)
        except Exception:
            pass
    proc = None
    try:
        proc = subprocess.Popen(
            [codex_bin, "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
        )
        reqs = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "workbench", "version": "2.0"}, "capabilities": {}},
            },
            {"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}},
        ]
        import threading
        watchdog = threading.Timer(8.0, lambda: proc.kill() if proc.poll() is None else None)
        watchdog.daemon = True
        watchdog.start()
        try:
            for r in reqs:
                proc.stdin.write(json.dumps(r) + "\n")
            proc.stdin.flush()

            result_rl = None
            while True:
                line = proc.stdout.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if msg.get("id") == 2 and isinstance(msg.get("result"), dict):
                    rl = msg["result"].get("rateLimits")
                    if isinstance(rl, dict):
                        result_rl = rl
                    break
        finally:
            watchdog.cancel()

        if result_rl:
            from datetime import datetime, timezone
            now_str = datetime.now(timezone.utc).isoformat(timespec="seconds")
            return _format_codex_quota_bars(result_rl, now_str)
    except Exception:
        return None
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
    return None


def _read_codex_quota():
    live = _read_codex_quota_live()
    if live:
        return live

    sess_dir = Path.home() / ".codex" / "sessions"
    if not sess_dir.exists():
        return None
    try:
        files = sorted(sess_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception:
        return None

    best = None  # (timestamp_str, rl_dict)
    for f in files[:20]:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in reversed(lines):
                if '"rate_limits"' not in line:
                    continue
                obj = json.loads(line)
                rl = obj.get("payload", {}).get("rate_limits") or obj.get("rate_limits")
                if not isinstance(rl, dict) or not rl.get("primary"):
                    continue
                ts = str(obj.get("timestamp") or _ts_to_iso(f.stat().st_mtime))
                if best is None or ts > best[0]:
                    best = (ts, rl)
                break
        except Exception:
            continue
    if best:
        return _format_codex_quota_bars(best[1], best[0])
    return None


def _read_antigravity_quota():
    agy_bin = find_cli_binary("agy")
    if not agy_bin:
        return None
    try:
        proc = subprocess.run(
            [agy_bin, "--output-format", "json", "-p", "/usage"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=_no_window_flags(),
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        raw = proc.stdout.strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            return None
        payload = json.loads(raw[start : end + 1])
        groups = payload.get("command", {}).get("data", {}).get("groups") or []
        bars = []
        for g in groups:
            gname = str(g.get("name") or "")
            is_gemini = "gemini" in gname.lower()
            prefix = "" if is_gemini else "Claude/GPT · "
            for b in g.get("buckets") or []:
                frac = b.get("remaining_fraction")
                if frac is None:
                    continue
                rem_pct = round(max(0.0, min(100.0, float(frac) * 100.0)), 1)
                win = str(b.get("window") or "")
                win_label = "每周" if win == "weekly" else "5小时" if win == "5h" else str(b.get("name") or win)
                reset_time = str(b.get("reset_time") or "")
                if reset_time.startswith("1970-"):
                    reset_time = ""
                val_txt = f"余 {rem_pct:.0f}%" if abs(rem_pct - round(rem_pct)) < 0.05 else f"余 {rem_pct:.1f}%"
                bars.append({
                    "label": f"{prefix}{win_label}",
                    "reset_at": reset_time,
                    "percent": rem_pct,
                    "mode": "remaining",
                    "value_text": val_txt,
                })
        if bars:
            from datetime import datetime, timezone
            return {
                "id": "antigravity",
                "title": "Gemini (Antigravity)",
                "color": "teal",
                "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "bars": bars,
            }
    except Exception:
        return None
    return None


def _read_deepseek_balances(storage):
    items = []
    for p in storage.list_providers(include_secrets=True):
        kind = p.get("kind") or "http"
        if kind != "http":
            continue
        url = str(p.get("base_url") or "").lower()
        key = str(p.get("api_key") or "").strip()
        if not key or ("deepseek" not in url and p.get("preset") != "deepseek"):
            continue
        parsed = urlparse(p["base_url"])
        if not parsed.scheme or not parsed.netloc:
            continue
        balance_url = f"{parsed.scheme}://{parsed.netloc}/user/balance"
        try:
            req = urllib.request.Request(
                balance_url,
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "AI-Workbench/2.1"},
            )
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            infos = data.get("balance_infos") or []
            if infos:
                bars = []
                for bi in infos:
                    cur = bi.get("currency", "CNY")
                    sym = "¥" if cur == "CNY" else "$" if cur == "USD" else f"{cur} "
                    total = bi.get("total_balance", "0")
                    bars.append({
                        "label": f"可用余额 ({cur})",
                        "reset_at": "",
                        "percent": 100.0 if data.get("is_available") else 0.0,
                        "mode": "remaining",
                        "value_text": f"{sym}{total}",
                    })
                from datetime import datetime, timezone
                items.append({
                    "id": f"provider-{p['id']}",
                    "title": p["name"],
                    "color": "purple",
                    "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "bars": bars,
                })
        except Exception:
            continue
    return items


def get_quota_summary(storage, force_refresh=False):
    now = time.monotonic()
    if not force_refresh and _QUOTA_CACHE["data"] is not None and (now - _QUOTA_CACHE["ts"]) < 60:
        return _QUOTA_CACHE["data"]

    quotas = []
    codex_q = _read_codex_quota()
    if codex_q:
        quotas.append(codex_q)
    agy_q = _read_antigravity_quota()
    if agy_q:
        quotas.append(agy_q)
    quotas.extend(_read_deepseek_balances(storage))

    _QUOTA_CACHE["ts"] = now
    _QUOTA_CACHE["data"] = quotas
    return quotas


def _fetch_agy_models():
    now = time.monotonic()
    if _AGY_MODELS_CACHE["items"] and (now - _AGY_MODELS_CACHE["ts"]) < 120:
        return _AGY_MODELS_CACHE["items"]
    agy_bin = find_cli_binary("agy")
    if not agy_bin:
        return []
    try:
        proc = subprocess.run(
            [agy_bin, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=_no_window_flags(),
        )
        if proc.returncode != 0:
            return _AGY_MODELS_CACHE["items"]
        parsed = []
        for line in (proc.stdout or "").splitlines():
            if "\t" not in line:
                continue
            mid, label = line.split("\t", 1)
            mid, label = mid.strip(), label.strip()
            if mid:
                parsed.append((mid, label))
        if parsed:
            _AGY_MODELS_CACHE["ts"] = now
            _AGY_MODELS_CACHE["items"] = parsed
        return parsed
    except Exception:
        return _AGY_MODELS_CACHE["items"]


def _group_agy_models(raw_items, provider):
    """Group agy model variants (low/medium/high/xhigh) into clean family items."""
    groups = []
    group_map = {}

    for mid, label in raw_items:
        m = re.match(r"^(.*?)\s*\((Low|Medium|High|XHigh)\)$", label, re.IGNORECASE)
        if m:
            family_name = m.group(1).strip()
            effort_key = m.group(2).lower()
        else:
            family_name = label or mid
            effort_key = None

        if family_name.startswith("Orchestrator"):
            family_name = family_name.replace("Orchestrator", "编排器", 1)

        if effort_key:
            grp = group_map.get(family_name)
            if grp is None:
                grp = {
                    "id": f"agy:{family_name}",
                    "label": family_name,
                    "provider_id": provider["id"],
                    "provider_name": provider["name"],
                    "service": "gemini_cli",
                    "group": "Gemini / Antigravity 订阅",
                    "efforts": [],
                }
                group_map[family_name] = grp
                groups.append(grp)
            grp["efforts"].append({
                "key": effort_key,
                "label": EFFORT_LABELS.get(effort_key, effort_key),
                "model": mid,
                "effort": effort_key,
            })
        else:
            groups.append({
                "id": f"agy:{mid}",
                "label": family_name,
                "provider_id": provider["id"],
                "provider_name": provider["name"],
                "service": "gemini_cli",
                "group": "Gemini / Antigravity 订阅",
                "model": mid,
                "effort": "",
                "efforts": [],
            })

    for grp in groups:
        if grp["efforts"]:
            grp["efforts"].sort(key=lambda x: EFFORT_ORDER.index(x["key"]) if x["key"] in EFFORT_ORDER else 99)
            default_opt = next((e for e in grp["efforts"] if e["key"] == "high"), grp["efforts"][0])
            grp["model"] = default_opt["model"]
            grp["effort"] = default_opt["effort"]
    return groups


def get_model_catalog(storage):
    """Build grouped clickable model list (with Thinking effort submenus) from saved providers."""
    providers = storage.list_providers(include_secrets=False)
    sections = []

    for p in providers:
        kind = p.get("kind") or (p.get("preset") if p.get("preset") in ("codex_cli", "gemini_cli", "dsh_cli", "acp_cli") else "http")
        if kind == "acp_cli":
            models = [m for m in (p.get("models") or [p.get("default_model") or "auto"]) if m]
            if (p.get("default_model") or "auto") not in models:
                models.insert(0, p.get("default_model") or "auto")
            items = [
                {
                    "id": f"p{p['id']}:{m}",
                    "label": f"{p['name']}" if m in ("auto", "default") else f"{p['name']} · {m}",
                    "provider_id": p["id"],
                    "provider_name": p["name"],
                    "service": "acp_cli",
                    "model": m,
                    "effort": "",
                    "efforts": [],
                }
                for m in models
            ]
            sections.append({"title": p["name"], "kind": "acp_cli", "provider_id": p["id"], "items": items})

        elif kind == "dsh_cli":
            ds_labels = {
                "deepseek-flash": "DeepSeek-V4.1-Flash (DSH)",
                "deepseek-v4-pro": "DeepSeek-V4-Pro (DSH)",
            }
            raw_models = [m for m in (p.get("models") or ["deepseek-flash", "deepseek-v4-pro"]) if m]
            for canonical in ("deepseek-flash", "deepseek-v4-pro"):
                if canonical not in raw_models:
                    raw_models.append(canonical)
            items = [
                {
                    "id": f"p{p['id']}:{m}",
                    "label": ds_labels.get(m, f"{m} (DSH)"),
                    "provider_id": p["id"],
                    "provider_name": p["name"],
                    "service": "dsh_cli",
                    "model": m,
                    "effort": "",
                    "efforts": [],
                }
                for m in raw_models
            ]
            sections.append({"title": p["name"], "kind": "dsh_cli", "provider_id": p["id"], "items": items})

        elif kind == "gemini_cli":
            raw = _fetch_agy_models()
            if raw:
                items = _group_agy_models(raw, p)
            else:
                items = [
                    {
                        "id": f"p{p['id']}:{m}",
                        "label": "默认模型 (auto)" if m == "auto" else m,
                        "provider_id": p["id"],
                        "provider_name": p["name"],
                        "service": "gemini_cli",
                        "model": m,
                        "effort": "",
                        "efforts": [],
                    }
                    for m in (p.get("models") or [p["default_model"]])
                ]
            sections.append({"title": p["name"], "kind": "gemini_cli", "provider_id": p["id"], "items": items})

        elif kind == "codex_cli":
            cached = _read_codex_models()
            items = []
            if cached:
                for slug, pretty, eff_keys in cached:
                    default_eff = "high" if "high" in eff_keys else eff_keys[0]
                    items.append({
                        "id": f"p{p['id']}:{slug}",
                        "label": pretty,
                        "provider_id": p["id"],
                        "provider_name": p["name"],
                        "service": "codex_cli",
                        "model": slug,
                        "effort": default_eff,
                        "efforts": [
                            {"key": k, "label": CODEX_EFFORT_LABELS.get(k, k), "model": slug, "effort": k}
                            for k in eff_keys
                        ],
                    })
            else:
                models = [m for m in (p.get("models") or [p["default_model"]]) if m]
                if p["default_model"] not in models:
                    models.insert(0, p["default_model"])
                for m in models:
                    display = "ChatGPT 自动默认" if m == "auto" else m
                    items.append({
                        "id": f"p{p['id']}:{m}",
                        "label": display,
                        "provider_id": p["id"],
                        "provider_name": p["name"],
                        "service": "codex_cli",
                        "model": m,
                        "effort": "high",
                        "efforts": [
                            {"key": k, "label": CODEX_EFFORT_LABELS[k], "model": m, "effort": k}
                            for k in ("low", "medium", "high", "xhigh")
                        ],
                    })
            sections.append({"title": p["name"], "kind": "codex_cli", "provider_id": p["id"], "items": items})

        else:
            is_deepseek = (
                p.get("preset") == "deepseek"
                or "deepseek" in str(p.get("base_url") or "").lower()
            )
            if is_deepseek:
                ds_labels = {
                    "deepseek-flash": "DeepSeek-V4.1-Flash",
                    "deepseek-v4-pro": "DeepSeek-V4-Pro",
                }
                ds_efforts = [
                    ("none", "关闭"),
                    ("low", "低"),
                    ("medium", "中"),
                    ("high", "高"),
                    ("max", "Max"),
                ]
                # 同步 DeepSeek 官方 API 支持的模型（deepseek-flash / deepseek-v4-pro）
                raw_models = [m for m in (p.get("models") or []) if m and m not in ("deepseek-chat", "deepseek-reasoner")]
                for canonical in ("deepseek-flash", "deepseek-v4-pro"):
                    if canonical not in raw_models:
                        raw_models.append(canonical)
                if p.get("default_model") and p["default_model"] not in raw_models and p["default_model"] not in ("deepseek-chat", "deepseek-reasoner"):
                    raw_models.insert(0, p["default_model"])
                items = [
                    {
                        "id": f"p{p['id']}:{m}",
                        "label": ds_labels.get(m, m),
                        "provider_id": p["id"],
                        "provider_name": p["name"],
                        "service": "http",
                        "model": m,
                        "effort": "high",
                        "efforts": [
                            {"key": k, "label": lbl, "model": m, "effort": k}
                            for k, lbl in ds_efforts
                        ],
                    }
                    for m in raw_models
                ]
            else:
                models = [m for m in (p.get("models") or [p["default_model"]]) if m]
                if p["default_model"] not in models:
                    models.insert(0, p["default_model"])
                items = [
                    {
                        "id": f"p{p['id']}:{m}",
                        "label": m,
                        "provider_id": p["id"],
                        "provider_name": p["name"],
                        "service": "http",
                        "model": m,
                        "effort": "",
                        "efforts": [],
                    }
                    for m in models
                ]
            sections.append({"title": p["name"], "kind": "http", "provider_id": p["id"], "items": items})

    sections.append({
        "title": "演示",
        "kind": "mock",
        "provider_id": None,
        "items": [{
            "id": "mock:simulated",
            "label": "内置模拟模型（免密钥演示）",
            "provider_id": None,
            "provider_name": "模拟模型",
            "service": "mock",
            "model": "simulated",
            "effort": "",
            "efforts": [],
        }],
    })
    provider_by_id = {p["id"]: p for p in providers if p.get("id") is not None}
    for sec in sections:
        sec_kind = sec.get("kind") or "http"
        p_cfg = provider_by_id.get(sec.get("provider_id")) or {}
        sec["capabilities"] = get_provider_capabilities(
            sec_kind,
            model=p_cfg.get("default_model", ""),
            provider_name=sec.get("title", ""),
            base_url=p_cfg.get("base_url", ""),
        )
        for item in sec.get("items") or []:
            item["capabilities"] = get_provider_capabilities(
                item.get("service") or sec_kind,
                model=item.get("model", ""),
                provider_name=item.get("provider_name") or sec.get("title", ""),
                base_url=p_cfg.get("base_url", ""),
            )
    return sections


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
