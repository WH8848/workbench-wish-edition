import json
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path


SKIP_DIRS = {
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
    ".vs",
}

WORKSPACE_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_workspace_files",
            "description": "递归列出当前绑定工作区（或其子目录）内的全部文件夹与文件清单，以及按扩展名的统计信息（只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "subpath": {
                        "type": "string",
                        "description": "相对工作区根目录的子目录路径，留空表示扫描整个工作区根目录。",
                    },
                    "max_depth": {
                        "type": "integer",
                        "description": "最大递归深度，默认 6（范围 1-10）。",
                    },
                    "max_entries": {
                        "type": "integer",
                        "description": "最多返回条目数，默认 300（上限 800）。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_workspace_file",
            "description": "读取当前工作区内某个文本或代码文件的内容（带行号，只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "相对工作区根目录的文件路径，例如 src/ModEntry.cs 或 README.md。",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "起始行号（从 1 开始），默认 1。",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "结束行号（含），默认 220。",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_workspace_text",
            "description": "在当前工作区的文本/代码文件中搜索关键词（不区分大小写，只读）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "要搜索的关键字或短语。",
                    },
                    "subpath": {
                        "type": "string",
                        "description": "限定搜索的子目录（可选，默认整个工作区）。",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_git_repo",
            "description": "只读检查当前工作区的 Git 状态、分支、远程 GitHub 地址、最近提交记录、差异统计，以及（如已登录 gh CLI）GitHub 仓库信息。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["summary", "status", "remotes", "branches", "log", "diff"],
                        "description": "summary=综合概览（推荐）；status=变更状态；remotes=远程仓库；branches=分支列表；log=最近提交；diff=当前工作区差异。",
                    }
                },
                "required": [],
            },
        },
    },
]


WORKSPACE_WRITE_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "write_workspace_file",
            "description": "在当前工作区内创建新文件或覆盖写入文本文件（路径必须位于工作区内）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "相对工作区根目录的文件路径。",
                    },
                    "content": {
                        "type": "string",
                        "description": "要写入的完整文本内容（UTF-8）。",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_workspace_file",
            "description": "在当前工作区的文本文件中进行精确字符串替换（将 old_text 替换为 new_text）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "相对工作区根目录的文件路径。",
                    },
                    "old_text": {
                        "type": "string",
                        "description": "文件中原样存在的待替换片段。",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "替换后的新文本。",
                    },
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_workspace_command",
            "description": "在当前工作区目录中运行 PowerShell / 命令行命令以编译、测试或检查项目状态（超时 30 秒）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "要执行的命令字符串。",
                    },
                },
                "required": ["command"],
            },
        },
    },
]


def get_workspace_tool_schemas(permission_mode="read_only"):
    mode = normalize_permission_mode(permission_mode)
    if mode in ("workspace_write", "full_access"):
        return list(WORKSPACE_TOOL_SCHEMAS) + list(WORKSPACE_WRITE_TOOL_SCHEMAS)
    return list(WORKSPACE_TOOL_SCHEMAS)


def normalize_permission_mode(mode):
    m = str(mode or "").strip().lower()
    if m in ("workspace_write", "workspace-write", "write"):
        return "workspace_write"
    if m in ("full_access", "full-access", "danger-full-access", "full"):
        return "full_access"
    return "read_only"


def _no_window_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _safe_resolve(workspace_dir, rel_path=""):
    root = Path(str(workspace_dir or "")).resolve()
    if not root.is_dir():
        raise ValueError(f"工作区目录不存在：{root}")
    rel = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    target = (root / rel).resolve() if rel else root
    if target != root and root not in target.parents:
        raise ValueError("拒绝访问工作区目录之外的路径")
    return root, target


def _run_ro_cmd(cmd, cwd, timeout=10):
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_no_window_flags(),
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except FileNotFoundError:
        return -1, "", f"未安装命令：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return -1, "", f"命令超时：{' '.join(cmd)}"
    except Exception as exc:
        return -1, "", str(exc)


def _tool_list_files(workspace_dir, args):
    subpath = str(args.get("subpath") or "")
    max_depth = max(1, min(10, int(args.get("max_depth") or 6)))
    max_entries = max(20, min(800, int(args.get("max_entries") or 300)))
    root, target = _safe_resolve(workspace_dir, subpath)
    if not target.is_dir():
        return f"目录不存在：{subpath or '.'}"

    lines = []
    ext_counts = Counter()
    total_files = 0
    total_dirs = 0
    truncated = False

    def walk(cur, depth):
        nonlocal total_files, total_dirs, truncated
        if depth > max_depth:
            return
        try:
            items = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for item in items:
            if item.name in SKIP_DIRS or item.name.startswith("~$"):
                continue
            rel = item.relative_to(root).as_posix()
            if item.is_dir():
                total_dirs += 1
                if len(lines) < max_entries:
                    lines.append(f"{rel}/")
                else:
                    truncated = True
                walk(item, depth + 1)
            else:
                total_files += 1
                ext = item.suffix.lower() or "(无扩展名)"
                ext_counts[ext] += 1
                if len(lines) < max_entries:
                    try:
                        sz = item.stat().st_size
                    except OSError:
                        sz = 0
                    sz_txt = f"{sz}B" if sz < 1024 else f"{sz / 1024:.1f}KB" if sz < 1024 * 1024 else f"{sz / (1024 * 1024):.1f}MB"
                    lines.append(f"{rel} ({sz_txt})")
                else:
                    truncated = True

    walk(target, 1)
    top_exts = ", ".join(f"{k}: {v}" for k, v in ext_counts.most_common(12))
    header = (
        f"工作区：{root}\n"
        f"扫描路径：{subpath or '.'}（最大深度 {max_depth}）\n"
        f"统计：共 {total_dirs} 个目录，{total_files} 个文件"
        + (f"\n扩展名分布：{top_exts}" if top_exts else "")
        + ("\n（条目数超过上限，列表已截断）" if truncated else "")
    )
    body = "\n".join(lines) if lines else "（空目录）"
    return f"{header}\n\n文件清单：\n{body}"[:28000]


def _tool_read_file(workspace_dir, args):
    rel_path = str(args.get("path") or "").strip()
    if not rel_path:
        return "错误：请提供 path 参数"
    start_line = max(1, int(args.get("start_line") or 1))
    end_line = max(start_line, min(start_line + 399, int(args.get("end_line") or (start_line + 219))))
    root, target = _safe_resolve(workspace_dir, rel_path)
    if not target.is_file():
        return f"文件不存在：{rel_path}"
    size = target.stat().st_size
    if size > 500 * 1024:
        raw = target.read_bytes()[: 500 * 1024]
    else:
        raw = target.read_bytes()
    if b"\x00" in raw[:4096]:
        return f"文件 {rel_path} 为二进制文件（大小 {size} 字节），无法按文本读取。"
    text = None
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    all_lines = text.splitlines()
    total = len(all_lines)
    slice_lines = all_lines[start_line - 1 : end_line]
    numbered = "\n".join(f"{start_line + idx}: {ln}" for idx, ln in enumerate(slice_lines))
    return (
        f"文件：{target.relative_to(root).as_posix()}（总计 {total} 行，当前显示第 {start_line}-{min(end_line, total)} 行）\n"
        f"{numbered}"
    )[:24000]


def _tool_search_text(workspace_dir, args):
    query = str(args.get("query") or "").strip()
    if not query:
        return "错误：请提供 query 参数"
    subpath = str(args.get("subpath") or "")
    root, target = _safe_resolve(workspace_dir, subpath)
    if not target.exists():
        return f"路径不存在：{subpath or '.'}"
    q_low = query.lower()
    matches = []
    scanned = 0

    def scan_file(fobj):
        nonlocal scanned
        try:
            if fobj.stat().st_size > 400 * 1024:
                return
            raw = fobj.read_bytes()
            if b"\x00" in raw[:2048]:
                return
            scanned += 1
            text = raw.decode("utf-8", errors="replace")
            rel = fobj.relative_to(root).as_posix()
            for idx, ln in enumerate(text.splitlines(), 1):
                if q_low in ln.lower():
                    matches.append(f"{rel}:{idx}: {ln.strip()[:200]}")
                    if len(matches) >= 50:
                        return
        except OSError:
            return

    if target.is_file():
        scan_file(target)
    else:
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_DIRS]
            for fn in sorted(filenames):
                if fn.startswith("~$"):
                    continue
                scan_file(Path(dirpath) / fn)
                if len(matches) >= 50 or scanned >= 600:
                    break
            if len(matches) >= 50 or scanned >= 600:
                break

    if not matches:
        return f"在 {subpath or '.'} 扫描了 {scanned} 个文本文件，未找到包含「{query}」的内容。"
    return f"找到 {len(matches)} 处匹配（扫描 {scanned} 个文件）：\n" + "\n".join(matches)


def _tool_inspect_git(workspace_dir, args):
    action = str(args.get("action") or "summary").strip().lower()
    root, _ = _safe_resolve(workspace_dir, "")
    git_bin = shutil.which("git")
    if not git_bin:
        return "本机未检测到 git 命令。"

    rc, top, err = _run_ro_cmd([git_bin, "rev-parse", "--show-toplevel"], root)
    if rc != 0:
        return f"当前目录不是 Git 仓库（{err or 'not a git repository'}）。"

    sections = [f"Git 仓库根目录：{top}"]

    if action in ("summary", "remotes"):
        _, out, _ = _run_ro_cmd([git_bin, "remote", "-v"], root)
        sections.append("【远程仓库 (git remote -v)】\n" + (out or "（未配置远程仓库）"))
    if action in ("summary", "branches"):
        _, out, _ = _run_ro_cmd([git_bin, "branch", "-a"], root)
        sections.append("【分支列表 (git branch -a)】\n" + (out or "（无分支记录）"))
    if action in ("summary", "status"):
        _, out, _ = _run_ro_cmd([git_bin, "status", "-sb"], root)
        sections.append("【工作区状态 (git status -sb)】\n" + (out or "（干净）"))
    if action in ("summary", "log"):
        limit = "15" if action == "summary" else "25"
        cmd = [git_bin, "log", f"-n{limit}", "--oneline", "--decorate"]
        if action == "log":
            cmd.append("--stat")
        _, out, _ = _run_ro_cmd(cmd, root)
        sections.append("【最近提交 (git log)】\n" + (out or "（暂无提交）"))
    if action == "diff":
        _, stat, _ = _run_ro_cmd([git_bin, "diff", "--stat"], root)
        _, diff, _ = _run_ro_cmd([git_bin, "diff"], root)
        sections.append("【变更统计】\n" + (stat or "（无未暂存变更）"))
        if diff:
            sections.append("【差异详情（前 12KB）】\n" + diff[:12000])

    if action == "summary":
        gh_bin = shutil.which("gh")
        if gh_bin:
            rc_gh, gh_out, gh_err = _run_ro_cmd(
                [
                    gh_bin,
                    "repo",
                    "view",
                    "--json",
                    "nameWithOwner,url,description,isPrivate,defaultBranchRef,updatedAt,stargazerCount",
                ],
                root,
                timeout=12,
            )
            if rc_gh == 0 and gh_out:
                sections.append("【GitHub 仓库信息 (gh repo view)】\n" + gh_out)
            elif gh_err:
                sections.append(f"【GitHub CLI (gh)】未获取到远端详情：{gh_err[:200]}")

    return "\n\n".join(sections)[:24000]


def _tool_write_file(workspace_dir, args):
    rel_path = str(args.get("path") or "").strip()
    if not rel_path:
        return "错误：请提供 path 参数"
    content = str(args.get("content") if args.get("content") is not None else "")
    root, target = _safe_resolve(workspace_dir, rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"已写入文件：{target.relative_to(root).as_posix()}（{len(content)} 字符）"


def _tool_edit_file(workspace_dir, args):
    rel_path = str(args.get("path") or "").strip()
    old_text = str(args.get("old_text") if args.get("old_text") is not None else "")
    new_text = str(args.get("new_text") if args.get("new_text") is not None else "")
    if not rel_path or not old_text:
        return "错误：请提供 path 和 old_text 参数"
    root, target = _safe_resolve(workspace_dir, rel_path)
    if not target.is_file():
        return f"文件不存在：{rel_path}"
    raw = target.read_text(encoding="utf-8", errors="replace")
    if old_text not in raw:
        return f"未在 {rel_path} 中找到精确匹配的 old_text，请先读取文件确认上下文。"
    count = raw.count(old_text)
    updated = raw.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    return f"已更新文件：{target.relative_to(root).as_posix()}（替换 1 处，原匹配 {count} 处）"


def _tool_run_command(workspace_dir, args):
    from process_guard import assign_process_to_job

    command = str(args.get("command") or "").strip()
    if not command:
        return "错误：请提供 command 参数"
    root, _ = _safe_resolve(workspace_dir, "")
    shell_cmd = ["powershell", "-NoProfile", "-Command", command] if os.name == "nt" else ["sh", "-c", command]
    proc = None
    try:
        proc = subprocess.Popen(
            shell_cmd,
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_no_window_flags(),
        )
        assign_process_to_job(proc)
        stdout, stderr = proc.communicate(timeout=30)
        out = (stdout or "").strip()
        err = (stderr or "").strip()
        parts = [f"退出码：{proc.returncode}"]
        if out:
            parts.append(f"标准输出：\n{out[:16000]}")
        if err:
            parts.append(f"错误输出：\n{err[:6000]}")
        return "\n\n".join(parts)
    except subprocess.TimeoutExpired:
        if proc is not None:
            try:
                proc.kill()
                proc.communicate(timeout=2)
            except Exception:
                pass
        return "命令执行超时（超过 30 秒已终止）。"
    except Exception as exc:
        return f"命令执行失败：{exc}"


def format_tool_label(name, args):
    if name == "list_workspace_files":
        sub = str((args or {}).get("subpath") or "").strip()
        return f"列出工作区文件{f' ({sub})' if sub else ''}"
    if name == "read_workspace_file":
        p = str((args or {}).get("path") or "").strip()
        return f"读取文件 · {p or '?'}"
    if name == "search_workspace_text":
        q = str((args or {}).get("query") or "").strip()
        return f"搜索文本 · {q[:40]}"
    if name == "inspect_git_repo":
        act = str((args or {}).get("action") or "summary").strip()
        return f"查看 Git / GitHub ({act})"
    if name == "write_workspace_file":
        p = str((args or {}).get("path") or "").strip()
        return f"写入文件 · {p or '?'}"
    if name == "edit_workspace_file":
        p = str((args or {}).get("path") or "").strip()
        return f"编辑文件 · {p or '?'}"
    if name == "run_workspace_command":
        c = str((args or {}).get("command") or "").strip()
        return f"运行命令 · {c[:60]}"
    return f"调用工具 · {name}"


def execute_workspace_tool(workspace_dir, name, raw_args, permission_mode="read_only"):
    args = raw_args
    if isinstance(raw_args, str):
        try:
            args = json.loads(raw_args) if raw_args.strip() else {}
        except Exception:
            args = {}
    if not isinstance(args, dict):
        args = {}
    mode = normalize_permission_mode(permission_mode)
    try:
        if name == "list_workspace_files":
            return _tool_list_files(workspace_dir, args)
        if name == "read_workspace_file":
            return _tool_read_file(workspace_dir, args)
        if name == "search_workspace_text":
            return _tool_search_text(workspace_dir, args)
        if name == "inspect_git_repo":
            return _tool_inspect_git(workspace_dir, args)
        if name in ("write_workspace_file", "edit_workspace_file", "run_workspace_command"):
            if mode == "read_only":
                return "当前权限为「仅可查看」，已拒绝写文件或执行命令操作。如需修改请在输入框左下角切换为「工作区内修改」或「完全权限」。"
            if name == "write_workspace_file":
                return _tool_write_file(workspace_dir, args)
            if name == "edit_workspace_file":
                return _tool_edit_file(workspace_dir, args)
            if name == "run_workspace_command":
                return _tool_run_command(workspace_dir, args)
        return f"未知工具：{name}"
    except Exception as exc:
        return f"工具执行失败：{exc}"


def is_safe_readonly_command(command_line):
    """Allow strictly read-only inspection commands (used for Agy ACP permission callback)."""
    cmd = str(command_line or "").strip()
    if not cmd:
        return False
    # Block shell chaining/redirection/subshells that could write or mutate
    if any(tok in cmd for tok in (">", ">>", "|", "&&", "||", ";", "`", "$(", "\n", "\r")):
        return False
    low = cmd.lower()
    # Allowlist safe read-only prefixes
    safe_patterns = (
        r"^git\s+(status|remote|branch|log|diff|show|rev-parse|ls-files|tag|describe)\b",
        r"^gh\s+(repo\s+view|pr\s+(list|view|status)|issue\s+(list|view)|release\s+list|status)\b",
        r"^(ls|dir|tree|pwd|where|which)\b",
        r"^(get-childitem|gci|get-location|gl)\b",
    )
    return any(re.match(pat, low) for pat in safe_patterns)
