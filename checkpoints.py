import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


CHECKPOINT_REF_PREFIX = "refs/ai-workbench/checkpoints"

MEMORY_TEMPLATE = """# 项目记忆与规范 (MEMORY.md)

> 本文件会自动注入本项目的 AI 对话上下文中（可在右侧面板随时编辑或开关）。

## 项目背景
- 项目简介：
- 核心目标：

## 技术栈与目录约定
- 主要语言 / 框架：
- 关键目录与入口文件：

## 编码与回复偏好
- 回复语言：简洁中文，优先给结论与可执行方案
- 修改代码前先确认边界条件，改完务必验证
- 禁止事项：
"""


def _no_window_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _estimate_tokens(text):
    raw = str(text or "").strip()
    if not raw:
        return 0
    cjk = sum(1 for ch in raw if "\u4e00" <= ch <= "\u9fff")
    other = len(raw) - cjk
    return max(1, int(round(cjk / 1.45 + other / 3.8)))


def _run_git(args, cwd, env_extra=None, timeout=12):
    git_bin = shutil.which("git")
    if not git_bin:
        return -1, "", "未检测到 git 命令"
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    try:
        proc = subprocess.run(
            [git_bin] + list(args),
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_no_window_flags(),
        )
        return proc.returncode, (proc.stdout or ""), (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "", "git 命令执行超时"
    except Exception as exc:
        return -1, "", str(exc)


def get_git_root(workspace_dir):
    ws = str(workspace_dir or "").strip()
    if not ws or not Path(ws).is_dir():
        return None
    rc, out, _ = _run_git(["rev-parse", "--show-toplevel"], ws, timeout=5)
    if rc != 0 or not out.strip():
        return None
    p = Path(out.strip())
    return p if p.is_dir() else None


def _snapshot_tree_sha(repo_root):
    """Capture full working tree (tracked + non-ignored untracked) into a Git tree SHA using an isolated temp index."""
    fd, tmp_idx = tempfile.mkstemp(prefix="aiwb_idx_")
    os.close(fd)
    try:
        # Remove the empty 0-byte file so git creates a valid fresh index
        Path(tmp_idx).unlink(missing_ok=True)
        env_extra = {"GIT_INDEX_FILE": tmp_idx}
        rc_add, _, err_add = _run_git(["add", "-A"], repo_root, env_extra=env_extra, timeout=12)
        if rc_add != 0:
            return None, err_add.strip()
        rc_tree, tree_out, err_tree = _run_git(["write-tree"], repo_root, env_extra=env_extra, timeout=10)
        if rc_tree != 0 or not tree_out.strip():
            return None, err_tree.strip()
        return tree_out.strip(), ""
    finally:
        Path(tmp_idx).unlink(missing_ok=True)


def capture_checkpoint(workspace_dir, run_id, label="", kind="turn"):
    """Save a hidden Git checkpoint ref under refs/ai-workbench/checkpoints/ without touching user branches or index."""
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        return None

    tree_sha, err = _snapshot_tree_sha(repo_root)
    if not tree_sha:
        return None

    prefix = f"{CHECKPOINT_REF_PREFIX}/run-{int(run_id)}/"
    # Find latest ref for this run as parent (for concise per-turn diffs)
    rc_prev, prev_out, _ = _run_git(
        ["for-each-ref", "--sort=-committerdate", "--count=1", "--format=%(objectname)\t%(tree)", prefix],
        repo_root,
        timeout=5,
    )
    parent_sha = ""
    prev_tree = ""
    if rc_prev == 0 and prev_out.strip():
        parts = prev_out.strip().splitlines()[0].split("\t")
        if len(parts) >= 2:
            parent_sha, prev_tree = parts[0].strip(), parts[1].strip()

    # If post-turn snapshot has identical tree to pre-turn snapshot, skip duplicate noise unless pre/backup
    if kind == "post" and prev_tree and prev_tree == tree_sha:
        return {"skipped": True, "tree": tree_sha}

    meta = json.dumps({"kind": str(kind), "label": str(label or "")[:120], "run_id": int(run_id)}, ensure_ascii=False)
    cmd = ["commit-tree", tree_sha, "-m", meta]
    if parent_sha:
        cmd.extend(["-p", parent_sha])
    else:
        rc_head, head_out, _ = _run_git(["rev-parse", "--verify", "HEAD"], repo_root, timeout=4)
        if rc_head == 0 and head_out.strip():
            cmd.extend(["-p", head_out.strip()])

    env_author = {
        "GIT_AUTHOR_NAME": "AI Workbench",
        "GIT_AUTHOR_EMAIL": "workbench@local",
        "GIT_COMMITTER_NAME": "AI Workbench",
        "GIT_COMMITTER_EMAIL": "workbench@local",
    }
    rc_cm, cm_out, _ = _run_git(cmd, repo_root, env_extra=env_author, timeout=8)
    if rc_cm != 0 or not cm_out.strip():
        return None
    commit_sha = cm_out.strip()
    stamp = int(time.time() * 1000)
    safe_kind = re.sub(r"[^a-zA-Z0-9_-]", "", str(kind or "turn")) or "turn"
    ref_name = f"{prefix}{stamp}-{safe_kind}"
    rc_upd, _, _ = _run_git(["update-ref", ref_name, commit_sha], repo_root, timeout=5)
    if rc_upd != 0:
        return None

    # Prune old checkpoints for this run beyond 40 to keep repo tiny
    rc_all, all_out, _ = _run_git(
        ["for-each-ref", "--sort=-committerdate", "--format=%(refname)", prefix],
        repo_root,
        timeout=5,
    )
    if rc_all == 0 and all_out.strip():
        refs = [ln.strip() for ln in all_out.splitlines() if ln.strip()]
        for stale in refs[40:]:
            _run_git(["update-ref", "-d", stale], repo_root, timeout=4)

    return {"ref": ref_name, "sha": commit_sha, "tree": tree_sha, "label": label, "kind": safe_kind}


def list_run_checkpoints(workspace_dir, run_id):
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        return []
    prefix = f"{CHECKPOINT_REF_PREFIX}/run-{int(run_id)}/"
    rc, out, _ = _run_git(
        ["for-each-ref", "--sort=-committerdate", "--format=%(refname)\t%(objectname)\t%(committerdate:iso-strict)\t%(subject)", prefix],
        repo_root,
        timeout=6,
    )
    if rc != 0 or not out.strip():
        return []
    items = []
    for ln in out.splitlines():
        parts = ln.split("\t", 3)
        if len(parts) < 4:
            continue
        ref_name, sha, dt_str, subj = parts
        kind = "turn"
        label = subj.strip()
        try:
            meta = json.loads(subj)
            if isinstance(meta, dict):
                kind = str(meta.get("kind") or "turn")
                label = str(meta.get("label") or "")
        except Exception:
            pass
        items.append({
            "ref": ref_name.strip(),
            "sha": sha.strip(),
            "short_sha": sha.strip()[:7],
            "created_at": dt_str.strip(),
            "kind": kind,
            "label": label or ("执行前快照" if kind == "pre" else "执行后快照" if kind == "post" else "回滚前备份" if kind == "pre_rollback" else "检查点"),
        })
    return items


def _parse_unified_diff(diff_text, status_map=None):
    files = []
    cur_file = None
    cur_hunk = None
    old_line = 0
    new_line = 0
    total_add = 0
    total_del = 0
    status_map = status_map or {}

    for raw_ln in (diff_text or "").splitlines():
        if raw_ln.startswith("diff --git "):
            m = re.match(r"^diff --git a/(.+?) b/(.+)$", raw_ln)
            path = m.group(2) if m else raw_ln[11:].strip()
            cur_file = {
                "path": path,
                "status": status_map.get(path, "M"),
                "additions": 0,
                "deletions": 0,
                "hunks": [],
            }
            files.append(cur_file)
            cur_hunk = None
            continue
        if cur_file is None:
            continue
        if raw_ln.startswith("new file mode"):
            cur_file["status"] = "A"
            continue
        if raw_ln.startswith("deleted file mode"):
            cur_file["status"] = "D"
            continue
        if raw_ln.startswith("--- ") or raw_ln.startswith("+++ ") or raw_ln.startswith("index ") or raw_ln.startswith("similarity ") or raw_ln.startswith("rename "):
            continue
        if raw_ln.startswith("Binary files "):
            cur_file["binary"] = True
            continue
        if raw_ln.startswith("@@ "):
            hm = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw_ln)
            old_line = int(hm.group(1)) if hm else 1
            new_line = int(hm.group(2)) if hm else 1
            cur_hunk = {"header": raw_ln, "lines": []}
            cur_file["hunks"].append(cur_hunk)
            continue
        if cur_hunk is None:
            continue
        if len(cur_hunk["lines"]) >= 500:
            continue
        if raw_ln.startswith("+"):
            cur_hunk["lines"].append({"type": "add", "old_no": None, "new_no": new_line, "text": raw_ln[1:]})
            new_line += 1
            cur_file["additions"] += 1
            total_add += 1
        elif raw_ln.startswith("-"):
            cur_hunk["lines"].append({"type": "del", "old_no": old_line, "new_no": None, "text": raw_ln[1:]})
            old_line += 1
            cur_file["deletions"] += 1
            total_del += 1
        elif raw_ln.startswith(" "):
            cur_hunk["lines"].append({"type": "ctx", "old_no": old_line, "new_no": new_line, "text": raw_ln[1:]})
            old_line += 1
            new_line += 1
        elif raw_ln.startswith("\\"):
            cur_hunk["lines"].append({"type": "meta", "old_no": None, "new_no": None, "text": raw_ln})

    return files, total_add, total_del


def get_workspace_diff(workspace_dir, base_ref=None, target_ref=None):
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        return {
            "is_git": False,
            "repo_root": "",
            "branch": "",
            "total_files": 0,
            "additions": 0,
            "deletions": 0,
            "files": [],
        }

    _, branch_out, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root, timeout=4)
    branch = branch_out.strip()

    if base_ref:
        if target_ref:
            rc, diff_out, _ = _run_git(["diff", "--no-color", "-U3", base_ref, target_ref], repo_root, timeout=10)
        else:
            # Diff checkpoint ref against current working tree (including untracked)
            cur_tree, _ = _snapshot_tree_sha(repo_root)
            if cur_tree:
                rc, diff_out, _ = _run_git(["diff", "--no-color", "-U3", base_ref, cur_tree], repo_root, timeout=10)
            else:
                rc, diff_out, _ = _run_git(["diff", "--no-color", "-U3", base_ref], repo_root, timeout=10)
        files, total_add, total_del = _parse_unified_diff(diff_out if rc == 0 else "")
        return {
            "is_git": True,
            "repo_root": str(repo_root),
            "branch": branch,
            "base_ref": base_ref,
            "target_ref": target_ref or "WORKING_TREE",
            "total_files": len(files),
            "additions": total_add,
            "deletions": total_del,
            "files": files[:80],
        }

    # Current working tree changes vs HEAD
    rc_st, st_out, _ = _run_git(["status", "--porcelain=v1", "-uall"], repo_root, timeout=6)
    status_map = {}
    untracked = []
    if rc_st == 0:
        for ln in st_out.splitlines():
            if len(ln) < 4:
                continue
            code = ln[:2]
            rel = ln[3:].strip()
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip()
            rel = rel.strip('"')
            if code == "??":
                status_map[rel] = "?"
                untracked.append(rel)
            else:
                st_ch = code.strip() or "M"
                status_map[rel] = st_ch[0]

    rc_head, _, _ = _run_git(["rev-parse", "--verify", "HEAD"], repo_root, timeout=4)
    if rc_head == 0:
        rc_d, diff_out, _ = _run_git(["diff", "--no-color", "-U3", "HEAD"], repo_root, timeout=10)
    else:
        rc_d, diff_out, _ = _run_git(["diff", "--no-color", "-U3"], repo_root, timeout=10)

    files, total_add, total_del = _parse_unified_diff(diff_out if rc_d == 0 else "", status_map=status_map)
    seen_paths = {f["path"] for f in files}

    # Include untracked text files as clean added hunks
    for rel in untracked[:30]:
        if rel in seen_paths:
            continue
        p = repo_root / rel
        if not p.is_file():
            continue
        try:
            sz = p.stat().st_size
            raw = p.read_bytes()[:65536]
        except OSError:
            continue
        if b"\x00" in raw[:2048]:
            files.append({"path": rel, "status": "?", "additions": 0, "deletions": 0, "binary": True, "hunks": []})
            continue
        text = raw.decode("utf-8", errors="replace")
        lines_list = text.splitlines()[:250]
        hunk_lines = [{"type": "add", "old_no": None, "new_no": i + 1, "text": ln} for i, ln in enumerate(lines_list)]
        files.append({
            "path": rel,
            "status": "?",
            "additions": len(lines_list),
            "deletions": 0,
            "hunks": [{"header": f"@@ -0,0 +1,{len(lines_list)} @@ 新建未跟踪文件" + ("（已截断）" if sz > 65536 else ""), "lines": hunk_lines}],
        })
        total_add += len(lines_list)

    return {
        "is_git": True,
        "repo_root": str(repo_root),
        "branch": branch,
        "base_ref": "HEAD",
        "target_ref": "WORKING_TREE",
        "total_files": len(files),
        "additions": total_add,
        "deletions": total_del,
        "files": files[:80],
    }


def restore_checkpoint(workspace_dir, run_id, ref_name):
    """Safely restore workspace files back to a hidden checkpoint ref (creating a pre_rollback backup first)."""
    ref = str(ref_name or "").strip()
    if not ref.startswith(f"{CHECKPOINT_REF_PREFIX}/"):
        raise ValueError("仅允许回滚到工作台管理的隐藏检查点")
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        raise ValueError("当前目录不是 Git 仓库")

    rc_ver, _, err_ver = _run_git(["rev-parse", "--verify", ref], repo_root, timeout=5)
    if rc_ver != 0:
        raise ValueError(f"找不到指定检查点：{err_ver.strip() or ref}")

    # 1. Auto-save a safety backup checkpoint before restoring
    backup = capture_checkpoint(str(repo_root), run_id, label="回滚前自动备份", kind="pre_rollback")

    # 2. List all files in target checkpoint tree
    rc_t, target_out, err_t = _run_git(["ls-tree", "-r", "--name-only", "-z", ref], repo_root, timeout=10)
    if rc_t != 0:
        raise RuntimeError(f"读取检查点文件清单失败：{err_t.strip()}")
    target_files = {p for p in target_out.split("\x00") if p}

    # 3. List all current non-ignored working tree files via isolated temp index
    fd, tmp_idx = tempfile.mkstemp(prefix="aiwb_rst_")
    os.close(fd)
    try:
        Path(tmp_idx).unlink(missing_ok=True)
        env_extra = {"GIT_INDEX_FILE": tmp_idx}
        _run_git(["add", "-A"], repo_root, env_extra=env_extra, timeout=12)
        rc_cur, cur_out, _ = _run_git(["ls-files", "-z"], repo_root, env_extra=env_extra, timeout=10)
        current_files = {p for p in cur_out.split("\x00") if p} if rc_cur == 0 else set()

        # Remove files created after the checkpoint (strictly inside repo_root, never .git)
        removed = 0
        for extra_rel in sorted(current_files - target_files):
            if extra_rel.startswith(".git/") or extra_rel == ".git":
                continue
            fp = (repo_root / extra_rel).resolve()
            if repo_root in fp.parents and fp.is_file():
                try:
                    fp.unlink()
                    removed += 1
                except OSError:
                    pass

        # Checkout target checkpoint tree into working directory using isolated temp index
        Path(tmp_idx).unlink(missing_ok=True)
        rc_rt, _, err_rt = _run_git(["read-tree", ref], repo_root, env_extra=env_extra, timeout=10)
        if rc_rt != 0:
            raise RuntimeError(f"加载检查点树失败：{err_rt.strip()}")
        rc_co, _, err_co = _run_git(["checkout-index", "-a", "-f"], repo_root, env_extra=env_extra, timeout=15)
        if rc_co != 0:
            raise RuntimeError(f"恢复检查点文件失败：{err_co.strip()}")

        return {
            "ok": True,
            "restored_ref": ref,
            "restored_files": len(target_files),
            "removed_files": removed,
            "backup": backup,
        }
    finally:
        Path(tmp_idx).unlink(missing_ok=True)


# ---- 项目级 Markdown 记忆与规则 (MEMORY.md) ----

def _normalize_dir_key(workspace_dir):
    ws = str(workspace_dir or "").strip()
    if not ws:
        return ""
    try:
        return str(Path(ws).resolve()).lower()
    except Exception:
        return ws.lower()


def _is_memory_enabled(storage, workspace_dir):
    key = _normalize_dir_key(workspace_dir)
    if not key or storage is None:
        return True
    disabled = storage.get_config("memory_disabled_dirs", [])
    if not isinstance(disabled, list):
        return True
    return key not in disabled


def read_project_memory(storage, workspace_dir):
    ws = str(workspace_dir or "").strip()
    if not ws or not Path(ws).is_dir():
        return {
            "workspace_dir": ws,
            "path": "",
            "exists": False,
            "content": "",
            "enabled": True,
            "tokens": 0,
            "template": MEMORY_TEMPLATE,
        }
    root = Path(ws).resolve()
    mem_path = root / "MEMORY.md"
    exists = mem_path.is_file()
    content = ""
    if exists:
        try:
            content = mem_path.read_text(encoding="utf-8", errors="replace")[:32000]
        except OSError:
            content = ""
    enabled = _is_memory_enabled(storage, str(root))
    return {
        "workspace_dir": str(root),
        "path": str(mem_path),
        "exists": exists,
        "content": content,
        "enabled": enabled,
        "tokens": _estimate_tokens(content) if enabled else 0,
        "raw_tokens": _estimate_tokens(content),
        "template": MEMORY_TEMPLATE,
    }


def save_project_memory(storage, workspace_dir, content=None, enabled=None):
    ws = str(workspace_dir or "").strip()
    if not ws or not Path(ws).is_dir():
        raise ValueError("当前工作区目录不存在，无法保存 MEMORY.md")
    root = Path(ws).resolve()
    mem_path = root / "MEMORY.md"

    if content is not None:
        text = str(content)
        if text.strip():
            mem_path.write_text(text[:32000], encoding="utf-8")
        elif mem_path.is_file():
            mem_path.write_text("", encoding="utf-8")

    if enabled is not None and storage is not None:
        key = _normalize_dir_key(str(root))
        disabled = storage.get_config("memory_disabled_dirs", [])
        if not isinstance(disabled, list):
            disabled = []
        if enabled:
            disabled = [d for d in disabled if d != key]
        elif key not in disabled:
            disabled.append(key)
        storage.set_config("memory_disabled_dirs", disabled)

    return read_project_memory(storage, str(root))


def get_project_memory_prompt(storage, workspace_dir):
    info = read_project_memory(storage, workspace_dir)
    if not info["enabled"] or not info["content"].strip():
        return ""
    return f"【项目记忆与规范 ({Path(info['path']).name})】\n{info['content'].strip()[:12000]}"
