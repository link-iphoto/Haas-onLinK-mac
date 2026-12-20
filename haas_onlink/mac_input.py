"""Synthetic keyboard input (Quartz CGEvent): Unicode text and Backspace, plus modifier state.

Every event carries INJECT_MAGIC in kCGEventSourceUserData so our own tap can tell them apart,
and its modifier flags are forced to 0 so a held key can never turn a character into a shortcut.
"""

from __future__ import annotations

import logging
import struct
import time

from .keyhook import (
    DEV_LALT, DEV_LCMD, DEV_LCTL, DEV_LSHIFT, DEV_RALT, DEV_RCMD, DEV_RCTL, DEV_RSHIFT,
    FLAG_ALT, FLAG_CMD, FLAG_CTRL, FLAG_FN, FLAG_SHIFT, INJECT_MAGIC, modifier_flags,
)

log = logging.getLogger("haas_onlink.mac_input")

KEYCODE_DELETE = 51  # Backspace
_CHUNK_OPS = 16  # modifier state is re-checked between chunks
_PAUSE = 0.002  # seconds between chunks, so slow apps do not drop events

_SIDE = [
    ("LSHIFT", DEV_LSHIFT), ("RSHIFT", DEV_RSHIFT), ("LCONTROL", DEV_LCTL), ("RCONTROL", DEV_RCTL),
    ("LOPTION", DEV_LALT), ("ROPTION", DEV_RALT), ("LCOMMAND", DEV_LCMD), ("RCOMMAND", DEV_RCMD),
]
_GENERIC = [("SHIFT", FLAG_SHIFT), ("CONTROL", FLAG_CTRL), ("OPTION", FLAG_ALT), ("COMMAND", FLAG_CMD),
            ("FN", FLAG_FN)]


def held_modifiers(flags: int) -> list[str]:
    """Names of held modifiers in a CGEventFlags value (side-specific when the bits are present)."""
    names = [n for n, bit in _SIDE if flags & bit]
    for n, bit in _GENERIC:
        if flags & bit and not any(x.endswith(n) for x in names):
            names.append(n)
    return names


def modifiers_down() -> list[str]:
    """Physically held modifier keys (Shift, Control, Option, Command, fn)."""
    return held_modifiers(modifier_flags())


def utf16_units(text: str) -> list[int]:
    raw = text.encode("utf-16-le", errors="surrogatepass")
    return list(struct.unpack("<%dH" % (len(raw) // 2), raw))


def build_ops(backspaces: int, text: str) -> list[tuple[str, str]]:
    """("bs", "") per backspace, then ("ch", c) per code point (a surrogate pair stays together)."""
    return [("bs", "")] * backspaces + [("ch", c) for c in text]


class QuartzSender:
    def __init__(self):
        import Quartz as Q

        self._Q = Q
        self._src = Q.CGEventSourceCreate(Q.kCGEventSourceStatePrivate)

    def _event(self, keycode: int, down: bool):
        Q = self._Q
        ev = Q.CGEventCreateKeyboardEvent(self._src, keycode, down)
        Q.CGEventSetFlags(ev, 0)
        Q.CGEventSetIntegerValueField(ev, Q.kCGEventSourceUserData, INJECT_MAGIC)
        return ev

    def _post(self, op: str, ch: str) -> None:
        Q = self._Q
        if op == "bs":
            for down in (True, False):
                Q.CGEventPost(Q.kCGHIDEventTap, self._event(KEYCODE_DELETE, down))
            return
        n = len(utf16_units(ch))
        for down in (True, False):
            ev = self._event(0, down)
            Q.CGEventKeyboardSetUnicodeString(ev, n, ch)
            Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def send_edit(self, backspaces: int, text: str, modifiers=None) -> tuple[int, int]:
        """Send backspaces then text. Returns (backspaces_done, chars_done).

        Between chunks the modifier state is checked again; if one became held the rest is
        left unsent (the caller keeps it pending).
        """
        check = modifiers_down if modifiers is None else modifiers
        ops = build_ops(backspaces, text)
        done = [0, 0]
        for i, (op, ch) in enumerate(ops):
            if i and i % _CHUNK_OPS == 0:
                if check():
                    break
                time.sleep(_PAUSE)
            self._post(op, ch)
            done[0 if op == "bs" else 1] += 1
        return done[0], done[1]


_sender: QuartzSender | None = None


def send_edit(backspaces: int, text: str, modifiers=None) -> tuple[int, int]:
    global _sender
    if _sender is None:
        _sender = QuartzSender()
    return _sender.send_edit(backspaces, text, modifiers)


def can_post_events() -> bool:
    """Synthetic input is silently dropped unless the app is trusted for Accessibility."""
    import ApplicationServices as A

    return bool(A.AXIsProcessTrusted())


def request_accessibility() -> bool:
    """Show the system prompt that leads to the Accessibility list. Returns the current state."""
    import ApplicationServices as A

    return bool(A.AXIsProcessTrustedWithOptions({A.kAXTrustedCheckOptionPrompt: True}))
