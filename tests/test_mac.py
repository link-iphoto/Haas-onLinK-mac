"""Mac platform layer: key tap translation, input sender, focus guard, input source, app helpers."""

import io

import Quartz as Q
import pytest

from haas_onlink import app, keyhook, mac_input
from haas_onlink.focus import (
    CHANGED, NO_TARGET, OK, PASSWORD, PASSWORD_CHECK_FAILED, SECURE_INPUT, FocusGuard, Target,
)
from haas_onlink.ime import ImeSession, MacIme
from haas_onlink.keyhook import (
    DEV_LCMD, DEV_RCMD, DEV_RSHIFT, FLAG_CAPS, FLAG_CMD, FLAG_SHIFT, INJECT_MAGIC, KeyTap,
    decode_modifier,
)
from haas_onlink.longpress import OTHER_DOWN, RCTRL_DOWN, RCTRL_UP, RSHIFT_DOWN, RSHIFT_UP


# ---- decode_modifier ----
def test_side_bits_decide():
    assert decode_modifier(54, FLAG_CMD | DEV_RCMD, False) is True
    assert decode_modifier(54, 0, True) is False
    # left Command still held, right released
    assert decode_modifier(54, FLAG_CMD | DEV_LCMD, True) is False


def test_generic_only_toggles():  # remote input without left/right bits
    assert decode_modifier(54, FLAG_CMD, False) is True
    assert decode_modifier(54, FLAG_CMD, True) is False


def test_caps_and_unknown():
    assert decode_modifier(57, FLAG_CAPS, False) is True
    assert decode_modifier(0, 0, False) is None


# ---- KeyTap.translate ----
def tap(hold="right_command"):
    return KeyTap(None, hold, clock=lambda: 1.0)


def kinds(evs):
    return [(e.kind, e.injected, e.is_modifier) for e in evs]


def test_hold_key_down_up_and_repeat():
    t = tap()
    fc = Q.kCGEventFlagsChanged
    assert kinds(t.translate(fc, 54, FLAG_CMD | DEV_RCMD, 0)) == [(RCTRL_DOWN, False, False)]
    assert t.translate(fc, 54, FLAG_CMD | DEV_RCMD, 0) == []  # same state again
    assert kinds(t.translate(fc, 54, 0, 0)) == [(RCTRL_UP, False, False)]


def test_left_command_is_other_modifier():
    t = tap()
    assert kinds(t.translate(Q.kCGEventFlagsChanged, 55, FLAG_CMD | DEV_LCMD, 0)) == [
        (OTHER_DOWN, False, True)
    ]
    assert t.translate(Q.kCGEventFlagsChanged, 55, 0, 0) == []


def test_right_shift_and_keydown_and_injected():
    t = tap()
    assert kinds(t.translate(Q.kCGEventFlagsChanged, 60, FLAG_SHIFT | DEV_RSHIFT, 0)) == [
        (RSHIFT_DOWN, False, False)
    ]
    assert kinds(t.translate(Q.kCGEventFlagsChanged, 60, 0, 0)) == [(RSHIFT_UP, False, False)]
    assert kinds(t.translate(Q.kCGEventKeyDown, 0, 0, 0)) == [(OTHER_DOWN, False, False)]
    assert kinds(t.translate(Q.kCGEventKeyDown, 0, 0, INJECT_MAGIC)) == [(OTHER_DOWN, True, False)]


def test_right_option_as_hold_key():
    t = tap("right_option")
    assert kinds(t.translate(Q.kCGEventFlagsChanged, 61, 0x80000 | 0x40, 0)) == [
        (RCTRL_DOWN, False, False)
    ]
    assert kinds(t.translate(Q.kCGEventFlagsChanged, 54, FLAG_CMD | DEV_RCMD, 0)) == [
        (OTHER_DOWN, False, True)
    ]


# ---- input sender ----
def test_held_modifiers():
    assert mac_input.held_modifiers(0) == []
    assert mac_input.held_modifiers(FLAG_CMD | DEV_RCMD) == ["RCOMMAND"]
    assert mac_input.held_modifiers(FLAG_SHIFT) == ["SHIFT"]  # no side bits
    assert mac_input.held_modifiers(FLAG_CAPS) == []  # caps lock is not "held"


def test_build_ops_and_utf16():
    assert mac_input.build_ops(2, "a😀") == [("bs", ""), ("bs", ""), ("ch", "a"), ("ch", "😀")]
    assert len(mac_input.utf16_units("😀")) == 2


def test_send_edit_stops_when_modifier_pressed(monkeypatch):
    s = mac_input.QuartzSender.__new__(mac_input.QuartzSender)
    posted = []
    monkeypatch.setattr(s, "_post", lambda op, ch: posted.append((op, ch)), raising=False)
    monkeypatch.setattr(mac_input.time, "sleep", lambda x: None)
    assert s.send_edit(1, "abc", modifiers=lambda: []) == (1, 3)
    posted.clear()
    text = "あ" * 40
    assert s.send_edit(0, text, modifiers=lambda: ["SHIFT"]) == (0, 16)  # first chunk only


# ---- focus guard ----
class FakeProbe:
    def __init__(self, target=Target(10, "el"), secure_field=False, caret=(5, 5, 1, 10)):
        self.t, self.secure_field, self.c = target, secure_field, caret
        self.fail = False

    def target(self):
        if self.fail:
            raise RuntimeError("ax down")
        return self.t

    def is_secure_field(self, el):
        return self.secure_field

    def caret(self, el):
        return self.c


def guard(probe, secure=False):
    return FocusGuard(password_interval=0.0, probe=probe, secure_fn=lambda: secure)


def test_begin_ok_and_target_pid():
    g = guard(FakeProbe())
    assert g.begin() == (True, OK) and g.target_hwnd == 10


def test_begin_refuses_password_secure_and_no_target():
    assert guard(FakeProbe(secure_field=True)).begin() == (False, PASSWORD)
    assert guard(FakeProbe(), secure=True).begin() == (False, SECURE_INPUT)
    assert guard(FakeProbe(target=None)).begin() == (False, NO_TARGET)


def test_secure_check_error_fails_closed():
    def boom():
        raise RuntimeError("x")

    g = FocusGuard(password_interval=0.0, probe=FakeProbe(), secure_fn=boom)
    assert g.begin() == (False, PASSWORD)
    g = guard(FakeProbe())
    g.begin()
    g._secure = boom
    assert g.check() == (False, PASSWORD_CHECK_FAILED)


def test_app_without_focused_element_is_allowed():
    p = FakeProbe(target=Target(10, None), caret=None)
    g = guard(p)
    assert g.begin() == (True, OK)
    assert g.check() == (True, OK)
    p.t = Target(11, None)
    assert g.check() == (False, CHANGED)


def test_check_detects_change_and_caret_move():
    p = FakeProbe()
    g = guard(p)
    g.begin()
    p.c = (20, 5, 1, 10)  # moved right (our typing): fine
    assert g.check() == (True, OK) and not g.caret_moved
    p.c = (3, 5, 1, 10)  # moved left
    g.check()
    assert g.caret_moved
    p.t = Target(10, "other")
    assert g.check() == (False, CHANGED)
    p.fail = True
    assert g.check() == (False, PASSWORD_CHECK_FAILED)


def test_target_key_compares_elements():
    p = FakeProbe()
    g = guard(p)
    k1 = g.target_key()
    assert k1 == g.target_key()
    p.t = Target(10, "other")
    assert k1 != g.target_key()


# ---- input source ----
class FakeTis:
    k_id, k_type, layout_type = "id", "type", "TISTypeKeyboardLayout"

    def __init__(self, cur="ja"):
        self.cur = cur
        self.released = []

    def prop(self, src, key):
        if key == "type":
            return self.layout_type if src in ("abc", "us") else "TISTypeKeyboardInputMode"
        return src

    def current(self):
        return self.cur

    def ascii_layout(self):
        return "abc"

    def select(self, src):
        self.cur = src
        return True

    def release(self, src):
        self.released.append(src)


def run_direct(fn):
    return fn()


def test_ime_switches_to_ascii_and_restores():
    tis = FakeTis("ja")
    ime = MacIme(tis, run_direct)
    s = ImeSession(ime, lambda: 10)
    s.begin()
    assert tis.cur == "abc" and s.changed
    tis.cur = "ja"  # the user switched back mid-session
    s.ensure_closed()
    assert tis.cur == "abc"
    s.restore(sleep=lambda x: None)
    assert tis.cur == "ja"


def test_ime_leaves_plain_layout_alone():
    tis = FakeTis("us")
    ime = MacIme(tis, run_direct)
    s = ImeSession(ime, lambda: 10)
    s.begin()
    assert tis.cur == "us" and not s.changed


def test_ime_errors_never_raise():
    def broken(fn):
        raise TimeoutError("main thread busy")

    ime = MacIme(FakeTis(), broken)
    assert ime.get_open(1) is None and ime.set_open(1, False) is False


# ---- app helpers ----
def test_physical_key_trusts_tap_until_seen(monkeypatch):
    state = {"down": False}
    monkeypatch.setattr(keyhook, "key_is_down", lambda code: state["down"])
    monkeypatch.setattr(keyhook, "modifier_flags", lambda: 0)
    pk = app.PhysicalKey(54, DEV_RCMD)
    assert pk() is True  # never seen down: cannot tell, keep recording
    state["down"] = True
    assert pk() is True
    state["down"] = False
    assert pk() is False  # reliable now


@pytest.mark.parametrize("label", ["right_command", "right_option", "right_control"])
def test_key_labels(label):
    assert app.KEY_LABELS[label].startswith("右")


def test_right_control_as_hold_key():
    t = tap("right_control")
    assert kinds(t.translate(Q.kCGEventFlagsChanged, 62, 0x40000 | 0x2000, 0)) == [
        (RCTRL_DOWN, False, False)
    ]
    assert kinds(t.translate(Q.kCGEventFlagsChanged, 62, 0, 0)) == [(RCTRL_UP, False, False)]
    assert app.KEY_LABELS["right_control"] == "右Control"



def test_quit_on_q_calls_back_once():
    import io

    called = []
    app._quit_on_q(lambda: called.append(1), io.StringIO("hello\nq\nq\n"))
    assert called == [1]


def test_discard_does_not_deadlock_with_main_thread_calls():
    """Main thread joins the worker while the worker waits for a main-thread call (IME)."""
    import threading
    import time

    from haas_onlink import ime
    from haas_onlink.controller import Controller

    result = {}

    def worker():
        t0 = time.monotonic()
        try:
            result["v"] = ime.on_main(lambda: "ok", timeout=2.0)
        except Exception as e:  # pragma: no cover
            result["v"] = e
        result["dt"] = time.monotonic() - t0

    c = Controller.__new__(Controller)  # only _join is exercised
    c._while_waiting = ime.run_main_tasks
    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.05)  # worker is now waiting for the main thread (no run loop runs in tests)
    c._join(t, 2.0)
    assert result["v"] == "ok" and result["dt"] < 0.5


def test_permission_next_action_order():
    from haas_onlink.permissions import MIC_DENIED, MIC_GRANTED, MIC_UNDETERMINED, next_action

    assert next_action(False, False, MIC_UNDETERMINED, set()) == "ax"
    assert next_action(False, False, MIC_UNDETERMINED, {"ax"}) == "wait"
    assert next_action(True, False, MIC_UNDETERMINED, {"ax"}) == "listen"
    assert next_action(True, False, MIC_UNDETERMINED, {"ax", "listen"}) == "wait"
    assert next_action(True, True, MIC_UNDETERMINED, {"ax", "listen"}) == "mic"
    assert next_action(True, True, MIC_UNDETERMINED, {"ax", "listen", "mic"}) == "wait"
    assert next_action(True, True, MIC_GRANTED, set()) == "done"
    assert next_action(True, True, MIC_DENIED, set()) == "done"  # can be switched on later


def test_permission_window_walks_through_and_finishes():
    from AppKit import NSApplication

    from haas_onlink import permissions as perm

    app = NSApplication.sharedApplication()
    st = {"ax": False, "listen": False, "mic": perm.MIC_UNDETERMINED}
    asked, opened = [], []
    w = perm.PermissionWindow(
        app,
        status_fns={k: (lambda k=k: st[k]) for k in st},
        requests={"ax": lambda: asked.append("ax"), "listen": lambda: asked.append("listen"),
                  "mic": lambda cb=None: asked.append("mic")},
        opener=opened.append,
        login_fn=lambda cmd: perm.LOGIN_UNAVAILABLE,
    )
    w.build()  # not shown
    w.tick()
    w.tick()
    assert asked == ["ax"] and opened == ["ax"]  # asked once, then waits
    st["ax"] = True
    w.tick()
    assert asked == ["ax", "listen"] and opened == ["ax", "listen"]
    st["listen"] = True
    w.tick()
    assert asked[-1] == "mic" and w.result is None
    st["mic"] = perm.MIC_GRANTED
    w.tick()
    assert w.ready and w.result is None  # waits for 「始める」 so the user can pick open-at-login
    assert not w._login_cb.isEnabled()  # not started from the .app


def test_permission_window_login_checkbox():
    from AppKit import NSApplication

    from haas_onlink import permissions as perm

    calls = []
    state = {"v": perm.LOGIN_DISABLED}

    def login(cmd):
        calls.append(cmd)
        if cmd == "on":
            state["v"] = perm.LOGIN_APPROVAL
        elif cmd == "off":
            state["v"] = perm.LOGIN_DISABLED
        return state["v"]

    w = perm.PermissionWindow(NSApplication.sharedApplication(),
                              status_fns={"ax": lambda: True, "listen": lambda: True, "mic": lambda: "granted"},
                              requests={}, opener=lambda k: None, login_fn=login)
    w.build()
    assert w._login_cb.isEnabled() and w._login_cb.state() == 0
    w.toggle_login(True)
    assert calls[-2:] == ["on", "settings"] and "オン" in w._login_note.stringValue()
    w.toggle_login(False)
    assert calls[-1] == "off"


def test_login_item_parses_launcher_output(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from haas_onlink import permissions as perm

    assert perm.login_item("status") == perm.LOGIN_UNAVAILABLE  # not inside the .app
    exe = tmp_path / "Haas-onLinK"
    exe.write_text("")
    monkeypatch.setenv(perm.APP_ENV, "1")
    monkeypatch.setenv("HAAS_ONLINK_APP_EXE", str(exe))
    seen = []

    def runner(args, out="enabled\n", rc=0):
        seen.append(args)
        return SimpleNamespace(stdout=out, returncode=rc)

    assert perm.login_item("on", runner) == perm.LOGIN_ENABLED and seen[-1] == [str(exe), "--login-item", "on"]
    assert perm.login_item("status", lambda a: runner(a, "not_found\n")) == perm.LOGIN_DISABLED
    with pytest.raises(RuntimeError, match="nope"):
        perm.login_item("on", lambda a: runner(a, "error:nope\n", 1))
