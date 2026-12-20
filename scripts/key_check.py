"""Check which modifier keys reach this Mac with a left/right distinction (e.g. over Jump Desktop).

Prints modifier presses/releases only. Ordinary keys are shown as "他のキー" without their code.
Needs Input Monitoring for the terminal app. Ends after 60 seconds or with Ctrl+C.

    .venv/bin/python scripts/key_check.py
"""

from __future__ import annotations

import queue
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from haas_onlink.keyhook import (  # noqa: E402
    FLAG_ALT, FLAG_CMD, FLAG_CTRL, FLAG_SHIFT, MODIFIER_KEYS, KeyTap, decode_modifier, key_is_down,
)

SIDE_BITS = 0x207F
JA = {
    "right_command": "右Command", "left_command": "左Command", "right_shift": "右Shift",
    "left_shift": "左Shift", "right_option": "右Option", "left_option": "左Option",
    "right_control": "右Control", "left_control": "左Control", "caps_lock": "Caps Lock", "fn": "fn",
}


class PrintTap(KeyTap):
    def _callback(self, proxy, etype, event, refcon):
        import Quartz as Q

        try:
            if etype == Q.kCGEventKeyDown:
                if not Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat):
                    print("  他のキー")
            elif etype == Q.kCGEventFlagsChanged:
                code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
                flags = Q.CGEventGetFlags(event)
                mk = MODIFIER_KEYS.get(code)
                if mk is not None:
                    down = decode_modifier(code, flags, self._down.get(code, False))
                    self._down[code] = bool(down)
                    if flags & SIDE_BITS:
                        side = "左右の区別あり"
                    elif down:
                        side = "左右の区別なし(汎用フラグのみ)"
                    else:
                        side = "ほかの修飾キーなし"
                    generic = [n for n, m in (("Cmd", FLAG_CMD), ("Shift", FLAG_SHIFT),
                                              ("Opt", FLAG_ALT), ("Ctrl", FLAG_CTRL)) if flags & m]
                    print(f"{JA[mk.name]:10s} {'押した' if down else '離した'}  [{side}]  "
                          f"汎用: {'+'.join(generic) or 'なし'}  "
                          f"物理状態(右Command): {'押下' if key_is_down(54) else '離上'}")
        except Exception as e:
            print(f"error: {e}")
        return super()._callback(proxy, etype, event, refcon)


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)
    tap = PrintTap(queue.Queue())
    try:
        tap.start()
    except OSError as e:
        print(f"⚠ {e}")
        return 1
    print("右Command・右Shift・右Option などを押して離してください(60秒、Ctrl+C で終了)")
    try:
        time.sleep(60)
    except KeyboardInterrupt:
        pass
    tap.stop()
    print("終了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
