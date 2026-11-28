"""Windows Job Object process-tree guard (zero external dependencies).

Attaches child processes spawned by the workbench to a single process-wide
Win32 Job Object configured with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` so
the OS kernel automatically terminates every descendant process (CLI servers,
node/cmd/powershell grandchildren, etc.) if the workbench exits, crashes, or
is force-killed. On non-Windows platforms all helpers are safe no-ops.
"""

import ctypes
import os
import threading

from observability import get_logger

_LOG = get_logger("process_guard")

_JOB_LOCK = threading.Lock()
_JOB_HANDLE = None
_JOB_INIT_TRIED = False


if os.name == "nt":
    from ctypes import wintypes

    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_TERMINATE = 0x0001

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    _kernel32.IsProcessInJob.restype = wintypes.BOOL


def _ensure_job_handle():
    global _JOB_HANDLE, _JOB_INIT_TRIED
    if os.name != "nt":
        return None
    with _JOB_LOCK:
        if _JOB_INIT_TRIED:
            return _JOB_HANDLE
        _JOB_INIT_TRIED = True
        try:
            job = _kernel32.CreateJobObjectW(None, None)
            if not job:
                _LOG.warning("CreateJobObjectW failed: err=%s", ctypes.get_last_error())
                return None
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = _kernel32.SetInformationJobObject(
                job,
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                err = ctypes.get_last_error()
                _kernel32.CloseHandle(job)
                _LOG.warning("SetInformationJobObject failed: err=%s", err)
                return None
            _JOB_HANDLE = job
            return _JOB_HANDLE
        except Exception as exc:
            _LOG.warning("Job object initialization failed: %s", exc)
            return None


def assign_process_to_job(proc_or_pid):
    """Attach a ``subprocess.Popen`` or integer PID to the workbench Job Object.

    Returns True if attached (or already in the job), False otherwise.
    """
    if os.name != "nt" or proc_or_pid is None:
        return False
    job = _ensure_job_handle()
    if not job:
        return False

    opened_handle = None
    try:
        raw_handle = getattr(proc_or_pid, "_handle", None)
        if raw_handle is not None:
            proc_handle = int(raw_handle)
        else:
            pid = int(getattr(proc_or_pid, "pid", proc_or_pid))
            if pid <= 0:
                return False
            opened_handle = _kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
            if not opened_handle:
                return False
            proc_handle = opened_handle

        ok = bool(_kernel32.AssignProcessToJobObject(job, proc_handle))
        if not ok:
            err = ctypes.get_last_error()
            # Error 5 (ACCESS_DENIED) can occur if the child already exited or runs in a non-nested legacy job
            _LOG.debug("AssignProcessToJobObject returned False (err=%s)", err)
        return ok
    except Exception:
        return False
    finally:
        if opened_handle:
            try:
                _kernel32.CloseHandle(opened_handle)
            except Exception:
                pass


def is_process_in_workbench_job(proc_or_pid):
    """Check whether a Popen/PID belongs to the workbench Job Object (useful for diagnostics & tests)."""
    if os.name != "nt" or proc_or_pid is None:
        return False
    job = _ensure_job_handle()
    if not job:
        return False
    opened_handle = None
    try:
        raw_handle = getattr(proc_or_pid, "_handle", None)
        if raw_handle is not None:
            proc_handle = int(raw_handle)
        else:
            pid = int(getattr(proc_or_pid, "pid", proc_or_pid))
            opened_handle = _kernel32.OpenProcess(_PROCESS_SET_QUOTA, False, pid)
            if not opened_handle:
                return False
            proc_handle = opened_handle
        res = wintypes.BOOL(False)
        if _kernel32.IsProcessInJob(proc_handle, job, ctypes.byref(res)):
            return bool(res.value)
        return False
    except Exception:
        return False
    finally:
        if opened_handle:
            try:
                _kernel32.CloseHandle(opened_handle)
            except Exception:
                pass
