"""起こした子のプログラムを、アプリと一緒に必ず終わらせる(Windows)。

ふつうに閉じるときは起こした側が止める。異常終了ではそれが走らず、
cloudflared が残って外からの入口が開いたままになる(実測 2026-12-23)。
ジョブに入れておくと、アプリが消えた時点で Windows が片付ける。"""
import sys

_job = None


def _make_job():
    import ctypes
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", w.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", w.DWORD),
                    ("SchedulingClass", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic),
                    ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int,
                                          ctypes.c_void_p, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.CloseHandle.argtypes = [w.HANDLE]
    job = k.CreateJobObjectW(None, None)
    if not job:
        return None
    info = Extended()
    info.Basic.LimitFlags = 0x2000          # KILL_ON_JOB_CLOSE
    if not k.SetInformationJobObject(job, 9, ctypes.byref(info),
                                     ctypes.sizeof(info)):
        k.CloseHandle(job)
        return None
    return k, job


def tie(pid):
    """pid をアプリと道連れにする。できたら True(できなくても動作は続ける)。"""
    global _job
    if sys.platform != "win32" or not pid:
        return False
    try:
        if _job is None:
            _job = _make_job()      # 閉じない。アプリが消えたときに閉じる
        if _job is None:
            return False
        k, job = _job
        h = k.OpenProcess(0x0101, False, int(pid))  # SET_QUOTA | TERMINATE
        if not h:
            return False
        try:
            return bool(k.AssignProcessToJobObject(job, h))
        finally:
            k.CloseHandle(h)
    except (OSError, AttributeError, ValueError):
        return False
