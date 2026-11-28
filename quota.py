import json
import os
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from catalog import _no_window_flags, find_cli_binary
from cli_sessions import CODEX_POOL

_QUOTA_CACHE = {"ts": 0.0, "data": None}


def _ts_to_iso(ts):
    if not ts:
        return ""
    try:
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
