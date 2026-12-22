"""Focused app / element snapshot and password-field detection (macOS Accessibility API).

Same interface as the Windows FocusGuard, so the controller is shared:
begin() at recording start, check() before insertions, caret_moved, target_hwnd (here: the
focused app's pid), target_key(), current_caret(), rebase_caret().

Password detection:
- Secure Event Input is on (macOS turns it on for every focused secure text field, including
  browsers' password fields, and for Terminal's "Secure Keyboard Entry"). Fails closed.
- The focused element's subrole is AXSecureTextField.
Apps that expose no focused element (some Electron apps) are allowed when Secure Input is off.
Our own app is never asked over AX (see AxProbe.target).
"""

from __future__ import annotations

import ctypes
import os
import logging
import time
from dataclasses import dataclass

log = logging.getLogger("haas_onlink.focus")

OK = "ok"
CHANGED = "changed"
PASSWORD = "password"
NO_TARGET = "no_target"
PASSWORD_CHECK_FAILED = "password_check_failed"
SECURE_INPUT = "secure_input"

AX_TIMEOUT = 0.25  # seconds per AX request to the target app

_carbon = None


def secure_input_enabled() -> bool:
    """IsSecureEventInputEnabled() from HIToolbox (Carbon)."""
    global _carbon
    if _carbon is None:
        _carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        _carbon.IsSecureEventInputEnabled.restype = ctypes.c_bool
        _carbon.IsSecureEventInputEnabled.argtypes = []
    return bool(_carbon.IsSecureEventInputEnabled())


@dataclass(frozen=True)
class Target:
    pid: int
    element: object  # AXUIElementRef or None; compared with CFEqual via ==

    def same(self, other: "Target") -> bool:
        if self.pid != other.pid:
            return False
        if self.element is None or other.element is None:
            return self.element is None and other.element is None
        return bool(self.element == other.element)


class AxProbe:
    """All AX calls in one place (replaced by a fake in tests)."""

    def __init__(self):
        import ApplicationServices as A

        self._A = A
        self._sw = A.AXUIElementCreateSystemWide()
        try:
            A.AXUIElementSetMessagingTimeout(self._sw, AX_TIMEOUT)
        except Exception:
            log.debug("could not set AX timeout", exc_info=True)

        self._warned: set[str] = set()

    def _warn_once(self, key: str, msg: str, *args) -> None:
        if key not in self._warned:
            self._warned.add(key)
            log.warning(msg, *args)

    def _attr(self, el, name):
        err, val = self._A.AXUIElementCopyAttributeValue(el, name, None)
        return val if err == self._A.kAXErrorSuccess else None

    def _front_pid_ax(self) -> int | None:
        A = self._A
        err, app = A.AXUIElementCopyAttributeValue(self._sw, A.kAXFocusedApplicationAttribute, None)
        if err != A.kAXErrorSuccess or app is None:
            self._warn_once("sw", "system-wide focused application unavailable (AX error %s); "
                            "using the frontmost window's owner instead", err)
            return None
        err, pid = A.AXUIElementGetPid(app, None)
        return int(pid) if err == A.kAXErrorSuccess else None

    @staticmethod
    def front_pid_windows() -> int | None:
        """Owner pid of the frontmost normal window (window server; works without AX)."""
        import Quartz as Q

        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        me = os.getpid()
        for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
            if w.get(Q.kCGWindowLayer, 1) == 0 and w.get(Q.kCGWindowOwnerPID) != me:
                return int(w[Q.kCGWindowOwnerPID])
        return None

    def target(self) -> Target | None:
        A = self._A
        pid = self._front_pid_ax() or self.front_pid_windows()
        if not pid:
            self._warn_once("nopid", "no frontmost application found")
            return None
        if pid == os.getpid():
            # Our own window (settings window's input check). AppKit answers AX requests on the
            # main thread, so asking ourselves can stall until the timeout; and none of our
            # fields is a password field. Guard by the app only.
            return Target(pid, None)
        app = A.AXUIElementCreateApplication(pid)
        try:
            A.AXUIElementSetMessagingTimeout(app, AX_TIMEOUT)
        except Exception:
            pass
        err, el = A.AXUIElementCopyAttributeValue(app, A.kAXFocusedUIElementAttribute, None)
        if err != A.kAXErrorSuccess:
            self._warn_once(f"el{err}", "focused element unavailable (AX error %s)", err)
            el = None
        return Target(pid, el)

    def is_secure_field(self, el) -> bool:
        if el is None:
            return False
        A = self._A
        sub = self._attr(el, A.kAXSubroleAttribute)
        role = self._attr(el, A.kAXRoleAttribute)
        return sub == A.kAXSecureTextFieldSubrole or role == "AXSecureTextField"

    def element_frame(self, el) -> tuple | None:
        """(x, y, w, h) of the element on screen (AX coordinates: top-left origin), or None."""
        if el is None:
            return None
        A = self._A
        pos = self._attr(el, A.kAXPositionAttribute)
        size = self._attr(el, A.kAXSizeAttribute)
        if pos is None or size is None:
            return None
        ok1, pt = A.AXValueGetValue(pos, A.kAXValueCGPointType, None)
        ok2, sz = A.AXValueGetValue(size, A.kAXValueCGSizeType, None)
        if not (ok1 and ok2):
            return None
        return (round(pt.x), round(pt.y), round(sz.width), round(sz.height))

    def caret(self, el) -> tuple | None:
        """(x, y, w, h) of the selection/caret on screen, or None if the element does not say."""
        if el is None:
            return None
        A = self._A
        rng = self._attr(el, A.kAXSelectedTextRangeAttribute)
        if rng is None:
            return None
        err, rect = A.AXUIElementCopyParameterizedAttributeValue(
            el, A.kAXBoundsForRangeParameterizedAttribute, rng, None
        )
        if err == A.kAXErrorSuccess and rect is not None:
            ok, r = A.AXValueGetValue(rect, A.kAXValueCGRectType, None)
            if ok:
                return (round(r.origin.x), round(r.origin.y), round(r.size.width), round(r.size.height))
        ok, cr = A.AXValueGetValue(rng, A.kAXValueCFRangeType, None)
        if ok:  # no bounds (some apps): use the text offset as a 1-D caret
            return (int(cr.location), 0, int(cr.length), 0)
        return None


class FocusGuard:
    """See the module docstring. caret_moved: the caret jumped (y changed or x moved left)
    since the last rebase_caret(); the controller then disables rewrite."""

    def __init__(self, password_interval: float = 0.25, clock=time.monotonic, probe=None,
                 secure_fn=secure_input_enabled, on_anchor=None):
        self._interval = password_interval
        # on_anchor(caret, field): where the input is, for placing the panel (AX rects or None)
        self._on_anchor = on_anchor
        self._clock = clock
        self._probe = probe
        self._secure = secure_fn
        self._snap: Target | None = None
        self._last_pw = 0.0
        self._caret: tuple | None = None
        self.caret_moved = False
        self.target_hwnd = 0

    @property
    def probe(self) -> AxProbe:
        if self._probe is None:
            self._probe = AxProbe()
        return self._probe

    def _password(self, el) -> str | None:
        try:
            if self._secure():
                return SECURE_INPUT
        except Exception as e:
            log.warning("secure input check failed (%s)", e)
            return PASSWORD_CHECK_FAILED
        try:
            if self.probe.is_secure_field(el):
                return PASSWORD
        except Exception as e:
            log.warning("AX password check failed (%s)", e)
            return PASSWORD_CHECK_FAILED
        return None

    def begin(self) -> tuple[bool, str]:
        try:
            snap = self.probe.target()
        except Exception:
            log.exception("AX target lookup failed")
            snap = None
        if snap is None:
            self._report_anchor(None, None)
            return False, NO_TARGET
        caret = self._safe_caret(snap.element)
        self._report_anchor(snap.element, caret)
        why = self._password(snap.element)
        if why is not None:
            return False, PASSWORD if why == PASSWORD_CHECK_FAILED else why
        if snap.element is None:
            log.info("focused app exposes no focused element; guard uses the app only")
        self._snap = snap
        self.target_hwnd = snap.pid
        self._last_pw = self._clock()
        self.caret_moved = False
        self._caret = caret
        return True, OK

    def _report_anchor(self, el, caret) -> None:
        """Tell the panel where the input is: the caret rect (when the app gives real bounds),
        else the focused element's frame. Cheap: the caret was looked up anyway; the frame costs
        two AX requests only when there is no caret rect. Never raises."""
        if self._on_anchor is None:
            return
        try:
            rect = caret if caret is not None and caret[3] > 0 else None  # (offset, 0, len, 0) = no bounds
            field = None
            if rect is None and el is not None:
                try:
                    field = self.probe.element_frame(el)
                except Exception:
                    log.debug("element frame lookup failed", exc_info=True)
            self._on_anchor(rect, field)
        except Exception:
            log.debug("anchor report failed", exc_info=True)

    def check(self, force: bool = False) -> tuple[bool, str]:
        if self._snap is None:
            return False, NO_TARGET
        try:
            now_t = self.probe.target()
        except Exception:
            log.exception("AX target lookup failed")
            return False, PASSWORD_CHECK_FAILED
        if now_t is None or not now_t.same(self._snap):
            return False, CHANGED
        self._note_caret(self._safe_caret(self._snap.element))
        now = self._clock()
        if force or now - self._last_pw >= self._interval:
            self._last_pw = now
            why = self._password(self._snap.element)
            if why is not None:
                return False, why
        return True, OK

    def _safe_caret(self, el):
        try:
            return self.probe.caret(el)
        except Exception:
            log.debug("caret lookup failed", exc_info=True)
            return None

    def _note_caret(self, caret) -> None:
        prev = self._caret
        if prev is not None and caret is not None:
            if caret[1] != prev[1] or caret[0] < prev[0]:
                self.caret_moved = True
        if caret is not None:
            self._caret = caret

    def target_key(self) -> tuple:
        t = self.probe.target()
        return (t.pid, _ElementKey(t.element)) if t is not None else (0, _ElementKey(None))

    def current_caret(self):
        t = self.probe.target()
        return self._safe_caret(t.element) if t is not None else None

    def rebase_caret(self) -> None:
        """Call after our own insertion so the caret change we caused is not counted."""
        if self._snap is not None:
            self._caret = self._safe_caret(self._snap.element)


class _ElementKey:
    """Equality wrapper so target_key() tuples compare AX elements with CFEqual."""

    def __init__(self, el):
        self.el = el

    def __eq__(self, other) -> bool:
        if not isinstance(other, _ElementKey):
            return NotImplemented
        if self.el is None or other.el is None:
            return self.el is None and other.el is None
        return bool(self.el == other.el)

    def __hash__(self) -> int:
        return 0


# ---- remote-desktop detection (hotkey passthrough) ----
class FrontApp:
    """Frontmost application, kept current by NSWorkspace's activation notification.

    start() on the main thread; current() from any thread (reads a cached tuple, no AppKit call).
    """

    def __init__(self):
        self._cur: tuple[int, str, str] = (0, "", "")  # pid, bundle id, name
        self._observer = None

    @staticmethod
    def _describe(app) -> tuple[int, str, str]:
        if app is None:
            return 0, "", ""
        return int(app.processIdentifier()), str(app.bundleIdentifier() or ""), str(app.localizedName() or "")

    def start(self) -> None:
        from AppKit import NSWorkspace, NSWorkspaceApplicationKey, NSWorkspaceDidActivateApplicationNotification

        ws = NSWorkspace.sharedWorkspace()
        self._cur = self._describe(ws.frontmostApplication())

        def on_activate(note) -> None:
            try:
                self._cur = self._describe(note.userInfo().get(NSWorkspaceApplicationKey))
            except Exception:
                log.debug("front app update failed", exc_info=True)

        self._observer = ws.notificationCenter().addObserverForName_object_queue_usingBlock_(
            NSWorkspaceDidActivateApplicationNotification, None, None, on_activate
        )

    def stop(self) -> None:
        if self._observer is not None:
            from AppKit import NSWorkspace

            NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(self._observer)
            self._observer = None

    def current(self) -> tuple[int, str, str]:
        return self._cur

    def label(self) -> str:
        """Bundle ID (or name) for the log. Never the window title (it may be private)."""
        _, bid, name = self._cur
        return bid or name or "(unknown)"


def front_window_title(pid: int, timeout: float = 0.05) -> str:
    """AXTitle of the app's focused window, via the existing Accessibility permission. "" on failure."""
    if not pid:
        return ""
    try:
        import ApplicationServices as AS

        app = AS.AXUIElementCreateApplication(pid)
        AS.AXUIElementSetMessagingTimeout(app, timeout)
        err, win = AS.AXUIElementCopyAttributeValue(app, "AXFocusedWindow", None)
        if err != 0 or win is None:
            return ""
        err, title = AS.AXUIElementCopyAttributeValue(win, "AXTitle", None)
        return str(title) if err == 0 and title else ""
    except Exception:
        return ""


def is_remote_app(bundle_id: str, name: str, title: str, apps: list[str], titles: list[str]) -> bool:
    """True if the front app is a remote-desktop client: bundle ID or app name equals an entry of
    `apps`, or the window title contains an entry of `titles` (case ignored throughout)."""
    wanted = {a.casefold() for a in apps if a}
    for v in (bundle_id, name):
        if v and v.casefold() in wanted:
            return True
    t = (title or "").casefold()
    return bool(t) and any(x.casefold() in t for x in titles if x)


def remote_checker(front: FrontApp, apps: list[str], titles: list[str], title_fn=front_window_title):
    """() -> bool for PassthroughGate. The window title is read only when `titles` is not empty."""

    def is_remote() -> bool:
        pid, bid, name = front.current()
        if is_remote_app(bid, name, "", apps, []):
            return True
        if not titles:
            return False
        return is_remote_app("", "", title_fn(pid), [], titles)

    return is_remote
