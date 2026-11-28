import os
import subprocess
import threading
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parent
APP_ID = "Local.AIWorkbench.Desktop.2"
APP_NAME = "工作台许愿版"
ICON_PNG = ROOT / "web" / "icon_dark.png"

_AUMID_REGISTERED = False
_REG_LOCK = threading.Lock()


def _ensure_aumid_registered():
    """Register HKCU AppUserModelId so Windows Toast shows app name & dark icon cleanly."""
    global _AUMID_REGISTERED
    if _AUMID_REGISTERED or os.name != "nt":
        return
    with _REG_LOCK:
        if _AUMID_REGISTERED:
            return
        try:
            import winreg

            key_path = rf"Software\Classes\AppUserModelId\{APP_ID}"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
                if ICON_PNG.is_file():
                    winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(ICON_PNG.resolve()))
                    winreg.SetValueEx(key, "IconBackgroundColor", 0, winreg.REG_SZ, "FF141416")
            _AUMID_REGISTERED = True
        except Exception:
            pass


def _send_toast_sync(title, body):
    if os.name != "nt":
        return False
    _ensure_aumid_registered()

    safe_title = xml_escape(str(title or APP_NAME).strip()[:120])
    safe_body = xml_escape(str(body or "").strip()[:240])
    if not safe_body:
        return False

    icon_tag = ""
    if ICON_PNG.is_file():
        icon_uri = xml_escape(ICON_PNG.resolve().as_uri())
        icon_tag = f'<image placement="appLogoOverride" src="{icon_uri}" />'

    toast_xml = (
        '<toast>'
        '<visual>'
        '<binding template="ToastGeneric">'
        f'{icon_tag}'
        f'<text>{safe_title}</text>'
        f'<text>{safe_body}</text>'
        '</binding>'
        '</visual>'
        '</toast>'
    )
    # Use single-quoted PowerShell here-string / base64-encoded UTF-16LE command to avoid any quoting issues
    ps_script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
        f"$xml = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        f"$xml.LoadXml(@'\n{toast_xml}\n'@)\n"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)\n"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($toast)\n"
    )
    import base64

    encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except Exception:
        return False


def notify_windows(title, body, async_send=True):
    """Fire a native Windows bottom-right toast notification (non-blocking by default)."""
    if os.name != "nt" or os.environ.get("AI_WORKBENCH_NO_NOTIFY") == "1":
        return False
    if async_send:
        threading.Thread(
            target=_send_toast_sync,
            args=(title, body),
            name="ai-workbench-notify",
            daemon=True,
        ).start()
        return True
    return _send_toast_sync(title, body)
