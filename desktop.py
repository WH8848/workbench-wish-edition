import ctypes
from ctypes import wintypes
import os
import sys
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("AI_WORKBENCH_QUIET", "1")

from app import make_server
from cli_sessions import shutdown_cli_sessions


WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
HIT_TEST_MAP = {
    "left": 10,         # HTLEFT
    "right": 11,        # HTRIGHT
    "top": 12,          # HTTOP
    "top-left": 13,     # HTTOPLEFT
    "top-right": 14,    # HTTOPRIGHT
    "bottom": 15,       # HTBOTTOM
    "bottom-left": 16,  # HTBOTTOMLEFT
    "bottom-right": 17, # HTBOTTOMRIGHT
}


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _show_error_box(title, message):
    try:
        ctypes.windll.user32.MessageBoxW(0, str(message), str(title), 0x10)
    except Exception:
        print(f"{title}: {message}", file=sys.stderr)


def _set_app_id():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Local.AIWorkbench.Desktop.2")
    except Exception:
        pass


def _get_hwnd(window):
    try:
        if getattr(window, "native", None) is not None and hasattr(window.native, "Handle"):
            h = int(window.native.Handle.ToInt64())
            if h:
                return h
    except Exception:
        pass
    try:
        return int(ctypes.windll.user32.FindWindowW(None, "工作台许愿版") or 0)
    except Exception:
        return 0


def _apply_window_polish(window):
    try:
        hwnd = _get_hwnd(window)
        if not hwnd:
            return
        # 启用深色模式与 Win11 原生圆角（Win10 上会自动忽略）
        dark = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), ctypes.c_uint(attr), ctypes.byref(dark), ctypes.sizeof(dark)
            )
        round_pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), ctypes.c_uint(33), ctypes.byref(round_pref), ctypes.sizeof(round_pref)
        )
    except Exception:
        pass


class WindowApi:
    def __init__(self, base_url=""):
        self._window = None
        self._base_url = str(base_url or "")
        self._maximized = False
        self._saved_rect = None

    def bind(self, window):
        self._window = window

    def is_desktop(self):
        return True

    def open_run_window(self, run_id, title=""):
        """Open a dedicated native frameless window focused on a specific conversation."""
        try:
            import webview
            if not self._base_url:
                return False
            rid = int(run_id)
            child_api = WindowApi(base_url=self._base_url)
            win_title = f"{str(title or '').strip() or f'会话 #{rid}'} — 工作台许愿版"
            child_win = webview.create_window(
                title=win_title[:80],
                url=f"{self._base_url}?run={rid}",
                js_api=child_api,
                width=1160,
                height=780,
                min_size=(840, 560),
                frameless=True,
                easy_drag=False,
                background_color="#0f0f11",
                text_select=True,
            )
            child_api.bind(child_win)
            threading.Timer(0.25, lambda: _apply_window_polish(child_win)).start()
            return True
        except Exception:
            return False

    def read_clipboard_files(self):
        """Read file paths copied in Windows File Explorer (CF_HDROP)."""
        if os.name != "nt":
            return []
        CF_HDROP = 15
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        user32.GetClipboardData.restype = ctypes.c_void_p
        shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        shell32.DragQueryFileW.restype = wintypes.UINT

        paths = []
        if not user32.OpenClipboard(0):
            return []
        try:
            if not user32.IsClipboardFormatAvailable(CF_HDROP):
                return []
            hdrop = user32.GetClipboardData(CF_HDROP)
            if not hdrop:
                return []
            count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
            for i in range(min(count, 12)):
                length = shell32.DragQueryFileW(hdrop, i, None, 0)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                    p = Path(buf.value)
                    if p.is_file():
                        paths.append(str(p))
        except Exception:
            return []
        finally:
            user32.CloseClipboard()
        return paths

    def read_clipboard_text(self):
        """Read plain Unicode text from Windows clipboard (CF_UNICODETEXT) as WebView2 fallback."""
        if os.name != "nt":
            return ""
        CF_UNICODETEXT = 13
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        if not user32.OpenClipboard(0):
            return ""
        try:
            if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return ""
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return str(ctypes.wstring_at(ptr) or "")
            finally:
                kernel32.GlobalUnlock(handle)
        except Exception:
            return ""
        finally:
            user32.CloseClipboard()

    def minimize(self):
        if self._window:
            self._window.minimize()

    def toggle_maximize(self):
        if not self._window:
            return False
        hwnd = _get_hwnd(self._window)
        if not self._maximized:
            rect = wintypes.RECT()
            if hwnd and ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                self._saved_rect = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
            else:
                self._saved_rect = (self._window.x, self._window.y, self._window.width, self._window.height)

            work = None
            if hwnd:
                mon = ctypes.windll.user32.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)
                if mon:
                    mi = _MONITORINFO()
                    mi.cbSize = ctypes.sizeof(_MONITORINFO)
                    if ctypes.windll.user32.GetMonitorInfoW(ctypes.c_void_p(mon), ctypes.byref(mi)):
                        work = mi.rcWork
            if work:
                ctypes.windll.user32.MoveWindow(
                    ctypes.c_void_p(hwnd),
                    work.left,
                    work.top,
                    work.right - work.left,
                    work.bottom - work.top,
                    True,
                )
            else:
                self._window.maximize()
            self._maximized = True
        else:
            if hwnd and self._saved_rect:
                x, y, w, h = self._saved_rect
                ctypes.windll.user32.MoveWindow(ctypes.c_void_p(hwnd), int(x), int(y), int(w), int(h), True)
            else:
                self._window.restore()
            self._maximized = False
        return self._maximized

    def start_drag(self):
        if not self._window:
            return
        if self._maximized:
            return
        hwnd = _get_hwnd(self._window)
        if hwnd:
            ctypes.windll.user32.ReleaseCapture()
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_NCLBUTTONDOWN, HTCAPTION, 0)

    def start_resize(self, edge):
        if not self._window or self._maximized:
            return
        code = HIT_TEST_MAP.get(str(edge or ""))
        hwnd = _get_hwnd(self._window)
        if hwnd and code:
            ctypes.windll.user32.ReleaseCapture()
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_NCLBUTTONDOWN, code, 0)

    def close(self):
        if self._window:
            self._window.destroy()


def main():
    _set_app_id()
    try:
        import webview
    except ImportError:
        _show_error_box(
            "工作台许愿版启动失败",
            "缺少桌面窗口组件 pywebview。\n请在终端运行：python -m pip install pywebview",
        )
        return 1

    try:
        server = make_server(host="127.0.0.1", port=18765)
    except OSError:
        server = make_server(host="127.0.0.1", port=0)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"

    server_thread = threading.Thread(target=server.serve_forever, name="ai-workbench-http", daemon=True)
    server_thread.start()

    storage_dir = Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "AIWorkbenchDesktop" / "webview"
    storage_dir.mkdir(parents=True, exist_ok=True)
    icon_path = ROOT / "web" / "icon_dark.ico"
    api = WindowApi(base_url=url)

    try:
        window = webview.create_window(
            title="工作台许愿版",
            url=url,
            js_api=api,
            width=1280,
            height=820,
            min_size=(900, 600),
            frameless=True,
            easy_drag=False,
            background_color="#0f0f11",
            text_select=True,
        )
        api.bind(window)
        start_kwargs = {
            "private_mode": False,
            "storage_path": str(storage_dir),
        }
        if icon_path.is_file():
            start_kwargs["icon"] = str(icon_path)
        webview.start(_apply_window_polish, window, **start_kwargs)
    except Exception:
        _show_error_box("工作台许愿版运行出错", traceback.format_exc())
        return 1
    finally:
        try:
            shutdown_cli_sessions()
        except Exception:
            pass
        try:
            server.engine.shutdown()
        except Exception:
            pass
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
