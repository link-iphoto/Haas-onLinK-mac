"""Quartz event tap (listen-only) on a dedicated thread. Only enqueues small events.

Extracted: hold-key down/up, right-Shift down/up, "some other key went down" and whether that key
is a modifier, and whether the event was injected by this app. Key codes of ordinary keys are
never stored or logged.

Unlike the Windows version nothing is swallowed: macOS has no Ctrl+Shift layout switch, and a
listen-only tap cannot delay or drop the user's typing.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .longpress import OTHER_DOWN, RCTRL_DOWN, RCTRL_UP, RSHIFT_DOWN, RSHIFT_UP, KeyEvent

log = logging.getLogger("haas_onlink.keyhook")

# Our own synthetic events carry this value in kCGEventSourceUserData.
INJECT_MAGIC = 0x48414153  # "HAAS"

# Device-dependent modifier bits (IOKit NX_DEVICE*KEYMASK) in CGEventFlags.
DEV_LCTL, DEV_LSHIFT, DEV_RSHIFT, DEV_LCMD, DEV_RCMD, DEV_LALT, DEV_RALT, DEV_RCTL = (
    0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x2000,
)
FLAG_SHIFT, FLAG_CTRL, FLAG_ALT, FLAG_CMD, FLAG_FN, FLAG_CAPS = (
    0x20000, 0x40000, 0x80000, 0x100000, 0x800000, 0x10000,
)


@dataclass(frozen=True)
class ModKey:
    name: str
    dev: int  # device-dependent bit of this physical key (0 = none)
    family_dev: int  # device bits of both sides of this modifier
    generic: int  # device-independent flag


_FAMILY = {
    "cmd": (DEV_LCMD | DEV_RCMD, FLAG_CMD),
    "shift": (DEV_LSHIFT | DEV_RSHIFT, FLAG_SHIFT),
    "alt": (DEV_LALT | DEV_RALT, FLAG_ALT),
    "ctrl": (DEV_LCTL | DEV_RCTL, FLAG_CTRL),
}


def _mk(name: str, dev: int, fam: str) -> ModKey:
    fd, g = _FAMILY[fam]
    return ModKey(name, dev, fd, g)


MODIFIER_KEYS: dict[int, ModKey] = {
    54: _mk("right_command", DEV_RCMD, "cmd"),
    55: _mk("left_command", DEV_LCMD, "cmd"),
    56: _mk("left_shift", DEV_LSHIFT, "shift"),
    60: _mk("right_shift", DEV_RSHIFT, "shift"),
    58: _mk("left_option", DEV_LALT, "alt"),
    61: _mk("right_option", DEV_RALT, "alt"),
    59: _mk("left_control", DEV_LCTL, "ctrl"),
    62: _mk("right_control", DEV_RCTL, "ctrl"),
    57: ModKey("caps_lock", 0, 0, FLAG_CAPS),
    63: ModKey("fn", 0, 0, FLAG_FN),
}
HOLD_KEYCODES = {"right_command": 54, "right_option": 61, "right_control": 62}
HOLD_DEV_BITS = {54: DEV_RCMD, 61: DEV_RALT, 62: DEV_RCTL}
RSHIFT_KEYCODE = 60


def decode_modifier(keycode: int, flags: int, was_down: bool) -> bool | None:
    """Is the modifier `keycode` down after this kFlagsChanged event? None if not a modifier.

    Uses the device-dependent (left/right) bit. Remote-desktop tools sometimes send only the
    generic flag; then, if no side bit of that family is set, the state toggles.
    """
    mk = MODIFIER_KEYS.get(keycode)
    if mk is None:
        return None
    if mk.dev == 0:  # caps lock / fn: generic flag only
        return bool(flags & mk.generic)
    if flags & mk.dev:
        return True
    if not (flags & mk.generic):
        return False
    if flags & mk.family_dev:
        return False  # the other side is down, this one is up
    return not was_down  # no side bits at all (remote input): toggle


class PassthroughGate:
    """Pure decision logic (same as the Windows version): while a remote-desktop client is in front
    and the app is idle, the hold key and right Shift are not handled, so only the remote side reacts.

    Per key, decided on the first (non-repeat) key-down as `is_remote() and not is_busy()`;
    repeats and the matching key-up follow it. Injected events are never passed through.
    """

    def __init__(self, is_remote: Callable[[], bool], is_busy: Callable[[], bool]):
        self._remote = is_remote
        self._busy = is_busy
        self._down: dict[int, bool] = {}
        self._pass: dict[int, bool] = {}

    def handle(self, key_id: int, down: bool, up: bool, injected: bool) -> bool:
        """Return True when the event is passed through (not handled by this app)."""
        if injected:
            return False
        if down:
            if self._down.get(key_id):
                return self._pass.get(key_id, False)
            self._down[key_id] = True
            try:
                decision = bool(self._remote()) and not bool(self._busy())
            except Exception:
                decision = False
            self._pass[key_id] = decision
            return decision
        if up:
            was = self._pass.get(key_id, False)
            self._down[key_id] = False
            self._pass[key_id] = False
            return was
        return False


class KeyTap:
    """Listen-only CGEventTap. Events are put on `out` as KeyEvent.

    With a PassthroughGate, a passed-through hold key / right Shift is simply not reported: the tap
    never changes or drops events, so the key always reaches the remote-desktop client.
    """

    def __init__(self, out: "queue.Queue[KeyEvent]", hold_key: str = "right_command", clock=time.monotonic,
                 passthrough: PassthroughGate | None = None):
        self._out = out
        self._hold = HOLD_KEYCODES[hold_key]
        self._gate = passthrough
        self.passthrough_count = 0  # passed-through presses (logged by the app pump)
        self._clock = clock
        self._down: dict[int, bool] = {}
        self._thread: threading.Thread | None = None
        self._runloop = None
        self._tap = None
        self._ready = threading.Event()
        self._error: str | None = None
        self.errors = 0
        self.reenabled = 0

    def set_hold_key(self, hold_key: str) -> None:
        """Change the hold key (call only while idle and released). Single assignment: the tap
        thread sees either the old or the new key code."""
        self._hold = HOLD_KEYCODES[hold_key]
        log.info("hold key changed (keycode %d)", self._hold)

    # ---- pure part (tested) ----
    def translate(self, etype: int, keycode: int, flags: int, user_data: int) -> list[KeyEvent]:
        import Quartz as Q

        injected = user_data == INJECT_MAGIC
        now = self._clock()
        if etype == Q.kCGEventKeyDown:
            return [KeyEvent(OTHER_DOWN, injected, now, False)]
        if etype != Q.kCGEventFlagsChanged:
            return []
        down = decode_modifier(keycode, flags, self._down.get(keycode, False))
        if down is None:
            return []
        was = self._down.get(keycode, False)
        self._down[keycode] = down
        if down == was:
            return []
        if keycode in (self._hold, RSHIFT_KEYCODE) and self._gate is not None:
            if self._gate.handle(keycode, down, not down, injected):
                if down:
                    self.passthrough_count += 1
                return []
        if keycode == self._hold:
            return [KeyEvent(RCTRL_DOWN if down else RCTRL_UP, injected, now)]
        if keycode == RSHIFT_KEYCODE:
            return [KeyEvent(RSHIFT_DOWN if down else RSHIFT_UP, injected, now)]
        if down:
            return [KeyEvent(OTHER_DOWN, injected, now, True)]
        return []

    # ---- Quartz part ----
    def _callback(self, proxy, etype, event, refcon):
        import Quartz as Q

        try:
            if etype in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                self.reenabled += 1
                if self._tap is not None:
                    Q.CGEventTapEnable(self._tap, True)
                return event
            keycode = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            user = Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData)
            for ev in self.translate(etype, keycode, Q.CGEventGetFlags(event), user):
                self._out.put_nowait(ev)
        except Exception:  # never let an exception escape into the tap
            self.errors += 1
        return event

    def _run(self) -> None:
        import Quartz as Q

        if not Q.CGPreflightListenEventAccess():
            Q.CGRequestListenEventAccess()  # shows the system prompt / adds the app to the list
            self._error = (
                "キー監視の許可がありません。システム設定 →「プライバシーとセキュリティ」→"
                "「入力監視」で、起動したアプリ(ターミナルなど)をオンにして、アプリを起動し直してください"
            )
            self._ready.set()
            return
        mask = Q.CGEventMaskBit(Q.kCGEventKeyDown) | Q.CGEventMaskBit(Q.kCGEventFlagsChanged)
        self._tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
            mask, self._callback, None,
        )
        if self._tap is None:
            self._error = (
                "キー監視を始められません。システム設定 →「プライバシーとセキュリティ」→"
                "「入力監視」で、起動したアプリ(ターミナルなど)を許可してください"
            )
            self._ready.set()
            return
        src = Q.CFMachPortCreateRunLoopSource(None, self._tap, 0)
        self._runloop = Q.CFRunLoopGetCurrent()
        Q.CFRunLoopAddSource(self._runloop, src, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self._tap, True)
        self._ready.set()
        Q.CFRunLoopRun()
        Q.CGEventTapEnable(self._tap, False)

    def is_enabled(self) -> bool:
        import Quartz as Q

        return self._tap is not None and bool(Q.CGEventTapIsEnabled(self._tap))

    def reenable(self) -> None:
        """Watchdog: macOS disables a tap that it considers too slow."""
        import Quartz as Q

        if self._tap is not None and not Q.CGEventTapIsEnabled(self._tap):
            self.reenabled += 1
            Q.CGEventTapEnable(self._tap, True)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="keytap", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        if self._error:
            raise OSError(self._error)
        log.info("event tap installed (hold key keycode %d)", self._hold)

    def stop(self) -> None:
        import Quartz as Q

        if self._runloop is not None:
            Q.CFRunLoopStop(self._runloop)
        if self._thread is not None:
            self._thread.join(2)
        log.info("event tap removed")


def modifier_flags() -> int:
    """Current modifier flags (hardware and posted events combined)."""
    import Quartz as Q

    return int(Q.CGEventSourceFlagsState(Q.kCGEventSourceStateCombinedSessionState))


def key_is_down(keycode: int) -> bool:
    import Quartz as Q

    return bool(Q.CGEventSourceKeyState(Q.kCGEventSourceStateCombinedSessionState, keycode))
