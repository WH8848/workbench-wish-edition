import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse


class ProviderError(Exception):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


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


_AGY_MODELS_CACHE = {"ts": 0.0, "items": []}

EFFORT_LABELS = {"low": "低", "medium": "中", "high": "高", "xhigh": "超高"}
CODEX_EFFORT_LABELS = {"low": "低", "medium": "中", "high": "高", "xhigh": "极高"}
EFFORT_ORDER = ("low", "medium", "high", "xhigh")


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
