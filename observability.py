import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_INIT_DONE = False

_REDACT_PATTERNS = [
    (re.compile(r"(?i)(bearer\s+)[a-z0-9._\-+/=]{6,}"), r"\1***"),
    (re.compile(r"\bsk-[a-zA-Z0-9_\-]{8,}\b"), "sk-***"),
    (re.compile(r"(?i)(api[_-]?key['\"\s:=]+)[a-zA-Z0-9_\-]{8,}"), r"\1***"),
    (re.compile(r"(?i)(x-workbench-token['\"\s:=]+)[a-zA-Z0-9_\-]{8,}"), r"\1***"),
]


def redact_secrets(text):
    s = str(text or "")
    for pat, repl in _REDACT_PATTERNS:
        s = pat.sub(repl, s)
    return s


class _SecretRedactingFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(v) if isinstance(v, str) else v
                    for v in record.args
                )
        return True


def get_log_dir():
    custom = str(os.environ.get("AI_WORKBENCH_LOG_DIR") or "").strip()
    d = Path(custom) if custom else (ROOT / "logs")
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_logger(name="workbench"):
    global _INIT_DONE
    base = logging.getLogger("ai_workbench")
    if not _INIT_DONE:
        base.setLevel(logging.INFO)
        base.propagate = False
        try:
            log_file = get_log_dir() / "workbench.log"
            handler = RotatingFileHandler(
                str(log_file),
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(
                logging.Formatter(
                    "%(asctime)s [%(levelname)s] %(name)s (%(threadName)s): %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S",
                )
            )
            handler.addFilter(_SecretRedactingFilter())
            base.addHandler(handler)
        except Exception:
            base.addHandler(logging.NullHandler())
        _INIT_DONE = True
    short = str(name or "core").strip()
    return base.getChild(short) if short != "ai_workbench" else base
