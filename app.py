import base64
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from observability import get_log_dir, get_logger
from process_guard import assign_process_to_job

_LOG = get_logger("http")

from checkpoints import (
    capture_checkpoint,
    commit_workspace_changes,
    create_run_worktree,
    draft_commit_message,
    get_workspace_diff,
    get_worktree_status,
    list_run_checkpoints,
    merge_run_worktree,
    read_project_memory,
    remove_run_worktree,
    restore_checkpoint,
    save_project_memory,
)
from engine import SKIP_WORKSPACE_DIRS, TaskEngine
from extensions import (
    delete_workbench_skill,
    is_allowed_extension_path,
    list_extensions,
    save_workbench_skill,
    toggle_external_extension,
    toggle_workbench_skill,
)
from providers import (
    CodexCLIProvider,
    DshCLIProvider,
    GeminiCLIProvider,
    GenericAcpProvider,
    HTTPProvider,
    PROVIDER_CAPABILITIES,
    PROVIDER_PRESETS,
    ProviderError,
    get_cli_status,
    get_model_catalog,
    get_provider_capabilities,
    get_quota_summary,
    launch_cli_login,
)
from storage import Storage
from workspace_tools import is_safe_readonly_command, normalize_permission_mode


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
UPLOADS_DIR = ROOT / "uploads"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".json", ".csv", ".tsv", ".py", ".js", ".mjs", ".cjs",
    ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss", ".less", ".xml", ".svg",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".log", ".sql",
    ".sh", ".bat", ".cmd", ".ps1", ".c", ".h", ".cpp", ".hpp", ".cs", ".java",
    ".go", ".rs", ".rb", ".php", ".vue", ".svelte", ".lua", ".r", ".kt", ".swift",
}


def _safe_filename(name):
    raw = Path(str(name or "file")).name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip(" .")
    return (cleaned or "file")[:120]


def _extract_attachment_text(path_obj, mime=""):
    ext = path_obj.suffix.lower()
    if ext == ".docx":
        try:
            with zipfile.ZipFile(path_obj, "r") as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            paras = []
            for p in root.iter():
                if p.tag.endswith("}p"):
                    txt = "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t"))
                    if txt.strip():
                        paras.append(txt)
            return "\n".join(paras)[:60000]
        except Exception:
            return ""
    if ext in TEXT_EXTS or str(mime or "").startswith("text/"):
        if path_obj.stat().st_size > 1_500_000:
            return ""
        raw = path_obj.read_bytes()
        for enc in ("utf-8", "utf-8-sig", "gb18030"):
            try:
                return raw.decode(enc)[:60000]
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")[:60000]
    return ""


def _save_upload(name="", mime="", data_b64=None, local_path=None):
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    max_bytes = 15 * 1024 * 1024
    if local_path:
        src = Path(str(local_path).strip())
        if not src.is_file():
            raise ValueError(f"文件不存在：{src}")
        size = src.stat().st_size
        if size > max_bytes:
            raise ValueError(f"文件过大（上限 15MB）：{src.name}")
        orig_name = _safe_filename(name or src.name)
        guessed_mime = mime or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        uid = f"{stamp}_{secrets.token_hex(4)}_{orig_name}"
        dest = UPLOADS_DIR / uid
        shutil.copy2(src, dest)
    else:
        if not data_b64:
            raise ValueError("缺少文件内容")
        b64 = str(data_b64)
        if "," in b64 and b64.startswith("data:"):
            head, b64 = b64.split(",", 1)
            if not mime and ";" in head:
                mime = head[5:].split(";", 1)[0]
        raw = base64.b64decode(b64, validate=False)
        if len(raw) > max_bytes:
            raise ValueError("文件过大（上限 15MB）")
        orig_name = _safe_filename(name)
        guessed_mime = mime or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
        if "." not in orig_name:
            ext = mimetypes.guess_extension(guessed_mime) or (".png" if guessed_mime.startswith("image/") else ".bin")
            if ext == ".jpe":
                ext = ".jpg"
            orig_name = f"{orig_name}{ext}"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        uid = f"{stamp}_{secrets.token_hex(4)}_{orig_name}"
        dest = UPLOADS_DIR / uid
        dest.write_bytes(raw)
        size = len(raw)

    ext = dest.suffix.lower()
    is_img = ext in IMAGE_EXTS or str(guessed_mime).startswith("image/")
    text_excerpt = "" if is_img else _extract_attachment_text(dest, guessed_mime)
    return {
        "id": uid,
        "name": orig_name,
        "kind": "image" if is_img else "file",
        "mime": guessed_mime,
        "size": size,
        "url": f"/uploads/{uid}",
        "path": str(dest.resolve()),
        "has_text": bool(text_excerpt),
    }


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def _safe_resolve_inside(root_dir, rel_path=""):
    root = Path(root_dir).resolve()
    rel = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    target = (root / rel).resolve() if rel else root
    if target != root and root not in target.parents:
        raise ValueError("无权访问工作区之外的路径")
    return root, target


def _decode_process_bytes(raw):
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _pick_folder_dialog(initial_dir=""):
    code = (
        "import json, sys, tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
        "p = filedialog.askdirectory(title='选择项目工作区文件夹', initialdir=sys.argv[1] or None); "
        "print(json.dumps(p or '', ensure_ascii=True)); r.destroy()"
    )
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [sys.executable, "-c", code, str(initial_dir or "")],
        capture_output=True,
        env=env,
        timeout=120,
        creationflags=flags,
    )
    raw_out = _decode_process_bytes(proc.stdout).strip()
    if not raw_out:
        return ""
    try:
        chosen = json.loads(raw_out)
    except Exception:
        chosen = raw_out
    chosen = str(chosen or "").strip()
    return os.path.normpath(chosen) if chosen else ""


def _save_text_as_dialog(content, default_name="note.txt", initial_dir=""):
    code = (
        "import json, sys, tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
        "p = filedialog.asksaveasfilename("
        "title='另存为文本文件', "
        "initialfile=sys.argv[1] or 'note.txt', "
        "initialdir=sys.argv[2] or None, "
        "defaultextension='.txt', "
        "filetypes=[('文本文件', '*.txt'), ('Markdown 文档', '*.md'), ('所有文件', '*.*')]"
        "); "
        "print(json.dumps(p or '', ensure_ascii=True)); r.destroy()"
    )
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [sys.executable, "-c", code, str(default_name or "note.txt"), str(initial_dir or "")],
        capture_output=True,
        env=env,
        timeout=120,
        creationflags=flags,
    )
    raw_out = _decode_process_bytes(proc.stdout).strip()
    if not raw_out:
        return {"saved": False, "path": ""}
    try:
        chosen = json.loads(raw_out)
    except Exception:
        chosen = raw_out
    chosen = str(chosen or "").strip()
    if not chosen:
        return {"saved": False, "path": ""}
    dest = Path(os.path.normpath(chosen))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(str(content or ""), encoding="utf-8")
    return {"saved": True, "path": str(dest)}


def _pick_save_db_dialog(default_name="workbench-backup.db", initial_dir=""):
    code = (
        "import json, sys, tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
        "p = filedialog.asksaveasfilename("
        "title='导出本地数据库热备份', "
        "initialfile=sys.argv[1] or 'workbench-backup.db', "
        "initialdir=sys.argv[2] or None, "
        "defaultextension='.db', "
        "filetypes=[('SQLite 数据库', '*.db'), ('所有文件', '*.*')]"
        "); "
        "print(json.dumps(p or '', ensure_ascii=True)); r.destroy()"
    )
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [sys.executable, "-c", code, str(default_name or "workbench-backup.db"), str(initial_dir or "")],
        capture_output=True,
        env=env,
        timeout=120,
        creationflags=flags,
    )
    raw_out = _decode_process_bytes(proc.stdout).strip()
    if not raw_out:
        return ""
    try:
        chosen = json.loads(raw_out)
    except Exception:
        chosen = raw_out
    chosen = str(chosen or "").strip()
    return os.path.normpath(chosen) if chosen else ""


def _inspect_windows_clipboard():
    """Inspect Windows clipboard for text, file drop list (CF_HDROP), or bitmap/PNG image."""
    res = {"has_text": False, "has_files": False, "has_image": False, "text": "", "files": []}
    if os.name != "nt":
        return res
    import ctypes
    from ctypes import wintypes

    CF_BITMAP = 2
    CF_DIB = 8
    CF_UNICODETEXT = 13
    CF_HDROP = 15
    CF_DIBV5 = 17

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    shell32 = ctypes.windll.shell32
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    png_fmt = user32.RegisterClipboardFormatW("PNG")

    if not user32.OpenClipboard(0):
        return res
    try:
        if user32.IsClipboardFormatAvailable(CF_HDROP):
            hdrop = user32.GetClipboardData(CF_HDROP)
            if hdrop:
                count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                files = []
                for i in range(min(count, 12)):
                    length = shell32.DragQueryFileW(hdrop, i, None, 0)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                        p = Path(buf.value)
                        if p.is_file():
                            files.append(str(p))
                if files:
                    res["has_files"] = True
                    res["files"] = files

        if (
            user32.IsClipboardFormatAvailable(CF_DIB)
            or user32.IsClipboardFormatAvailable(CF_DIBV5)
            or user32.IsClipboardFormatAvailable(CF_BITMAP)
            or (png_fmt and user32.IsClipboardFormatAvailable(png_fmt))
        ):
            res["has_image"] = True

        if user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if handle:
                ptr = kernel32.GlobalLock(handle)
                if ptr:
                    try:
                        txt = str(ctypes.wstring_at(ptr) or "")
                        if txt:
                            res["has_text"] = True
                            res["text"] = txt[:200000]
                    finally:
                        kernel32.GlobalUnlock(handle)
    except Exception:
        pass
    finally:
        user32.CloseClipboard()
    return res


def _save_clipboard_image_upload():
    """Export current Windows clipboard image to a temporary PNG and register it via _save_upload."""
    if os.name != "nt":
        raise ValueError("当前系统不支持后端直接读取剪贴板图片")
    import tempfile
    fd, tmp_png = tempfile.mkstemp(prefix="aiwb_clip_", suffix=".png")
    os.close(fd)
    tmp_path = Path(tmp_png)
    tmp_path.unlink(missing_ok=True)
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        "$img = [System.Windows.Forms.Clipboard]::GetImage(); "
        "if ($null -eq $img) { exit 2 }; "
        f"$img.Save('{str(tmp_path).replace(chr(39), chr(39)*2)}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$img.Dispose();"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            timeout=10,
            creationflags=flags,
        )
        if proc.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size == 0:
            raise ValueError("剪贴板中未检测到可粘贴的图片")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return _save_upload(name=f"clipboard_{stamp}.png", mime="image/png", local_path=str(tmp_path))
    finally:
        tmp_path.unlink(missing_ok=True)


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = "AIWorkbench/2.2"

    def _send(self, status, payload, content_type="application/json; charset=utf-8", extra_headers=None):
        body = payload if isinstance(payload, bytes) else _json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _is_local_host_header(self, host_val):
        raw = str(host_val or "").strip().lower()
        if not raw:
            return True
        if raw.startswith("["):
            host_only = raw.split("]", 1)[0] + "]"
        else:
            host_only = raw.split(":", 1)[0]
        return host_only in ("127.0.0.1", "localhost", "[::1]")

    def _check_security(self, *, require_token=False):
        if not self._is_local_host_header(self.headers.get("Host")):
            _LOG.warning("Rejected non-local Host header: %s %s", self.headers.get("Host"), self.path)
            self._send(403, {"error": "禁止非本机 Host 访问"})
            return False

        origin = str(self.headers.get("Origin") or "").strip()
        if origin:
            parsed_orig = urlparse(origin)
            orig_host = (parsed_orig.hostname or "").lower()
            expected_port = self.server.server_address[1]
            if orig_host not in ("127.0.0.1", "localhost", "::1") or (parsed_orig.port and parsed_orig.port != expected_port):
                _LOG.warning("Rejected cross-origin request: origin=%s path=%s", origin, self.path)
                self._send(403, {"error": "禁止跨源请求本地工作台 API"})
                return False

        if require_token:
            expected = getattr(self.server, "auth_token", "")
            if expected:
                supplied = str(self.headers.get("X-Workbench-Token") or "").strip()
                if not supplied:
                    raw_cookie = self.headers.get("Cookie") or ""
                    if raw_cookie:
                        try:
                            c = SimpleCookie()
                            c.load(raw_cookie)
                            if "wb_session" in c:
                                supplied = c["wb_session"].value
                        except Exception:
                            supplied = ""
                if not supplied or not secrets.compare_digest(supplied, expected):
                    _LOG.warning("Rejected unauthorized write request: %s %s", self.command, self.path)
                    self._send(403, {"error": "缺少或无效的本地会话令牌，请刷新工作台页面后重试"})
                    return False
        return True

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 25 * 1024 * 1024:
            raise ValueError("请求体过大（单次上传上限 15MB）")
        raw = self.rfile.read(length) if length > 0 else b""
        return json.loads(raw.decode("utf-8") or "{}")

    @property
    def engine(self):
        return self.server.engine

    def do_GET(self):
        if not self._check_security(require_token=False):
            return
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        try:
            if path == "/api/health":
                return self._send(200, {"ok": True, "service": "ai-workbench"})
            if path == "/api/system/clipboard-info":
                return self._send(200, _inspect_windows_clipboard())
            if path == "/api/events":
                return self._handle_sse_events()
            if path == "/api/runs":
                inc_arch = qs.get("include_archived", ["0"])[0] == "1"
                runs = [self.engine.enrich_run(r) for r in self.engine.storage.list_runs(include_archived=inc_arch)]
                return self._send(200, {"runs": runs, "notices": self.engine.list_notices()})
            if path.startswith("/api/runs/"):
                bits = path.strip("/").split("/")
                if len(bits) == 4 and bits[3] == "messages":
                    run_id = int(bits[2])
                    after = int(qs.get("after", [0])[0])
                    return self._send(200, self.engine.storage.get_messages(run_id, after))
                if len(bits) == 4 and bits[3] == "worktree":
                    run_id = int(bits[2])
                    run = self.engine.storage.get_run(run_id)
                    if not run:
                        return self._send(404, {"error": "任务不存在"})
                    st = get_worktree_status(run.get("workspace_dir") or "", run.get("worktree"))
                    return self._send(200, st)
                if len(bits) == 3:
                    run = self.engine.enrich_run(self.engine.storage.get_run(int(bits[2])))
                    if not run:
                        return self._send(404, {"error": "任务不存在"})
                    return self._send(200, run)
            if path == "/api/projects":
                return self._send(200, {"projects": self.engine.storage.list_projects()})
            if path.startswith("/api/projects/"):
                bits = path.strip("/").split("/")
                project_id = int(bits[2])
                proj = self.engine.storage.get_project(project_id)
                if not proj:
                    return self._send(404, {"error": "项目不存在"})
                if len(bits) == 3:
                    return self._send(200, proj)
                if len(bits) == 4 and bits[3] == "files":
                    subpath = qs.get("subpath", [""])[0]
                    return self._handle_list_files(proj["path"], subpath)
                if len(bits) == 4 and bits[3] == "file-content":
                    rel = qs.get("path", [""])[0]
                    return self._handle_read_file(proj["path"], rel, project_id=project_id)
                if len(bits) == 4 and bits[3] == "file-raw":
                    rel = qs.get("path", [""])[0]
                    return self._handle_raw_file(proj["path"], rel)
            if path == "/api/workspace/files":
                ws = qs.get("dir", [""])[0]
                subpath = qs.get("subpath", [""])[0]
                return self._handle_list_files(ws or str(ROOT), subpath)
            if path == "/api/workspace/file-content":
                ws = qs.get("dir", [""])[0]
                rel = qs.get("path", [""])[0]
                return self._handle_read_file(ws or str(ROOT), rel)
            if path == "/api/workspace/file-raw":
                ws = qs.get("dir", [""])[0]
                rel = qs.get("path", [""])[0]
                return self._handle_raw_file(ws or str(ROOT), rel)
            if path == "/api/workspace/diff":
                ws = qs.get("dir", [""])[0] or str(ROOT)
                run_id_raw = qs.get("run_id", [""])[0]
                base_ref = qs.get("base", [""])[0] or None
                target_ref = qs.get("target", [""])[0] or None
                diff_data = get_workspace_diff(ws, base_ref=base_ref, target_ref=target_ref)
                cps = list_run_checkpoints(ws, int(run_id_raw)) if run_id_raw and run_id_raw.isdigit() else []
                wt_meta = None
                if run_id_raw and run_id_raw.isdigit():
                    r_obj = self.engine.storage.get_run(int(run_id_raw))
                    wt_meta = r_obj.get("worktree") if r_obj else None
                wt_status = get_worktree_status(ws, wt_meta)
                return self._send(200, {"diff": diff_data, "checkpoints": cps, "worktree": wt_status})
            if path == "/api/workspace/memory":
                ws = qs.get("dir", [""])[0] or str(ROOT)
                return self._send(200, read_project_memory(self.engine.storage, ws))
            if path == "/api/search":
                q = qs.get("q", [""])[0]
                ws = qs.get("dir", [""])[0] or str(ROOT)
                res = self.engine.storage.search_all(q, limit=18)
                res["files"] = self._search_workspace_files(ws, q, limit=18)
                return self._send(200, res)
            if path == "/api/providers":
                provs = self.engine.storage.list_providers(include_secrets=False)
                for p in provs:
                    k = p.get("kind") or (p.get("preset") if p.get("preset") in ("codex_cli", "gemini_cli", "dsh_cli") else "http")
                    p["capabilities"] = get_provider_capabilities(
                        k,
                        model=p.get("default_model", ""),
                        provider_name=p.get("name", ""),
                        base_url=p.get("base_url", ""),
                    )
                return self._send(200, {
                    "providers": provs,
                    "presets": PROVIDER_PRESETS,
                    "capabilities": PROVIDER_CAPABILITIES,
                })
            if path == "/api/cli/status":
                return self._send(200, {"cli": get_cli_status()})
            if path == "/api/extensions":
                ws = qs.get("dir", [""])[0] or ""
                return self._send(200, list_extensions(self.engine.storage, workspace_dir=ws))
            if path == "/api/models":
                return self._send(200, {"sections": get_model_catalog(self.engine.storage)})
            if path == "/api/quotas":
                refresh = qs.get("refresh", ["0"])[0] == "1"
                return self._send(200, {"quotas": get_quota_summary(self.engine.storage, force_refresh=refresh)})
            if path == "/api/usage":
                return self._send(200, {"usage": self.engine.storage.usage_summary()})
            if path == "/api/system/db/stats":
                return self._send(200, self.engine.storage.get_db_stats())
            if path == "/api/config":
                return self._send(200, {
                    "default_members": self.engine.default_members(),
                    "default_workspace": str(ROOT),
                    "ui_prefs": self.engine.storage.get_config("ui_prefs", {}),
                })
            if path == "/" or path == "/index.html":
                return self._serve_static("index.html")
            if path.startswith("/static/"):
                return self._serve_static(path.removeprefix("/static/"))
            if path.startswith("/uploads/"):
                return self._serve_upload(unquote(path.removeprefix("/uploads/")))
            return self._send(404, {"error": "not found"})
        except ValueError as exc:
            return self._send(400, {"error": str(exc)})
        except TypeError:
            return self._send(400, {"error": "invalid request"})
        except Exception as exc:
            _LOG.exception("Unhandled GET error on %s", self.path)
            return self._send(500, {"error": str(exc)})

    def do_POST(self):
        if not self._check_security(require_token=True):
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            data = self._read_json()
            if path == "/api/runs":
                run_id = self.engine.create_run(data)
                return self._send(201, {"id": run_id})
            if path.startswith("/api/runs/"):
                bits = path.strip("/").split("/")
                run_id = int(bits[2])
                if len(bits) == 4 and bits[3] == "messages":
                    continue_run = bool(data.get("continue_run", True))
                    interrupt = bool(data.get("interrupt", False))
                    steer = bool(data.get("steer", False))
                    attachments = data.get("attachments") if isinstance(data.get("attachments"), list) else []
                    result = self.engine.add_user_message(
                        run_id,
                        str(data.get("content", "")),
                        continue_run=continue_run,
                        attachments=attachments,
                        interrupt=interrupt,
                        steer=steer,
                    )
                    return self._send(200, result)
                if len(bits) == 4 and bits[3] == "actions":
                    result = self.engine.action(run_id, data.get("action"), reason=data.get("reason"))
                    return self._send(200, result)
                if len(bits) == 4 and bits[3] == "compact":
                    keep_recent = data.get("keep_recent", 6)
                    result = self.engine.compact_run(run_id, keep_recent=keep_recent, auto=False)
                    return self._send(200, result)
                if len(bits) == 4 and bits[3] == "members":
                    members = data.get("members")
                    if not isinstance(members, list) or not members:
                        raise ValueError("成员列表不能为空")
                    ws = data.get("workspace_dir")
                    result = self.engine.update_members(run_id, members, workspace_dir=ws)
                    return self._send(200, result)
                if len(bits) == 4 and bits[3] == "update":
                    run = self.engine.storage.get_run(run_id)
                    if not run:
                        raise KeyError(run_id)
                    patch = dict(data) if isinstance(data, dict) else {}
                    if "project_id" in patch:
                        raw_pid = patch["project_id"]
                        if raw_pid is not None and str(raw_pid).strip() != "":
                            proj = self.engine.storage.get_project(int(raw_pid))
                            if proj and "workspace_dir" not in patch:
                                patch["workspace_dir"] = proj.get("path", "")
                        else:
                            patch["project_id"] = None
                    meta_only = set(patch.keys()).issubset({"pinned", "unread", "section", "archived"})
                    if meta_only:
                        patch["_touch_updated"] = False
                    updated = self.engine.storage.update_run(run_id, **patch)
                    self.engine._emit_run_updated(run_id, "update")
                    return self._send(200, self.engine.enrich_run(updated))
                if len(bits) == 4 and bits[3] == "branch":
                    run = self.engine.storage.get_run(run_id)
                    if not run:
                        raise KeyError(run_id)
                    bmode = str(data.get("mode") or "full").strip().lower()
                    if bmode not in ("full", "summary"):
                        bmode = "full"
                    new_id = self.engine.storage.branch_run(
                        run_id,
                        branch_mode=bmode,
                        title=data.get("title"),
                    )
                    if not new_id:
                        raise KeyError(run_id)
                    self.engine._emit_run_updated(new_id, "branch")
                    created_run = self.engine.enrich_run(self.engine.storage.get_run(new_id))
                    return self._send(201, {"id": new_id, "run": created_run})
                if len(bits) == 4 and bits[3] == "open-workspace":
                    run = self.engine.storage.get_run(run_id)
                    if not run:
                        raise KeyError(run_id)
                    target = Path(run.get("workspace_dir") or ROOT)
                    if not target.exists():
                        return self._send(400, {"error": f"目录不存在：{target}"})
                    if hasattr(os, "startfile"):
                        os.startfile(str(target))
                    return self._send(200, {"ok": True, "path": str(target)})
                if len(bits) == 5 and bits[3] == "worktree":
                    run = self.engine.storage.get_run(run_id)
                    if not run:
                        raise KeyError(run_id)
                    wt_action = bits[4]
                    if wt_action == "create":
                        if run.get("worktree") and run["worktree"].get("active") and Path(run["worktree"].get("path", "")).is_dir():
                            return self._send(200, {"ok": True, "worktree": run["worktree"], "run": self.engine.enrich_run(run)})
                        old_ws = run.get("workspace_dir") or ""
                        wt_meta = create_run_worktree(old_ws, run_id, branch_name=data.get("branch"))
                        self.engine.invalidate_cli_sessions(run_id, old_ws)
                        updated = self.engine.storage.update_run(
                            run_id,
                            workspace_dir=wt_meta["path"],
                            worktree_json=json.dumps(wt_meta, ensure_ascii=False),
                        )
                        self.engine._emit_run_updated(run_id, "worktree_create")
                        self.engine.events.publish("workspace_changed", {"run_id": run_id, "workspace_dir": wt_meta["path"]})
                        return self._send(200, {"ok": True, "worktree": wt_meta, "run": self.engine.enrich_run(updated)})
                    if wt_action == "merge":
                        wt_meta = run.get("worktree")
                        if not wt_meta:
                            raise ValueError("当前会话未开启隔离 Worktree")
                        cleanup = bool(data.get("cleanup", True))
                        res = merge_run_worktree(
                            wt_meta,
                            run_id=run_id,
                            commit_message=data.get("commit_message", ""),
                            cleanup=cleanup,
                        )
                        if res.get("cleaned_up"):
                            self.engine.invalidate_cli_sessions(run_id, wt_meta.get("path", ""))
                            updated = self.engine.storage.update_run(
                                run_id,
                                workspace_dir=res.get("base_repo") or wt_meta.get("base_repo") or run.get("workspace_dir", ""),
                                worktree_json="",
                            )
                        else:
                            updated = self.engine.storage.get_run(run_id)
                        self.engine._emit_run_updated(run_id, "worktree_merge")
                        self.engine.events.publish("workspace_changed", {"run_id": run_id, "workspace_dir": updated.get("workspace_dir", "")})
                        return self._send(200, {"ok": True, "result": res, "run": self.engine.enrich_run(updated)})
                    if wt_action == "remove":
                        wt_meta = run.get("worktree")
                        if not wt_meta:
                            raise ValueError("当前会话未开启隔离 Worktree")
                        delete_branch = bool(data.get("delete_branch", True))
                        res = remove_run_worktree(wt_meta, delete_branch=delete_branch, force=True)
                        self.engine.invalidate_cli_sessions(run_id, wt_meta.get("path", ""))
                        updated = self.engine.storage.update_run(
                            run_id,
                            workspace_dir=res.get("base_repo") or wt_meta.get("base_repo") or run.get("workspace_dir", ""),
                            worktree_json="",
                        )
                        self.engine._emit_run_updated(run_id, "worktree_remove")
                        self.engine.events.publish("workspace_changed", {"run_id": run_id, "workspace_dir": updated.get("workspace_dir", "")})
                        return self._send(200, {"ok": True, "result": res, "run": self.engine.enrich_run(updated)})
            if path == "/api/projects":
                target_path = str(data.get("path", "")).strip()
                if not target_path:
                    raise ValueError("请选择或填写工作区路径")
                p_obj = Path(target_path)
                if data.get("create_dir") and not p_obj.exists():
                    p_obj.mkdir(parents=True, exist_ok=True)
                if not p_obj.is_dir():
                    raise ValueError(f"文件夹不存在：{target_path}（如需自动创建请勾选“若目录不存在则新建”）")
                name = str(data.get("name", "")).strip() or p_obj.name or target_path
                created = self.engine.storage.create_project(
                    name=name,
                    path=str(p_obj.resolve()),
                    section=str(data.get("section", "默认")),
                    pinned=bool(data.get("pinned", False)),
                )
                return self._send(201, {"project": created})
            if path.startswith("/api/projects/"):
                bits = path.strip("/").split("/")
                project_id = int(bits[2])
                proj = self.engine.storage.get_project(project_id)
                if not proj:
                    raise KeyError(project_id)
                if len(bits) == 3:
                    if "path" in data and str(data["path"]).strip():
                        p_obj = Path(str(data["path"]).strip())
                        if data.get("create_dir") and not p_obj.exists():
                            p_obj.mkdir(parents=True, exist_ok=True)
                        if not p_obj.is_dir():
                            raise ValueError(f"文件夹不存在：{p_obj}")
                        data["path"] = str(p_obj.resolve())
                    updated = self.engine.storage.update_project(project_id, **data)
                    return self._send(200, {"project": updated})
                if len(bits) == 4 and bits[3] == "open":
                    target = Path(proj["path"])
                    if not target.exists():
                        return self._send(400, {"error": f"目录不存在：{target}"})
                    if hasattr(os, "startfile"):
                        os.startfile(str(target))
                    return self._send(200, {"ok": True, "path": str(target)})
                if len(bits) == 4 and bits[3] == "archive-runs":
                    count = self.engine.storage.archive_project_runs(project_id)
                    return self._send(200, {"ok": True, "archived_count": count})
            if path == "/api/uploads":
                att = _save_upload(
                    name=data.get("name", ""),
                    mime=data.get("mime", ""),
                    data_b64=data.get("data_b64"),
                    local_path=data.get("local_path"),
                )
                return self._send(200, {"attachment": att})
            if path == "/api/system/pick-folder":
                chosen = _pick_folder_dialog(data.get("initial_dir") or str(ROOT))
                return self._send(200, {"path": chosen})
            if path == "/api/system/save-text-as":
                res = _save_text_as_dialog(
                    data.get("content", ""),
                    default_name=data.get("default_name", "note.txt"),
                    initial_dir=data.get("initial_dir", ""),
                )
                return self._send(200, res)
            if path == "/api/system/clipboard-save-image":
                att = _save_clipboard_image_upload()
                return self._send(200, {"attachment": att})
            if path == "/api/providers":
                saved = self.engine.storage.save_provider(data)
                return self._send(200, {"provider": saved})
            if path == "/api/providers/test":
                return self._handle_test_provider(data)
            if path == "/api/providers/enable-dsh":
                existing = next(
                    (
                        p for p in self.engine.storage.list_providers(include_secrets=False)
                        if p.get("kind") == "dsh_cli" or p.get("preset") == "dsh_cli"
                    ),
                    None,
                )
                if existing:
                    return self._send(200, {"provider": existing, "created": False})
                saved = self.engine.storage.save_provider({
                    "name": "DeepSeek Harness (dsh)",
                    "kind": "dsh_cli",
                    "preset": "dsh_cli",
                    "base_url": "cli://dsh_cli",
                    "default_model": "deepseek-flash",
                    "models": ["deepseek-flash", "deepseek-v4-pro"],
                })
                return self._send(200, {"provider": saved, "created": True})
            if path == "/api/extensions/skills":
                saved = save_workbench_skill(self.engine.storage, data)
                return self._send(200, {"skill": saved})
            if path == "/api/extensions/toggle":
                updated = toggle_external_extension(
                    self.engine.storage,
                    data.get("id"),
                    enabled=data.get("enabled") if "enabled" in data else None,
                )
                return self._send(200, {"extension": updated})
            if path.startswith("/api/extensions/skills/"):
                bits = path.strip("/").split("/")
                if len(bits) == 5 and bits[4] == "toggle":
                    updated = toggle_workbench_skill(
                        self.engine.storage,
                        bits[3],
                        enabled=data.get("enabled") if "enabled" in data else None,
                    )
                    return self._send(200, {"skill": updated})
            if path == "/api/extensions/open-path":
                target = is_allowed_extension_path(data.get("path"))
                if not target:
                    return self._send(400, {"error": "该路径不存在或不允许直接打开"})
                if hasattr(os, "startfile"):
                    os.startfile(str(target))
                return self._send(200, {"ok": True, "path": str(target)})
            if path == "/api/workspace/checkpoints/capture":
                ws = str(data.get("dir") or "").strip() or str(ROOT)
                rid = int(data.get("run_id") or 0)
                label = str(data.get("label") or "手动快照").strip()
                cp = capture_checkpoint(ws, rid, label=label, kind="manual")
                if not cp:
                    return self._send(400, {"error": "当前目录不是 Git 仓库，无法创建隐藏检查点"})
                return self._send(200, {"checkpoint": cp})
            if path == "/api/workspace/checkpoints/restore":
                ws = str(data.get("dir") or "").strip() or str(ROOT)
                rid = int(data.get("run_id") or 0)
                ref = str(data.get("ref") or "").strip()
                res = restore_checkpoint(ws, rid, ref)
                if rid > 0 and self.engine.storage.get_run(rid):
                    # 同步失效持久 CLI 线程，防止模型继续持有回滚前的旧文件记忆
                    self.engine.invalidate_cli_sessions(rid, ws)
                    short_ref = ref.rsplit("/", 1)[-1]
                    notice_txt = (
                        f"工作区文件已回滚至隐藏检查点 `{short_ref}`"
                        f"（恢复 {res.get('restored_files', 0)} 个文件、清理 {res.get('removed_files', 0)} 个新增文件，并已自动保存回滚前备份）。"
                        "模型上下文已同步刷新，后续操作将基于当前磁盘状态继续。"
                    )
                    self.engine.storage.add_message(
                        rid,
                        "system",
                        "系统提示",
                        notice_txt,
                        message_type="notice",
                        meta={"checkpoint_restored": ref},
                    )
                    self.engine._emit_run_updated(rid, "checkpoint_restore")
                self.engine.events.publish("workspace_changed", {"run_id": rid, "restored": ref})
                return self._send(200, res)
            if path == "/api/system/open-logs":
                log_dir = get_log_dir()
                if hasattr(os, "startfile"):
                    os.startfile(str(log_dir))
                return self._send(200, {"ok": True, "path": str(log_dir)})
            if path == "/api/system/open-path":
                raw_p = str(data.get("path") or "").strip()
                if not raw_p:
                    raise ValueError("缺少路径")
                target = Path(os.path.normpath(raw_p)).resolve()
                if not target.exists():
                    return self._send(404, {"error": f"路径不存在：{target}"})
                # 对可执行脚本/程序仅在资源管理器中选中定位，避免误直接执行
                dangerous_exts = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".scr", ".com"}
                if os.name == "nt":
                    if target.is_file() and target.suffix.lower() in dangerous_exts:
                        subprocess.Popen(["explorer.exe", f"/select,{target}"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    else:
                        os.startfile(str(target))
                return self._send(200, {"ok": True, "path": str(target)})
            if path == "/api/system/db/maintain":
                res = self.engine.storage.maintain_db(vacuum=bool(data.get("vacuum", True)))
                _LOG.info("SQLite maintenance completed: integrity=%s reclaimed=%s", res.get("integrity"), res.get("reclaimed_bytes"))
                return self._send(200, res)
            if path == "/api/system/db/backup":
                redact = bool(data.get("redact_secrets", False))
                dest_path = str(data.get("dest_path") or "").strip()
                if not dest_path and bool(data.get("choose_dialog", False)):
                    ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
                    def_name = f"workbench-backup-{ts_tag}{'-clean.db' if redact else '.db'}"
                    chosen = _pick_save_db_dialog(default_name=def_name, initial_dir=str(ROOT / "backups"))
                    if not chosen:
                        return self._send(200, {"ok": False, "cancelled": True, "path": ""})
                    dest_path = chosen
                res = self.engine.storage.backup_db(dest_path=dest_path or None, redact_secrets=redact)
                _LOG.info("SQLite hot backup exported to %s (%s bytes, redacted=%s)", res.get("path"), res.get("size_bytes"), redact)
                return self._send(200, res)
            if path == "/api/workspace/git/draft-commit":
                ws = str(data.get("dir") or "").strip() or str(ROOT)
                return self._send(200, draft_commit_message(ws))
            if path == "/api/workspace/git/commit":
                ws = str(data.get("dir") or "").strip() or str(ROOT)
                msg = str(data.get("message") or "").strip()
                res = commit_workspace_changes(ws, msg, stage_all=bool(data.get("stage_all", True)))
                self.engine.events.publish("workspace_changed", {"workspace_dir": ws, "committed": res.get("commit")})
                return self._send(200, res)
            if path == "/api/workspace/terminal/exec":
                ws = str(data.get("dir") or "").strip() or str(ROOT)
                cmd = str(data.get("command") or "").strip()
                return self._handle_terminal_exec(ws, cmd, timeout_sec=data.get("timeout", 30))
            if path == "/api/workspace/memory":
                ws = str(data.get("dir") or "").strip() or str(ROOT)
                content = data.get("content") if "content" in data else None
                enabled = bool(data.get("enabled")) if "enabled" in data else None
                mem = save_project_memory(self.engine.storage, ws, content=content, enabled=enabled)
                return self._send(200, mem)
            if path == "/api/cli/login":
                try:
                    res = launch_cli_login(str(data.get("kind", "")).strip())
                    return self._send(200, res)
                except ProviderError as exc:
                    return self._send(400, {"ok": False, "category": exc.category, "error": str(exc)})
            if path == "/api/config":
                resp = {}
                if "default_members" in data:
                    members = data.get("default_members")
                    if not isinstance(members, list) or not members:
                        raise ValueError("default_members 不能为空")
                    self.engine.storage.set_config("default_members", members)
                    resp["default_members"] = members
                if "ui_prefs" in data:
                    patch = data.get("ui_prefs")
                    if not isinstance(patch, dict):
                        raise ValueError("ui_prefs 必须是对象")
                    current = self.engine.storage.get_config("ui_prefs", {})
                    if not isinstance(current, dict):
                        current = {}
                    current.update(patch)
                    self.engine.storage.set_config("ui_prefs", current)
                    resp["ui_prefs"] = current
                if not resp:
                    raise ValueError("缺少要更新的配置项")
                return self._send(200, resp)
            return self._send(404, {"error": "not found"})
        except ValueError as exc:
            return self._send(400, {"error": str(exc)})
        except KeyError:
            return self._send(404, {"error": "未找到目标记录"})
        except Exception as exc:
            _LOG.exception("Unhandled GET error on %s", self.path)
            return self._send(500, {"error": str(exc)})

    def do_DELETE(self):
        if not self._check_security(require_token=True):
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            bits = path.strip("/").split("/")
            if len(bits) == 3 and bits[0] == "api" and bits[1] == "runs":
                rid = int(bits[2])
                old = self.engine.storage.get_run(rid)
                ok = self.engine.storage.delete_run(rid)
                if not ok:
                    return self._send(404, {"error": "任务不存在"})
                if old:
                    self.engine.invalidate_cli_sessions(rid, old.get("workspace_dir"))
                self.engine._emit_run_updated(rid, "deleted")
                return self._send(200, {"ok": True})
            if len(bits) == 3 and bits[0] == "api" and bits[1] == "projects":
                ok = self.engine.storage.delete_project(int(bits[2]))
                if not ok:
                    return self._send(404, {"error": "项目不存在"})
                return self._send(200, {"ok": True})
            if len(bits) == 3 and bits[0] == "api" and bits[1] == "providers":
                ok = self.engine.storage.delete_provider(int(bits[2]))
                if not ok:
                    return self._send(404, {"error": "模型配置不存在"})
                return self._send(200, {"ok": True})
            if len(bits) == 4 and bits[0] == "api" and bits[1] == "extensions" and bits[2] == "skills":
                ok = delete_workbench_skill(self.engine.storage, bits[3])
                if not ok:
                    return self._send(404, {"error": "技能不存在"})
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})
        except (ValueError, TypeError):
            return self._send(400, {"error": "invalid request"})
        except Exception as exc:
            _LOG.exception("Unhandled GET error on %s", self.path)
            return self._send(500, {"error": str(exc)})

    def _handle_sse_events(self):
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        def _format_event(ev_name, payload):
            return f"event: {ev_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")

        def _write_events(items):
            if not items:
                return
            # 合并同一瞬间积压的连续文本/思考增量，减少 JSON 序列化与 DOM 重绘开销
            merged = []
            for ev_name, payload in items:
                if (
                    ev_name == "stream_delta"
                    and isinstance(payload, dict)
                    and payload.get("kind") in ("content", "thinking")
                    and payload.get("delta")
                    and merged
                    and merged[-1][0] == "stream_delta"
                    and isinstance(merged[-1][1], dict)
                    and merged[-1][1].get("kind") == payload.get("kind")
                    and merged[-1][1].get("run_id") == payload.get("run_id")
                    and merged[-1][1].get("attempt_id") == payload.get("attempt_id")
                ):
                    prev = dict(merged[-1][1])
                    prev["delta"] = str(prev.get("delta") or "") + str(payload.get("delta") or "")
                    merged[-1] = (ev_name, prev)
                else:
                    merged.append((ev_name, payload))
            buf = b"".join(_format_event(n, p) for n, p in merged)
            self.wfile.write(buf)
            self.wfile.flush()

        sub_q = self.engine.events.subscribe()
        try:
            _write_events([("hello", {"active_streams": self.engine.get_stream_snapshot()})])
            while not self.engine.stop_event.is_set():
                try:
                    item = sub_q.get(timeout=15.0)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if item is None:
                    break
                batch = [item]
                stop_after = False
                for _ in range(128):
                    try:
                        nxt = sub_q.get_nowait()
                    except queue.Empty:
                        break
                    if nxt is None:
                        stop_after = True
                        break
                    batch.append(nxt)
                _write_events(batch)
                if stop_after:
                    break
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.engine.events.unsubscribe(sub_q)

    def _search_workspace_files(self, root_dir, query, limit=18):
        q = str(query or "").strip().lower()
        root = Path(str(root_dir or "")).resolve()
        if not root.is_dir():
            return []
        matches = []
        scanned = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_WORKSPACE_DIRS]
            for fn in sorted(filenames):
                if fn.startswith("~$"):
                    continue
                scanned += 1
                p = Path(dirpath) / fn
                rel = p.relative_to(root).as_posix()
                if not q or q in rel.lower():
                    matches.append({"name": fn, "path": rel})
                    if len(matches) >= limit:
                        return matches
                if scanned >= 1200:
                    return matches
        return matches

    def _handle_list_files(self, root_dir, subpath=""):
        root, target = _safe_resolve_inside(root_dir, subpath)
        if not target.is_dir():
            return self._send(400, {"error": f"目录不存在：{target}"})
        entries = []
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if item.name in SKIP_WORKSPACE_DIRS or item.name.startswith("~$"):
                continue
            rel = item.relative_to(root).as_posix()
            try:
                size = 0 if item.is_dir() else item.stat().st_size
            except OSError:
                size = 0
            entries.append({
                "name": item.name,
                "path": rel,
                "is_dir": item.is_dir(),
                "size": size,
            })
            if len(entries) >= 300:
                break
        rel_cur = "" if target == root else target.relative_to(root).as_posix()
        return self._send(200, {"root": str(root), "subpath": rel_cur, "entries": entries})

    def _handle_read_file(self, root_dir, rel_path, project_id=None):
        if not rel_path:
            raise ValueError("缺少文件路径")
        root, target = _safe_resolve_inside(root_dir, rel_path)
        if not target.is_file():
            return self._send(404, {"error": "文件不存在"})
        size = target.stat().st_size
        rel_posix = target.relative_to(root).as_posix()
        ext = target.suffix.lower()
        from urllib.parse import quote
        if ext in IMAGE_EXTS or ext == ".svg":
            raw_url = (
                f"/api/projects/{project_id}/file-raw?path={quote(rel_posix)}"
                if project_id is not None
                else f"/api/workspace/file-raw?dir={quote(str(root))}&path={quote(rel_posix)}"
            )
            return self._send(200, {
                "name": target.name,
                "path": rel_posix,
                "size": size,
                "is_image": True,
                "is_markdown": False,
                "raw_url": raw_url,
                "content": "",
            })
        if size > 300 * 1024:
            raw = target.read_bytes()[: 300 * 1024]
            truncated = True
        else:
            raw = target.read_bytes()
            truncated = False
        if b"\x00" in raw[:4096]:
            return self._send(400, {"error": "该文件为二进制文件，不支持文本预览与引用"})
        content = raw.decode("utf-8", errors="replace")
        return self._send(200, {
            "name": target.name,
            "path": rel_posix,
            "size": size,
            "truncated": truncated,
            "is_image": False,
            "is_markdown": ext in (".md", ".markdown"),
            "content": content,
        })

    def _handle_raw_file(self, root_dir, rel_path):
        if not rel_path:
            raise ValueError("缺少文件路径")
        _, target = _safe_resolve_inside(root_dir, rel_path)
        if not target.is_file():
            return self._send(404, {"error": "文件不存在"})
        ext = target.suffix.lower()
        if ext not in IMAGE_EXTS and ext != ".svg":
            return self._send(400, {"error": "仅允许预览图片类媒体文件"})
        if target.stat().st_size > 15 * 1024 * 1024:
            return self._send(400, {"error": "图片文件过大（上限 15MB）"})
        ctype = "image/svg+xml" if ext == ".svg" else (mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        return self._send(200, target.read_bytes(), ctype)

    def _handle_terminal_exec(self, workspace_dir, command, timeout_sec=30):
        cmd = str(command or "").strip()
        if not cmd:
            raise ValueError("请输入要执行的命令")
        cwd = Path(str(workspace_dir or ROOT)).resolve()
        if not cwd.is_dir():
            raise ValueError(f"工作区目录不存在：{cwd}")
        perm_mode = normalize_permission_mode(self.engine._current_permission_mode())
        if perm_mode == "read_only" and not is_safe_readonly_command(cmd):
            return self._send(403, {
                "error": "当前处于「仅可查看」权限模式，仅允许只读查询命令（如 git status / ls / dir）；请先切换至「工作区内修改」或「完全权限」。"
            })
        timeout = max(3, min(120, int(timeout_sec or 30)))
        import time as _time
        t0 = _time.monotonic()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=flags,
            )
            assign_process_to_job(proc)
            raw_out, raw_err = proc.communicate(timeout=timeout)
            dur_ms = int((_time.monotonic() - t0) * 1000)
            return self._send(200, {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "command": cmd,
                "cwd": str(cwd),
                "stdout": _decode_process_bytes(raw_out)[:24000],
                "stderr": _decode_process_bytes(raw_err)[:12000],
                "duration_ms": dur_ms,
            })
        except subprocess.TimeoutExpired as exc:
            if proc is not None:
                try:
                    proc.kill()
                    proc.communicate(timeout=2)
                except Exception:
                    pass
            dur_ms = int((_time.monotonic() - t0) * 1000)
            return self._send(200, {
                "ok": False,
                "returncode": -1,
                "command": cmd,
                "cwd": str(cwd),
                "stdout": _decode_process_bytes(exc.stdout)[:12000],
                "stderr": f"命令执行超时（>{timeout}s）",
                "duration_ms": dur_ms,
            })

    def _handle_test_provider(self, data):
        preset = str(data.get("preset", "")).strip()
        kind = str(data.get("kind") or (preset if preset in ("codex_cli", "gemini_cli", "dsh_cli", "acp_cli") else "http")).strip()
        model = str(data.get("default_model") or data.get("model") or "").strip()
        provider_id = data.get("id")
        base_url = str(data.get("base_url", "")).strip()
        api_key = str(data.get("api_key", "")).strip()

        if provider_id:
            existing = self.engine.storage.get_provider(int(provider_id), include_secrets=True)
            if not existing:
                return self._send(404, {"error": "未找到该模型配置"})
            kind = str(data.get("kind") or existing.get("kind") or kind)
            base_url = base_url or existing["base_url"]
            model = model or existing["default_model"]
            if not api_key and not data.get("clear_api_key"):
                api_key = existing.get("api_key", "")

        try:
            if kind == "codex_cli":
                provider = CodexCLIProvider(model=model or "auto", timeout=45)
            elif kind == "gemini_cli":
                provider = GeminiCLIProvider(model=model or "auto", timeout=45)
            elif kind == "dsh_cli":
                provider = DshCLIProvider(model=model or "deepseek-flash", timeout=45)
            elif kind == "acp_cli":
                provider = GenericAcpProvider(command=base_url, model=model or "auto", timeout=45, name=data.get("name") or "通用 ACP Agent")
            else:
                provider = HTTPProvider(base_url=base_url, model=model, api_key=api_key, timeout=25)
            result = provider.test_connection()
            return self._send(200, result)
        except ProviderError as exc:
            return self._send(400, {"ok": False, "category": exc.category, "error": str(exc)})

    def _serve_upload(self, name):
        clean = Path(str(name or "")).name
        if not clean or clean != str(name or "").strip("/"):
            return self._send(404, {"error": "not found"})
        root = UPLOADS_DIR.resolve()
        candidate = (root / clean).resolve()
        if root not in candidate.parents or not candidate.is_file():
            return self._send(404, {"error": "not found"})
        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        return self._send(200, candidate.read_bytes(), content_type)

    def _serve_static(self, name):
        candidate = (WEB_ROOT / name).resolve()
        if WEB_ROOT not in candidate.parents or not candidate.is_file():
            return self._send(404, {"error": "not found"})
        ext = candidate.suffix.lower()
        if ext in (".js", ".mjs"):
            content_type = "application/javascript; charset=utf-8"
        elif ext == ".css":
            content_type = "text/css; charset=utf-8"
        elif ext in (".html", ".htm"):
            content_type = "text/html; charset=utf-8"
            raw_html = candidate.read_text(encoding="utf-8")
            token = getattr(self.server, "auth_token", "")
            extra_headers = []
            if token and candidate.name == "index.html":
                meta_tag = f'<meta name="workbench-token" content="{token}">\n'
                if "</head>" in raw_html:
                    raw_html = raw_html.replace("</head>", f"  {meta_tag}</head>", 1)
                extra_headers.append(("Set-Cookie", f"wb_session={token}; Path=/; SameSite=Strict; HttpOnly"))
            return self._send(200, raw_html.encode("utf-8"), content_type, extra_headers=extra_headers)
        elif ext == ".svg":
            content_type = "image/svg+xml"
        else:
            content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
            if content_type.startswith(("text/", "application/javascript")):
                content_type = f"{content_type}; charset=utf-8"
        return self._send(200, candidate.read_bytes(), content_type)

    def log_message(self, fmt, *args):
        if os.environ.get("AI_WORKBENCH_QUIET") != "1":
            super().log_message(fmt, *args)


class WorkbenchHTTPServer(ThreadingHTTPServer):
    # Windows 下 SO_REUSEADDR 允许多个进程同时监听同一端口，会导致新旧工作台双绑并抢接请求
    allow_reuse_address = os.name != "nt"

    def __init__(self, server_address, RequestHandlerClass):
        self.auth_token = secrets.token_urlsafe(32)
        super().__init__(server_address, RequestHandlerClass)

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


def make_server(host=None, port=None, db_path=None):
    bind_host = host if host is not None else os.environ.get("AI_WORKBENCH_HOST", "127.0.0.1")
    bind_port = port if port is not None else os.environ.get("AI_WORKBENCH_PORT", "8765")
    server = WorkbenchHTTPServer((bind_host, int(bind_port)), WorkbenchHandler)
    try:
        storage = Storage(db_path or os.environ.get("AI_WORKBENCH_DB", str(ROOT / "workbench.db")))
        engine = TaskEngine(storage)
    except Exception:
        server.server_close()
        raise
    server.daemon_threads = True
    server.engine = engine
    return server


if __name__ == "__main__":
    server = make_server()
    print(f"AI workbench listening on http://{server.server_address[0]}:{server.server_address[1]}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.engine.shutdown()
        server.server_close()
