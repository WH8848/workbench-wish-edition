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


# ---- Git Worktree 隔离分支管理 ----

WORKTREE_DIR_NAME = ".ai-workbench-worktrees"
WORKTREE_BRANCH_PREFIX = "workbench/"


def _git_author_env():
    return {
        "GIT_AUTHOR_NAME": "AI Workbench",
        "GIT_AUTHOR_EMAIL": "workbench@local",
        "GIT_COMMITTER_NAME": "AI Workbench",
        "GIT_COMMITTER_EMAIL": "workbench@local",
    }


def _safe_worktree_path(path_str):
    p = Path(str(path_str or "").strip()).resolve()
    return p if any(part == WORKTREE_DIR_NAME for part in p.parts) else None


def get_main_git_root(workspace_dir):
    """Resolve the primary Git repository root even when workspace_dir is inside a linked worktree."""
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        return None
    rc, common_out, _ = _run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], repo_root, timeout=5)
    if rc == 0 and common_out.strip():
        common_p = Path(common_out.strip()).resolve()
        if common_p.name.lower() == ".git" and common_p.parent.is_dir():
            return common_p.parent
    return repo_root


def list_git_worktrees(workspace_dir):
    repo_root = get_main_git_root(workspace_dir)
    if not repo_root:
        return []
    rc, out, _ = _run_git(["worktree", "list", "--porcelain"], repo_root, timeout=6)
    if rc != 0 or not out.strip():
        return []
    items = []
    cur = {}
    for raw in out.splitlines() + [""]:
        line = raw.strip()
        if not line:
            if cur.get("path"):
                p = Path(cur["path"]).resolve()
                cur["path"] = str(p)
                cur["is_main"] = p == repo_root.resolve()
                cur["is_workbench"] = _safe_worktree_path(p) is not None
                items.append(cur)
            cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[9:].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line[5:].strip()
        elif line.startswith("branch "):
            ref = line[7:].strip()
            cur["branch"] = ref.removeprefix("refs/heads/")
        elif line == "detached":
            cur["detached"] = True
    return items


def get_worktree_status(workspace_dir, worktree_meta=None):
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        return {
            "is_git": False,
            "active": False,
            "worktree": None,
            "worktrees": [],
        }
    main_root = get_main_git_root(workspace_dir) or repo_root
    _, cur_branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root, timeout=4)
    cur_branch = cur_branch.strip()
    wt_list = list_git_worktrees(str(main_root))

    meta = dict(worktree_meta) if isinstance(worktree_meta, dict) and worktree_meta.get("active") else None
    active_path = Path(meta["path"]).resolve() if (meta and meta.get("path")) else None
    if meta and active_path and not active_path.is_dir():
        meta = None

    if not meta and _safe_worktree_path(repo_root) is not None:
        _, main_branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], main_root, timeout=4)
        meta = {
            "active": True,
            "path": str(repo_root.resolve()),
            "branch": cur_branch,
            "base_repo": str(main_root.resolve()),
            "base_branch": main_branch.strip() or "main",
        }

    dirty_count = 0
    ahead_count = 0
    if meta and Path(meta["path"]).is_dir():
        rc_st, st_out, _ = _run_git(["status", "--porcelain=v1"], meta["path"], timeout=5)
        if rc_st == 0:
            dirty_count = len([ln for ln in st_out.splitlines() if ln.strip()])
        base_ref = meta.get("base_branch") or meta.get("base_head") or ""
        if base_ref:
            rc_ah, ah_out, _ = _run_git(["rev-list", "--count", f"{base_ref}..HEAD"], meta["path"], timeout=5)
            if rc_ah == 0 and ah_out.strip().isdigit():
                ahead_count = int(ah_out.strip())
        meta["dirty_count"] = dirty_count
        meta["ahead_count"] = ahead_count

    return {
        "is_git": True,
        "repo_root": str(repo_root.resolve()),
        "main_repo": str(main_root.resolve()),
        "current_branch": cur_branch,
        "active": bool(meta),
        "worktree": meta,
        "worktrees": wt_list,
    }


def create_run_worktree(workspace_dir, run_id, branch_name=None):
    """Create an isolated Git worktree and branch for a run without touching the main working directory."""
    main_root = get_main_git_root(workspace_dir)
    if not main_root:
        raise ValueError("当前工作区不是 Git 仓库，无法创建隔离分支")
    rc_head, head_out, err_head = _run_git(["rev-parse", "--verify", "HEAD"], main_root, timeout=5)
    if rc_head != 0 or not head_out.strip():
        raise ValueError(f"当前 Git 仓库尚无提交记录，无法创建隔离分支：{err_head.strip()}")
    base_head = head_out.strip()
    _, base_branch_out, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], main_root, timeout=4)
    base_branch = base_branch_out.strip() or "HEAD"

    safe_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(branch_name or "").strip()).strip("-.")
    branch = f"{WORKTREE_BRANCH_PREFIX}{safe_slug}" if safe_slug else f"{WORKTREE_BRANCH_PREFIX}run-{int(run_id)}"
    if not branch.startswith(WORKTREE_BRANCH_PREFIX):
        branch = f"{WORKTREE_BRANCH_PREFIX}{branch}"

    # Ensure unique branch name
    rc_chk, _, _ = _run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], main_root, timeout=4)
    if rc_chk == 0:
        branch = f"{branch}-{int(time.time()) % 100000}"

    wt_parent = main_root.parent / WORKTREE_DIR_NAME
    wt_parent.mkdir(parents=True, exist_ok=True)
    safe_repo = re.sub(r"[^a-zA-Z0-9._\u4e00-\u9fff-]+", "_", main_root.name).strip("_") or "repo"
    wt_dir = wt_parent / f"{safe_repo}-run-{int(run_id)}"
    if wt_dir.exists():
        wt_dir = wt_parent / f"{safe_repo}-run-{int(run_id)}-{int(time.time()) % 100000}"

    rc_add, _, err_add = _run_git(
        ["worktree", "add", "-b", branch, str(wt_dir), base_head],
        main_root,
        timeout=25,
    )
    if rc_add != 0:
        raise RuntimeError(f"创建 Git Worktree 失败：{err_add.strip() or '未知错误'}")

    from datetime import datetime, timezone
    return {
        "active": True,
        "run_id": int(run_id),
        "path": str(wt_dir.resolve()),
        "branch": branch,
        "base_repo": str(main_root.resolve()),
        "base_branch": base_branch,
        "base_head": base_head[:12],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def merge_run_worktree(worktree_meta, run_id=0, commit_message="", cleanup=True):
    """Commit pending worktree changes if any, safely merge back into the main repo, and optionally clean up."""
    if not isinstance(worktree_meta, dict) or not worktree_meta.get("path"):
        raise ValueError("当前会话未开启 Worktree 隔离分支")
    wt_path = _safe_worktree_path(worktree_meta["path"])
    if not wt_path or not wt_path.is_dir():
        raise ValueError("隔离 Worktree 目录不存在或不在受管目录内")
    branch = str(worktree_meta.get("branch") or "").strip()
    if not branch.startswith(WORKTREE_BRANCH_PREFIX):
        raise ValueError("仅允许合并工作台创建的隔离分支")
    base_repo = Path(str(worktree_meta.get("base_repo") or "")).resolve()
    if not base_repo.is_dir():
        base_repo = get_main_git_root(str(wt_path))
    if not base_repo or not base_repo.is_dir():
        raise ValueError("找不到关联的主仓库目录")

    # 1. Check main repo for uncommitted tracked changes to avoid destructive merge conflicts
    rc_mst, mst_out, _ = _run_git(["status", "--porcelain=v1", "--untracked-files=no"], base_repo, timeout=6)
    if rc_mst == 0 and mst_out.strip():
        raise ValueError("主仓库当前有未提交的修改，请先提交或暂存主仓库变更后再合并隔离分支")

    # 2. Auto-commit pending changes inside the isolated worktree
    auto_committed = False
    rc_wst, wst_out, _ = _run_git(["status", "--porcelain=v1"], wt_path, timeout=6)
    if rc_wst == 0 and wst_out.strip():
        rc_add, _, err_add = _run_git(["add", "-A"], wt_path, timeout=15)
        if rc_add != 0:
            raise RuntimeError(f"暂存隔离分支变更失败：{err_add.strip()}")
        msg = str(commit_message or "").strip() or f"AI Workbench worktree changes (run #{run_id or worktree_meta.get('run_id', '')})"
        rc_cm, _, err_cm = _run_git(["commit", "-m", msg], wt_path, env_extra=_git_author_env(), timeout=15)
        if rc_cm != 0:
            raise RuntimeError(f"提交隔离分支变更失败：{err_cm.strip()}")
        auto_committed = True

    # 3. Check whether there are actually commits ahead of main HEAD
    rc_cnt, cnt_out, _ = _run_git(["rev-list", "--count", f"HEAD..{branch}"], base_repo, timeout=6)
    commits_ahead = int(cnt_out.strip()) if (rc_cnt == 0 and cnt_out.strip().isdigit()) else 0
    if commits_ahead == 0:
        cleaned = False
        if cleanup:
            remove_run_worktree(worktree_meta, delete_branch=True, force=True)
            cleaned = True
        return {
            "ok": True,
            "merged": False,
            "commits_merged": 0,
            "auto_committed": auto_committed,
            "cleaned_up": cleaned,
            "base_repo": str(base_repo),
            "message": "隔离分支暂无新改动" + ("，已自动清理隔离目录" if cleaned else ""),
        }

    # 4. Save hidden safety checkpoint in main repo before merging
    backup = capture_checkpoint(str(base_repo), int(run_id or worktree_meta.get("run_id") or 0), label=f"合并 {branch} 前备份", kind="pre_merge")

    # 5. Perform merge in main repo
    merge_msg = str(commit_message or "").strip() or f"Merge {branch} into main workspace"
    rc_m, m_out, m_err = _run_git(
        ["merge", "--no-ff", branch, "-m", merge_msg],
        base_repo,
        env_extra=_git_author_env(),
        timeout=25,
    )
    if rc_m != 0:
        # Abort conflicted merge immediately so main repo stays untouched
        _run_git(["merge", "--abort"], base_repo, timeout=8)
        detail = (m_err or m_out or "存在代码冲突").strip()[:300]
        raise RuntimeError(f"合并发生冲突，已自动中止并保持主仓库完好（隔离分支仍保留）：{detail}")

    _, new_head, _ = _run_git(["rev-parse", "--short", "HEAD"], base_repo, timeout=4)
    cleaned = False
    if cleanup:
        remove_run_worktree(worktree_meta, delete_branch=True, force=True)
        cleaned = True

    return {
        "ok": True,
        "merged": True,
        "commits_merged": commits_ahead,
        "auto_committed": auto_committed,
        "cleaned_up": cleaned,
        "merge_commit": new_head.strip(),
        "base_repo": str(base_repo),
        "branch": branch,
        "backup": backup,
    }


def remove_run_worktree(worktree_meta, delete_branch=True, force=True):
    """Safely remove a workbench-managed Git worktree directory and optionally its temporary branch."""
    if not isinstance(worktree_meta, dict) or not worktree_meta.get("path"):
        raise ValueError("缺少 Worktree 路径信息")
    wt_path = _safe_worktree_path(worktree_meta["path"])
    if not wt_path:
        raise ValueError("安全拦截：拒绝删除非工作台托管的目录")
    base_repo = Path(str(worktree_meta.get("base_repo") or "")).resolve()
    if not base_repo.is_dir() and wt_path.is_dir():
        base_repo = get_main_git_root(str(wt_path))

    if base_repo and base_repo.is_dir():
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(wt_path))
        rc_rm, _, err_rm = _run_git(args, base_repo, timeout=15)
        if rc_rm != 0 and wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)
        _run_git(["worktree", "prune"], base_repo, timeout=8)
    elif wt_path.exists():
        shutil.rmtree(wt_path, ignore_errors=True)

    # Clean up empty .ai-workbench-worktrees container folder if nothing left
    try:
        if wt_path.parent.name == WORKTREE_DIR_NAME and wt_path.parent.is_dir() and not any(wt_path.parent.iterdir()):
            wt_path.parent.rmdir()
    except OSError:
        pass

    branch = str(worktree_meta.get("branch") or "").strip()
    branch_deleted = False
    if delete_branch and branch.startswith(WORKTREE_BRANCH_PREFIX) and base_repo and base_repo.is_dir():
        rc_br, _, _ = _run_git(["branch", "-D" if force else "-d", branch], base_repo, timeout=6)
        branch_deleted = rc_br == 0

    return {
        "ok": True,
        "removed_path": str(wt_path),
        "branch_deleted": branch_deleted,
        "base_repo": str(base_repo) if base_repo else "",
    }


# ---- Git 快捷起草 Commit Message 与一键提交 ----

def draft_commit_message(workspace_dir):
    """Build a concise draft commit message from current working-tree Git changes."""
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        raise ValueError("当前目录不是 Git 仓库")
    rc_st, st_out, _ = _run_git(["status", "--porcelain=v1"], repo_root, timeout=6)
    lines = [ln for ln in (st_out or "").splitlines() if len(ln) >= 4]
    if not lines:
        return {"has_changes": False, "message": "", "files": [], "summary": "工作区干净，暂无待提交改动"}

    added, modified, deleted = [], [], []
    all_files = []
    for ln in lines:
        code = ln[:2]
        rel = ln[3:].strip().strip('"')
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip().strip('"')
        all_files.append(rel)
        if "?" in code or "A" in code:
            added.append(rel)
        elif "D" in code:
            deleted.append(rel)
        else:
            modified.append(rel)

    names = [Path(f).name for f in all_files[:3]]
    suffix = f" 等 {len(all_files)} 个文件" if len(all_files) > 3 else ""
    if added and not modified and not deleted:
        prefix = "feat"
        verb = "新增"
    elif deleted and not added and not modified:
        prefix = "chore"
        verb = "清理"
    elif any("test" in f.lower() for f in all_files) and len(all_files) <= 2:
        prefix = "test"
        verb = "补充测试"
    else:
        prefix = "chore"
        verb = "更新"
    draft = f"{prefix}: {verb} {', '.join(names)}{suffix}"
    _, stat_out, _ = _run_git(["diff", "--stat"], repo_root, timeout=6)
    return {
        "has_changes": True,
        "message": draft,
        "files": all_files[:40],
        "summary": (stat_out or "").strip()[:600],
    }


def commit_workspace_changes(workspace_dir, message, stage_all=True):
    """Stage and commit changes in the current Git workspace/worktree."""
    repo_root = get_git_root(workspace_dir)
    if not repo_root:
        raise ValueError("当前目录不是 Git 仓库")
    msg = str(message or "").strip()
    if not msg:
        raise ValueError("请填写提交说明（Commit Message）")
    if stage_all:
        rc_add, _, err_add = _run_git(["add", "-A"], repo_root, timeout=15)
        if rc_add != 0:
            raise RuntimeError(f"暂存变更失败：{err_add.strip()}")
    rc_st, st_out, _ = _run_git(["status", "--porcelain=v1"], repo_root, timeout=6)
    if rc_st == 0 and not (st_out or "").strip():
        raise ValueError("当前没有需要提交的变更")
    rc_cm, cm_out, cm_err = _run_git(["commit", "-m", msg], repo_root, timeout=15)
    if rc_cm != 0:
        # 若本机未配置 user.name/email，回退带工作台默认作者环境变量
        if "user.name" in cm_err or "user.email" in cm_err or "Author identity" in cm_err:
            rc_cm, cm_out, cm_err = _run_git(["commit", "-m", msg], repo_root, env_extra=_git_author_env(), timeout=15)
    if rc_cm != 0:
        raise RuntimeError(f"Git 提交失败：{(cm_err or cm_out).strip()[:280]}")
    _, sha_out, _ = _run_git(["rev-parse", "--short", "HEAD"], repo_root, timeout=4)
    _, br_out, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root, timeout=4)
    return {
        "ok": True,
        "commit": sha_out.strip(),
        "branch": br_out.strip(),
        "message": msg,
    }
