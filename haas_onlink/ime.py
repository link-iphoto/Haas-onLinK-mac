"""Switch to an ASCII keyboard layout while we type, then switch back (TIS via ctypes, never raises).

Characters posted while a Japanese input method is active can land in its composition and get
re-converted, so the input source is switched to the ASCII layout (e.g. ABC) during a recording.
The interface matches the Windows version (get_open / set_open with a window handle, here the
target pid, which is ignored: the input source applies to the frontmost app).

TIS must run on the main thread; calls from other threads are handed to the main run loop.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from typing import Callable

log = logging.getLogger("haas_onlink.ime")

MAIN_TIMEOUT = 0.5  # seconds to wait for the main thread

# Calls queued for the main thread. Drained by the run loop (callAfter) and also by
# run_main_tasks(), which the main thread calls while it waits for the recording thread: otherwise
# the two would wait on each other (main joins the worker; the worker waits for main).
_main_tasks: "list[Callable[[], None]]" = []
_main_lock = threading.Lock()


def run_main_tasks() -> None:
    """Run queued main-thread calls now (main thread only; no-op elsewhere)."""
    if threading.current_thread() is not threading.main_thread():
        return
    while True:
        with _main_lock:
            if not _main_tasks:
                return
            task = _main_tasks.pop(0)
        task()

def on_main(fn: Callable[[], object], timeout: float = MAIN_TIMEOUT):
    """Run fn on the main thread and return its result (raises TimeoutError / fn's exception)."""
    if threading.current_thread() is threading.main_thread():
        return fn()
    from PyObjCTools import AppHelper

    done = threading.Event()
    box: dict = {}

    def run() -> None:
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001 - re-raised in the caller
            box["e"] = e
        finally:
            done.set()

    with _main_lock:
        _main_tasks.append(run)
    AppHelper.callAfter(run_main_tasks)
    if not done.wait(timeout):
        with _main_lock:  # not started yet: never run it late (e.g. switch the input source afterwards)
            if run in _main_tasks:
                _main_tasks.remove(run)
        raise TimeoutError("main thread did not answer")
    if "e" in box:
        raise box["e"]
    return box.get("v")


class _Tis:
    """Minimal ctypes binding of Text Input Sources (HIToolbox)."""

    def __init__(self):
        c = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        for name in ("TISCopyCurrentKeyboardInputSource",
                     "TISCopyCurrentASCIICapableKeyboardLayoutInputSource"):
            getattr(c, name).restype = ctypes.c_void_p
            getattr(c, name).argtypes = []
        c.TISGetInputSourceProperty.restype = ctypes.c_void_p
        c.TISGetInputSourceProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        c.TISSelectInputSource.restype = ctypes.c_int32
        c.TISSelectInputSource.argtypes = [ctypes.c_void_p]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRetain.argtypes = [ctypes.c_void_p]
        cf.CFRetain.restype = ctypes.c_void_p
        self.c, self.cf = c, cf
        self.k_id = ctypes.c_void_p.in_dll(c, "kTISPropertyInputSourceID").value
        self.k_type = ctypes.c_void_p.in_dll(c, "kTISPropertyInputSourceType").value
        self.layout_type = self._str(ctypes.c_void_p.in_dll(c, "kTISTypeKeyboardLayout").value)

    @staticmethod
    def _str(ptr) -> str:
        if not ptr:
            return ""
        import objc

        return str(objc.objc_object(c_void_p=ptr))

    def prop(self, src, key) -> str:
        return self._str(self.c.TISGetInputSourceProperty(src, key))

    def current(self):
        return self.c.TISCopyCurrentKeyboardInputSource()  # +1, caller releases

    def ascii_layout(self):
        return self.c.TISCopyCurrentASCIICapableKeyboardLayoutInputSource()  # +1

    def select(self, src) -> bool:
        return self.c.TISSelectInputSource(src) == 0

    def release(self, src) -> None:
        if src:
            self.cf.CFRelease(src)


class MacIme:
    """get_open: is an input method (not a plain keyboard layout) active?
    set_open(False): switch to the ASCII layout, remembering the source; set_open(True): restore it.
    """

    def __init__(self, tis: _Tis | None = None, runner: Callable = on_main):
        self._tis = tis
        self._run = runner
        self._saved = None  # retained TISInputSourceRef to restore
        self._logged: set[str] = set()

    def _warn_once(self, key: str, msg: str) -> None:
        if key not in self._logged:
            self._logged.add(key)
            log.warning(msg)

    @property
    def tis(self) -> _Tis:
        if self._tis is None:
            self._tis = _Tis()
        return self._tis

    def _is_method(self) -> bool:
        t = self.tis
        cur = t.current()
        try:
            return bool(cur) and t.prop(cur, t.k_type) != t.layout_type
        finally:
            t.release(cur)

    def get_open(self, hwnd: int) -> bool | None:
        try:
            return bool(self._run(self._is_method))
        except Exception:
            self._warn_once("get", "input source query failed; IME control skipped")
            log.debug("get_open error", exc_info=True)
            return None

    def _close(self) -> bool:
        t = self.tis
        cur = t.current()
        if not cur:
            return False
        if t.prop(cur, t.k_type) == t.layout_type:
            t.release(cur)
            return True
        asc = t.ascii_layout()
        try:
            if not asc or not t.select(asc):
                t.release(cur)
                return False
        finally:
            t.release(asc)
        if self._saved is None:
            self._saved = cur  # keep the reference: released after restore
            log.info("input source %s -> ASCII layout", t.prop(cur, t.k_id))
        else:
            t.release(cur)  # switched again mid-session; restore the first one
        return True

    def _open(self) -> bool:
        t = self.tis
        saved, self._saved = self._saved, None
        if not saved:
            return False
        try:
            ok = t.select(saved)
            log.info("input source restored (ok=%s)", ok)
            return ok
        finally:
            t.release(saved)

    def set_open(self, hwnd: int, opened: bool) -> bool:
        try:
            return bool(self._run(self._open if opened else self._close))
        except Exception:
            self._warn_once("set", "input source switch failed")
            log.debug("set_open error", exc_info=True)
            return False

class NullIme:
    def get_open(self, hwnd: int) -> bool | None:
        return None

    def set_open(self, hwnd: int, opened: bool) -> bool:
        return False


class ImeSession:
    """Per-recording helper: close the IME, keep it closed, restore the original state."""

    def __init__(self, ime, hwnd_fn: Callable[[], int]):
        self._ime = ime
        self._hwnd_fn = hwnd_fn
        self.hwnd = 0
        self.changed = False
        self._logged_reopen = False

    def begin(self) -> None:
        try:
            self.hwnd = int(self._hwnd_fn() or 0)
            if self.hwnd and self._ime.get_open(self.hwnd):
                self.changed = bool(self._ime.set_open(self.hwnd, False))
                log.info("IME was open; closed for typing (ok=%s)", self.changed)
        except Exception:
            log.exception("IME begin failed")

    def ensure_closed(self) -> None:
        if not self.hwnd:
            return
        try:
            if self._ime.get_open(self.hwnd):
                if self._ime.set_open(self.hwnd, False):
                    self.changed = True
                if not self._logged_reopen:
                    self._logged_reopen = True
                    log.debug("IME re-opened during session; closed again")
        except Exception:
            log.exception("IME ensure_closed failed")

    def restore(self, sleep: Callable[[float], None] = time.sleep, settle: float = 0.05) -> None:
        """Re-open the IME on the window captured at start (never on a different window)."""
        if not self.changed:
            return
        try:
            sleep(settle)  # let the target consume our last input first
            self._ime.set_open(self.hwnd, True)
        except Exception:
            log.exception("IME restore failed")
        finally:
            self.changed = False
