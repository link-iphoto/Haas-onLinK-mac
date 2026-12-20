"""Remote-desktop passthrough: gate decisions, tap integration, front-app matching."""

import pytest

from haas_onlink.focus import is_remote_app, remote_checker
from haas_onlink.keyhook import FLAG_CTRL, FLAG_SHIFT, DEV_RCTL, DEV_RSHIFT, INJECT_MAGIC, KeyTap, PassthroughGate
from haas_onlink.longpress import RCTRL_DOWN, RCTRL_UP, RSHIFT_DOWN

RCTRL, RSHIFT = 62, 60


def gate(flags):
    return PassthroughGate(lambda: flags["remote"], lambda: flags["busy"])


def test_gate_remote_idle_passes_down_repeat_up():
    g = gate({"remote": True, "busy": False})
    assert g.handle(RCTRL, True, False, False) is True
    assert g.handle(RCTRL, True, False, False) is True
    assert g.handle(RCTRL, False, True, False) is True


def test_gate_remote_busy_not_passed():
    g = gate({"remote": True, "busy": True})
    assert g.handle(RCTRL, True, False, False) is False
    assert g.handle(RCTRL, False, True, False) is False


def test_gate_not_remote_not_passed():
    g = gate({"remote": False, "busy": False})
    assert g.handle(RSHIFT, True, False, False) is False
    assert g.handle(RSHIFT, False, True, False) is False


def test_gate_injected_not_passed():
    g = gate({"remote": True, "busy": False})
    assert g.handle(RCTRL, True, False, True) is False


def test_gate_decision_latched_across_change():
    f = {"remote": True, "busy": False}
    g = gate(f)
    assert g.handle(RCTRL, True, False, False) is True
    f["remote"] = False
    assert g.handle(RCTRL, True, False, False) is True
    assert g.handle(RCTRL, False, True, False) is True
    assert g.handle(RCTRL, True, False, False) is False  # fresh press decided anew
    f["remote"] = True
    assert g.handle(RCTRL, True, False, False) is False  # repeat keeps False
    assert g.handle(RCTRL, False, True, False) is False


def test_gate_keys_independent():
    f = {"remote": True, "busy": False}
    g = gate(f)
    assert g.handle(RCTRL, True, False, False) is True
    f["remote"] = False
    assert g.handle(RSHIFT, True, False, False) is False  # decided on its own press
    assert g.handle(RCTRL, False, True, False) is True
    assert g.handle(RSHIFT, False, True, False) is False


def test_gate_is_remote_raising_not_passed():
    def boom():
        raise RuntimeError

    g = PassthroughGate(boom, lambda: False)
    assert g.handle(RCTRL, True, False, False) is False


# ---- the tap with a gate ----
@pytest.fixture
def quartz():
    return pytest.importorskip("Quartz")


def flags_event(tap, Q, keycode, flags, user=0):
    return tap.translate(Q.kCGEventFlagsChanged, keycode, flags, user)


def test_tap_passes_hold_key_when_remote_idle(quartz):
    f = {"remote": True, "busy": False}
    tap = KeyTap(None, "right_control", clock=lambda: 1.0, passthrough=gate(f))
    assert flags_event(tap, quartz, RCTRL, FLAG_CTRL | DEV_RCTL) == []
    f["remote"] = False  # moved to a local app while holding: still passed through
    assert flags_event(tap, quartz, RCTRL, 0) == []
    assert tap.passthrough_count == 1
    evs = flags_event(tap, quartz, RCTRL, FLAG_CTRL | DEV_RCTL)  # next press: local
    assert [e.kind for e in evs] == [RCTRL_DOWN]


def test_tap_reacts_while_busy_even_if_remote(quartz):
    f = {"remote": True, "busy": True}
    tap = KeyTap(None, "right_control", clock=lambda: 1.0, passthrough=gate(f))
    assert [e.kind for e in flags_event(tap, quartz, RCTRL, FLAG_CTRL | DEV_RCTL)] == [RCTRL_DOWN]
    assert [e.kind for e in flags_event(tap, quartz, RCTRL, 0)] == [RCTRL_UP]


def test_tap_right_shift_and_injected(quartz):
    f = {"remote": True, "busy": False}
    tap = KeyTap(None, "right_control", clock=lambda: 1.0, passthrough=gate(f))
    assert flags_event(tap, quartz, RSHIFT, FLAG_SHIFT | DEV_RSHIFT) == []
    tap2 = KeyTap(None, "right_control", clock=lambda: 1.0, passthrough=gate(f))
    evs = flags_event(tap2, quartz, RSHIFT, FLAG_SHIFT | DEV_RSHIFT, INJECT_MAGIC)
    assert [e.kind for e in evs] == [RSHIFT_DOWN]


# ---- matching ----
def test_is_remote_app():
    apps, titles = ["Jump Desktop", "com.microsoft.rdc.macos"], ["Chrome Remote Desktop"]
    assert is_remote_app("", "jump desktop", "", apps, titles)
    assert is_remote_app("COM.microsoft.rdc.macos", "Windows App", "", apps, titles)
    assert not is_remote_app("com.p5sys.jump.connect", "Jump Desktop Connect", "", apps, titles)  # host side
    assert is_remote_app("com.google.Chrome", "Chrome", "My chrome remote desktop - Chrome", apps, titles)
    assert not is_remote_app("com.apple.TextEdit", "テキストエディット", "x", apps, titles)
    assert not is_remote_app("x", "Jump Desktop", "t", [], [])
    assert not is_remote_app("", "", "", [""], [""])


class FakeFront:
    def __init__(self, cur):
        self.cur = cur

    def current(self):
        return self.cur


def test_remote_checker_reads_title_only_when_needed():
    calls = []

    def title_fn(pid):
        calls.append(pid)
        return "Chrome リモート デスクトップ - Google Chrome"

    front = FakeFront((7, "com.p5sys.jump.mac.viewer", "Jump Desktop"))
    chk = remote_checker(front, ["Jump Desktop"], ["Chrome リモート デスクトップ"], title_fn)
    assert chk() is True and calls == []  # matched by name, no AX call
    front.cur = (8, "com.google.Chrome", "Google Chrome")
    assert chk() is True and calls == [8]
    chk_no_titles = remote_checker(front, ["Jump Desktop"], [], title_fn)
    assert chk_no_titles() is False and calls == [8]  # titles [] -> never read the title
