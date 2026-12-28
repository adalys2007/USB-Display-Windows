"""Resource paths and non-console native subprocesses for source and frozen GUI."""
from pathlib import Path
import os
import subprocess
import sys
import threading

_spawn_lock=threading.Lock()


def app_dir():
    if getattr(sys,"frozen",False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def run_external(args, *, capture_output=False, text=False, encoding=None, errors=None,
                 stdin=None, timeout=None, check=False):
    """Run native ADB/PowerShell without flashing consoles in a windowed build."""
    kwargs=dict(capture_output=capture_output,text=text,encoding=encoding,
                errors=errors,stdin=stdin,timeout=timeout,check=check)
    if sys.platform!="win32":
        return subprocess.run(args,**kwargs)
    kwargs["creationflags"]=subprocess.CREATE_NO_WINDOW
    if not getattr(sys,"frozen",False):
        return subprocess.run(args,**kwargs)
    # PyInstaller's Windows DLL search path is inherited by external programs.
    # Reset only during process creation, restoring immediately afterwards.
    import ctypes
    kernel=ctypes.windll.kernel32
    kernel.SetDllDirectoryW.argtypes=[ctypes.c_wchar_p]
    kernel.SetDllDirectoryW.restype=ctypes.c_int
    popen_kw=dict(text=text,encoding=encoding,errors=errors,stdin=stdin,
        stdout=subprocess.PIPE if capture_output else None,
        stderr=subprocess.PIPE if capture_output else None,
        creationflags=subprocess.CREATE_NO_WINDOW)
    with _spawn_lock:
        if not kernel.SetDllDirectoryW(None):
            raise ctypes.WinError()
        try:
            process=subprocess.Popen(args,**popen_kw)
        finally:
            kernel.SetDllDirectoryW(sys._MEIPASS)
    try:
        stdout,stderr=process.communicate(timeout=timeout)
    except BaseException:
        process.kill()
        process.communicate()
        raise
    result=subprocess.CompletedProcess(args,process.returncode,stdout,stderr)
    if check:
        result.check_returncode()
    return result
