import time

from haas_onlink.ime import ImeSession
from test_controller import (
    BlockedSender, FakeEngine, FakeGuard, State, feed_audio, make, stop_press, wait_for,
)


class FakeIme:
    def __init__(self, opened=True, fail=False):
        self.opened, self.fail = opened, fail
        self.log = []

    def get_open(self, hwnd):
        if self.fail:
            raise RuntimeError("ime down")
        return self.opened

    def set_open(self, hwnd, v):
        self.log.append((hwnd, v))
        if self.fail:
            raise RuntimeError("ime down")
        self.opened = v
        return True


def guard():
    g = FakeGuard()
    g.target_hwnd = 77
    return g


def test_closes_at_start_and_restores_at_end():
    ime = FakeIme(True)
    ctl, rec, typed = make(guard=guard(), ime=ime)
    feed_audio(rec, 2)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "こんにちは")
    assert ime.opened is False
    stop_press(ctl)
    assert ctl.wait_idle()
    assert ime.opened is True
    assert ime.log[0] == (77, False) and ime.log[-1] == (77, True)


def test_already_off_does_nothing():
    ime = FakeIme(False)
    ctl, rec, typed = make(guard=guard(), ime=ime)
    feed_audio(rec, 2)
    ctl.start_recording()
    wait_for(lambda: typed.text == "こんにちは")
    stop_press(ctl)
    ctl.wait_idle()
    assert ime.log == [] and ime.opened is False


def test_recloses_if_reopened_midsession():
    ime = FakeIme(True)
    ctl, rec, typed = make(guard=guard(), ime=ime)
    feed_audio(rec, 1)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "こん")
    ime.opened = True  # user toggled it back on
    feed_audio(rec, 1)
    assert wait_for(lambda: typed.text == "こんにちは")
    assert ime.log.count((77, False)) >= 2
    stop_press(ctl)
    ctl.wait_idle()
    assert ime.opened is True


def test_restore_on_error_path():
    ime = FakeIme(True)

    class Boom(FakeEngine):
        pass

    ctl, rec, typed = make(guard=guard(), ime=ime, sender=BlockedSender())
    feed_audio(rec, 2)
    ctl.start_recording()
    assert ctl.wait_idle()  # blocked path
    assert ime.opened is True and ctl.state == State.IDLE


def test_restore_on_session_error():
    ime = FakeIme(True)
    ctl, rec, typed = make(guard=guard(), ime=ime)

    def bad_update(*a, **k):
        raise RuntimeError("x")

    feed_audio(rec, 1)
    orig = ctl._inserter_factory

    def factory():
        ins = orig()
        ins.update = bad_update
        return ins

    ctl._inserter_factory = factory
    ctl.start_recording()
    assert ctl.wait_idle()
    assert State.ERROR in ctl.history and ime.opened is True


def test_restore_on_focus_change_to_original_hwnd():
    ime = FakeIme(True)
    g = guard()
    ctl, rec, typed = make(guard=g, ime=ime)
    feed_audio(rec, 1)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "こん")
    g.target_hwnd = 999  # focus moved; restore must still go to the captured window
    g.check_result = (False, "changed")
    assert ctl.wait_idle()
    assert ime.log[-1] == (77, True) and all(h == 77 for h, _ in ime.log)


def test_ime_failure_does_not_break_recording():
    ime = FakeIme(True, fail=True)
    ctl, rec, typed = make(guard=guard(), ime=ime)
    feed_audio(rec, 2)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "こんにちは")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "こんにちは世界" and ctl.state == State.IDLE


def test_session_restore_uses_settle_sleep():
    ime = FakeIme(True)
    s = ImeSession(ime, lambda: 5)
    s.begin()
    slept = []
    s.restore(slept.append)
    assert slept == [0.05] and ime.opened is True
    s.restore(slept.append)  # idempotent
    assert len(slept) == 1
