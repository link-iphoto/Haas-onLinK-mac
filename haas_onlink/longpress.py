"""Pure hold-key gesture detection (no OS calls). See the Windows docs/mvp-plan.md section 10.

On the Mac the hold key is right Command (or right Option); the event names keep the Windows
spelling (RCTRL_*) so the shared controller and tests stay unchanged.

- Push-to-talk: START_PTT fires the instant right Ctrl goes down while idle (auto-repeat ignored).
  On key-up during PTT: held < tap_ms -> TAP_DISCARD (or START_HANDSFREE if it is the second tap
  of a double tap), otherwise STOP.
- A physical non-modifier key during PTT -> CANCEL. Modifier keys do not cancel.
- Double tap: after a TAP_DISCARD, a new press within double_tap_ms starts PTT as usual; if that
  press is also a tap, START_HANDSFREE is emitted instead of TAP_DISCARD.
- Hands-free: a press + release alone (no other key) -> STOP.
Injected events are ignored entirely.
"""

from __future__ import annotations

from dataclasses import dataclass

RCTRL_DOWN = "rctrl_down"
RCTRL_UP = "rctrl_up"
OTHER_DOWN = "other_down"
RSHIFT_DOWN = "rshift_down"  # right Shift: correction cue; acts as a modifier for the gesture
RSHIFT_UP = "rshift_up"

START_PTT = "start_ptt"
START_HANDSFREE = "start_handsfree"
STOP = "stop"
TAP_DISCARD = "tap_discard"
CANCEL = "cancel"

MODE_PTT = "ptt"
MODE_HANDSFREE = "handsfree"


@dataclass(frozen=True)
class KeyEvent:
    kind: str  # RCTRL_DOWN / RCTRL_UP / OTHER_DOWN / RSHIFT_DOWN / RSHIFT_UP
    injected: bool
    t: float  # seconds, monotonic
    is_modifier: bool = False  # only meaningful for OTHER_DOWN


class GestureDetector:
    def __init__(self, tap_ms: int = 250, double_tap_ms: int = 350):
        self.tap_s = tap_ms / 1000.0
        self.double_tap_s = double_tap_ms / 1000.0
        self.mode: str | None = None  # None = idle
        self._held = False
        self._down_t = 0.0
        self._other_any = False  # any physical other key during this press
        self._down_mode: str | None = None
        self._tap_up_t: float | None = None  # key-up time of the previous discarded tap
        self._second = False

    @property
    def held(self) -> bool:
        return self._held

    @property
    def recording(self) -> bool:
        return self.mode is not None

    def reset_held(self) -> None:
        """Forget a press whose key-up was lost. Never produces an action."""
        self._held = False
        self._other_any = False
        self._down_mode = None
        self._tap_up_t = None
        self._second = False

    def lost_up(self, now: float) -> list[str]:
        """The key is physically up but we never saw it: PTT is treated as a release."""
        if self._held and self.mode == MODE_PTT:
            return self.feed(KeyEvent(RCTRL_UP, False, now))
        self.reset_held()
        return []

    def set_recording(self, mode, keep_tap: bool = False) -> None:
        """mode: None/False = idle, "ptt", "handsfree" (True = handsfree).

        Tap memory is cleared on every call except entering PTT and PTT->idle after a TAP_DISCARD
        (keep_tap=True).
        """
        if mode is True:
            mode = MODE_HANDSFREE
        self.mode = mode or None
        if self.mode == MODE_PTT:
            return  # idle -> PTT keeps the tap memory (needed to recognise the second tap)
        if not (keep_tap and self.mode is None):
            self._tap_up_t = None
        self._second = False

    def feed(self, ev: KeyEvent) -> list[str]:
        if ev.injected:
            return []
        if ev.kind == RSHIFT_UP:
            return []
        if ev.kind == RSHIFT_DOWN:  # same as a modifier OTHER_DOWN
            ev = KeyEvent(OTHER_DOWN, False, ev.t, True)
        if ev.kind == RCTRL_DOWN:
            if self._held:  # auto-repeat
                return []
            self._held = True
            self._down_t = ev.t
            self._other_any = False
            self._down_mode = self.mode
            self._second = False
            if self.mode is None:
                if self._tap_up_t is not None:
                    if ev.t - self._tap_up_t <= self.double_tap_s:
                        self._second = True
                    else:
                        self._tap_up_t = None
                return [START_PTT]
            self._tap_up_t = None
            return []
        if ev.kind == OTHER_DOWN:
            if not self._held:
                self._tap_up_t = None  # something between the taps
                return []
            self._other_any = True
            if self.mode == MODE_PTT and not ev.is_modifier:
                self._tap_up_t = None
                return [CANCEL]
            return []
        if ev.kind == RCTRL_UP:
            if not self._held:
                return []
            self._held = False
            if self.mode == MODE_PTT:
                if ev.t - self._down_t < self.tap_s:
                    if self._second:
                        self._tap_up_t = None
                        self._second = False
                        return [START_HANDSFREE]
                    self._tap_up_t = ev.t
                    return [TAP_DISCARD]
                self._tap_up_t = None
                return [STOP]
            self._tap_up_t = None
            if self.mode == MODE_HANDSFREE:
                if self._down_mode == MODE_HANDSFREE and not self._other_any:
                    return [STOP]
            return []
        return []

    def tick(self, now: float) -> list[str]:
        return []
