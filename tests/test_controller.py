import queue
import time

import numpy as np

from haas_onlink.controller import Controller, State
from haas_onlink.live_insert import LiveInserter
from haas_onlink.longpress import OTHER_DOWN, RCTRL_DOWN, RCTRL_UP, KeyEvent


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FakeRecorder:
    def __init__(self, clock=None, step=0.0):
        self.q = queue.Queue()
        self.open = False
        self.starts = 0
        self.clock, self.step = clock, step

    def start(self):
        self.open = True
        self.starts += 1

    def stop(self):
        self.open = False

    def read(self, timeout=0.05):
        if self.clock is not None:
            self.clock.t += self.step
        try:
            return self.q.get(timeout=timeout) if timeout > 0 else self.q.get_nowait()
        except queue.Empty:
            return None


class FakeSession:
    def __init__(self, script, final):
        self.script, self.final = list(script), final
        self.text = ""

    def push(self, audio):
        if self.script:
            self.text = self.script.pop(0)

    def process(self):
        pass

    def flush(self):
        return self.final


class FakeEngine:
    def __init__(self, script=("こん", "こんにちは"), final="こんにちは世界", fail=False):
        self.script, self.final, self.fail = script, final, fail

    def new_session(self):
        if self.fail:
            raise RuntimeError("boom")
        return FakeSession(self.script, self.final)


class FakeGuard:
    def __init__(self, begin=(True, "ok")):
        self.begin_result = begin
        self.check_result = (True, "ok")
        self.forced = []
        self.final_result = None  # result for force=True checks, if different

    def begin(self):
        return self.begin_result

    def check(self, force=False):
        self.forced.append(force)
        if force and self.final_result is not None:
            return self.final_result
        return self.check_result


class FakeNotifier:
    def __init__(self):
        self.states, self.texts, self.last = [], [], None

    def set_state(self, s, m):
        self.states.append((s, m))

    def set_text(self, t):
        self.texts.append(t)

    def set_last_result(self, t):
        self.last = t


class Typed:
    def __init__(self):
        self.calls = []
        self.text = ""

    def __call__(self, bs, t):
        self.calls.append((bs, t))
        self.text = self.text[: len(self.text) - bs] + t


def make(engine=None, guard=None, recorder=None, clock=None, sender=None, **kw):
    typed = sender or Typed()
    rec = recorder or FakeRecorder()
    ctl = Controller(
        recorder=rec,
        engine=engine or FakeEngine(),
        inserter_factory=lambda: LiveInserter(typed, lambda: [], 10),
        guard=guard or FakeGuard(),
        notifier=FakeNotifier(),
        clock=clock or time.monotonic,
        **kw,
    )
    return ctl, rec, typed


def feed_audio(rec, n=2):
    for _ in range(n):
        rec.q.put(np.zeros(1600, dtype=np.float32))


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


def long_press(ctl, t0=0.0, release=True):
    """PTT: key down (starts instantly); release=True also releases after 0.5 s."""
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, t0))
    if release:
        ctl.handle_event(KeyEvent(RCTRL_UP, False, t0 + 0.5))


def double_tap(ctl, t0=0.0):
    for t in (t0, t0 + 0.2):
        ctl.handle_event(KeyEvent(RCTRL_DOWN, False, t))
        ctl.handle_event(KeyEvent(RCTRL_UP, False, t + 0.08))


def stop_press(ctl, t0=10.0):
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, t0))
    ctl.handle_event(KeyEvent(RCTRL_UP, False, t0 + 0.1))


def test_start_live_insert_stop_idle_and_no_restart():
    ctl, rec, typed = make()
    double_tap(ctl)
    feed_audio(rec)
    assert ctl.state == State.RECORDING
    assert wait_for(lambda: typed.text == "こんにちは")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert ctl.state == State.IDLE
    assert typed.text == "こんにちは世界"
    assert not rec.open
    assert ctl.last_result == "こんにちは世界"
    # no auto restart: nothing starts without a new long press
    time.sleep(0.2)
    ctl.tick(100.0)
    assert rec.starts == 3 and ctl.state == State.IDLE  # 2 discarded PTT starts + 1 hands-free




def test_max_duration_auto_stop():
    clock = Clock()
    rec = FakeRecorder(clock, step=1.0)
    ctl, rec, typed = make(recorder=rec, clock=clock, max_record_seconds=5)
    assert ctl.start_recording()
    assert ctl.wait_idle()
    assert ctl.state == State.IDLE and not rec.open
    assert typed.text == "こんにちは世界"
    assert rec.starts == 1


def test_focus_change_stops_and_keeps_remainder():
    guard = FakeGuard()
    ctl, rec, typed = make(guard=guard)
    feed_audio(rec, 1)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "こん")
    guard.check_result = (False, "changed")
    assert ctl.wait_idle()
    assert typed.text == "こん"  # remainder not inserted
    assert ctl.last_result == "にちは世界"
    assert not rec.open and ctl.state == State.IDLE


def test_password_refuses_start():
    ctl, rec, typed = make(guard=FakeGuard((False, "password")))
    assert ctl.start_recording() is False
    assert rec.starts == 0 and ctl.state == State.IDLE
    assert ctl._notifier.states[-1][0] == "warn"


def test_not_ready_refuses():
    ctl, rec, _ = make(engine_ready=False)
    assert ctl.start_recording() is False and rec.starts == 0


def test_engine_exception_goes_error_then_idle_and_closes_mic():
    ctl, rec, typed = make(engine=FakeEngine(fail=True))
    assert ctl.start_recording()
    assert ctl.wait_idle()
    assert State.ERROR in ctl.history
    assert ctl.state == State.IDLE
    assert not rec.open
    assert any(s == "error" for s, _ in ctl._notifier.states)
    assert ctl.start_recording()  # recoverable
    ctl.wait_idle()


def test_user_typing_disables_rewrite():
    engine = FakeEngine(script=("今日は早く", "今日は速く"), final="今日は速く")
    ctl, rec, typed = make(engine=engine)
    feed_audio(rec, 1)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "今日は早く")
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, False))
    feed_audio(rec, 1)
    time.sleep(0.2)
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "今日は早く"  # no backspace rewrite after physical typing


class BlockedSender(Typed):
    def __call__(self, bs, t):
        raise OSError("blocked")


def test_input_blocked_goes_to_last_result_and_idle():
    ctl, rec, typed = make(sender=BlockedSender())
    feed_audio(rec, 2)
    ctl.start_recording()
    assert ctl.wait_idle()
    assert ctl.state == State.IDLE and not rec.open
    assert ctl.last_result == "こんにちは世界"
    kind, msg = ctl._notifier.states[-1]
    assert kind == "warn" and "入力を送れませんでした" in msg


class BoomNotifier(FakeNotifier):
    def set_state(self, s, m):
        if s in ("idle", "warn", "error"):
            raise RuntimeError("ui exploded")
        super().set_state(s, m)


def test_notifier_raising_still_ends_idle_not_recording():
    typed = Typed()
    ctl = Controller(
        recorder=FakeRecorder(), engine=FakeEngine(),
        inserter_factory=lambda: LiveInserter(typed, lambda: [], 10),
        guard=FakeGuard(), notifier=BoomNotifier(),
    )
    assert ctl.start_recording()
    ctl.request_stop()
    assert ctl.wait_idle()
    assert ctl.state == State.IDLE
    assert ctl._detector.recording is False
    # and a failing engine too
    ctl2 = Controller(
        recorder=FakeRecorder(), engine=FakeEngine(fail=True),
        inserter_factory=lambda: LiveInserter(typed, lambda: [], 10),
        guard=FakeGuard(), notifier=BoomNotifier(),
    )
    ctl2.start_recording()
    assert ctl2.wait_idle()
    assert ctl2.state == State.IDLE and ctl2._detector.recording is False


def test_lost_rctrl_up_resync_allows_next_press():
    ctl, rec, _ = make(rctrl_down_fn=lambda: False)
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))  # PTT starts instantly
    for i in range(4):
        ctl.tick(0.01 * (i + 1))  # OS says up -> treated as a quick release = tap discard
    assert ctl.state == State.IDLE and rec.starts == 1 and not rec.open
    long_press(ctl, 5.0, release=False)  # a new press works (the detector was resynced)
    assert ctl.state == State.RECORDING
    ctl.request_stop()
    ctl.wait_idle()


def test_final_insert_uses_forced_password_check():
    guard = FakeGuard()
    ctl, rec, typed = make(guard=guard)
    feed_audio(rec, 1)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "こん")
    guard.final_result = (False, "password")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert True in guard.forced
    assert typed.text == "こん"  # final remainder withheld
    assert ctl.last_result == "にちは世界"


def test_password_check_failed_stops_insertion():
    guard = FakeGuard()
    ctl, rec, typed = make(guard=guard)
    feed_audio(rec, 1)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "こん")
    guard.check_result = (False, "password_check_failed")
    assert ctl.wait_idle()
    assert typed.text == "こん"
    assert ctl._notifier.states[-1][0] == "warn"


def test_long_press_during_finalizing_warns():
    ctl, rec, _ = make()
    ctl._state = State.FINALIZING
    long_press(ctl, 50.0, release=False)
    assert ctl._notifier.states[-1] == ("warn", "確定処理中です。しばらくお待ちください")
    assert rec.starts == 0


def test_long_press_event_path_during_finalizing():
    # detector must not be stuck in "recording" while finalizing
    import threading
    gate = threading.Event()

    class SlowSession(FakeSession):
        def flush(self):
            gate.wait(3)
            return super().flush()

    class SlowEngine(FakeEngine):
        def new_session(self):
            return SlowSession(self.script, self.final)

    ctl, rec, _ = make(engine=SlowEngine())
    ctl.start_recording()
    stop_press(ctl)
    assert wait_for(lambda: ctl.state == State.FINALIZING)
    long_press(ctl, 20.0, release=False)
    assert ctl._notifier.states[-1][0] == "warn"
    assert rec.starts == 1
    gate.set()
    ctl.wait_idle()


def test_thread_start_failure_rolls_back(monkeypatch):
    import threading
    ctl, rec, _ = make()

    def boom(self):
        raise RuntimeError("no threads")

    monkeypatch.setattr(threading.Thread, "start", boom)
    assert ctl.start_recording() is False
    assert ctl.state == State.IDLE and ctl._detector.recording is False
    assert ctl._notifier.states[-1][0] == "error"


def ptt_start(ctl, rec, n=2, t0=0.0):
    feed_audio(rec, n)
    long_press(ctl, t0, release=False)
    assert ctl.state == State.RECORDING and ctl._mode == "ptt"


def ptt_release(ctl, t=10.0):
    ctl.handle_event(KeyEvent(RCTRL_UP, False, t))


def test_ptt_no_live_insert_then_single_final_insert():
    ctl, rec, typed = make(guard=FakeGuard())
    ptt_start(ctl, rec)
    assert wait_for(lambda: ctl._notifier.texts and ctl._notifier.texts[-1] == "こんにちは")
    time.sleep(0.2)
    assert typed.calls == []  # nothing inserted while held
    assert [m for s, m in ctl._notifier.states if s == "recording"][0].startswith("● 録音中(離すと入力)")
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.calls == [(0, "こんにちは世界")]
    assert ctl.state == State.IDLE and not rec.open
    assert ctl.last_result == "こんにちは世界"
    time.sleep(0.1)
    ctl.tick(100.0)
    assert rec.starts == 1  # no auto restart


def test_ptt_modifier_key_does_not_cancel():
    ctl, rec, typed = make()
    ptt_start(ctl, rec)
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, True))
    time.sleep(0.1)
    assert ctl.state == State.RECORDING
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.text == "こんにちは世界"


def test_ptt_focus_change_keeps_result():
    g = FakeGuard()
    ctl, rec, typed = make(guard=g)
    ptt_start(ctl, rec)
    g.check_result = (False, "changed")
    assert ctl.wait_idle()
    assert typed.calls == []
    assert ctl.last_result == "こんにちは世界"
    assert ctl._notifier.states[-1][0] == "warn"


def test_ptt_final_insert_waits_for_modifiers():
    typed = Typed()
    mods = ["LSHIFT"]
    ctl = Controller(
        recorder=FakeRecorder(), engine=FakeEngine(),
        inserter_factory=lambda: LiveInserter(typed, lambda: mods, 10),
        guard=FakeGuard(), notifier=FakeNotifier(),
    )
    ptt_start(ctl, ctl._recorder)
    ptt_release(ctl)
    time.sleep(0.2)
    assert typed.calls == []
    mods.clear()
    assert ctl.wait_idle()
    assert typed.calls == [(0, "こんにちは世界")]


def test_ptt_final_forced_check_and_ime():
    g = FakeGuard()
    g.final_result = (False, "password")
    ctl, rec, typed = make(guard=g)
    ptt_start(ctl, rec)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert True in g.forced and typed.calls == []
    assert ctl.last_result == "こんにちは世界"


def test_handsfree_status_text():
    ctl, rec, typed = make()
    double_tap(ctl)
    assert wait_for(lambda: any(s == "recording" for s, _ in ctl._notifier.states))
    assert [m for s, m in ctl._notifier.states if s == "recording"][-1] == "● ハンズフリー録音中(右Commandで停止)"
    ctl.request_stop()
    ctl.wait_idle()


def test_ptt_lost_key_up_ends_recording():
    ctl, rec, typed = make(rctrl_down_fn=lambda: False)
    ptt_start(ctl, rec)
    for i in range(4):
        ctl.tick(1.0 + 0.02 * i)
    assert ctl.wait_idle()
    assert typed.text == "こんにちは世界"


def test_ptt_tap_discards_without_flush_or_insert():
    flushed = []

    class Sess(FakeSession):
        def flush(self):
            flushed.append(1)
            return super().flush()

    class Eng(FakeEngine):
        def new_session(self):
            return Sess(self.script, self.final)

    ctl, rec, typed = make(engine=Eng())
    feed_audio(rec, 2)
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))
    assert ctl.state == State.RECORDING
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 0.1))
    assert ctl.state == State.IDLE  # synchronous enough: no waiting needed
    assert typed.calls == [] and flushed == [] and ctl.last_result == ""
    assert not rec.open
    assert ctl._notifier.states[-1] == ("hidden", "")
    assert State.FINALIZING not in ctl.history


def test_ptt_hold_inserts_on_release():
    ctl, rec, typed = make()
    feed_audio(rec, 2)
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 0.4))
    assert ctl.wait_idle()
    assert typed.calls == [(0, "こんにちは世界")]


def test_non_modifier_key_cancels():
    ctl, rec, typed = make()
    feed_audio(rec, 2)
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 0.1, False))
    assert ctl.state == State.IDLE
    assert ctl._notifier.states[-1] == ("cancel", "キャンセルしました")
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 0.5))
    assert typed.calls == [] and ctl.last_result == "" and not rec.open and rec.starts == 1


def test_double_tap_within_window_starts_handsfree_inserting_live():
    ctl, rec, typed = make()
    for t in (0.0, 0.3):
        ctl.handle_event(KeyEvent(RCTRL_DOWN, False, t))
        ctl.handle_event(KeyEvent(RCTRL_UP, False, t + 0.08))
    assert ctl.state == State.RECORDING and ctl._mode == "handsfree"
    assert rec.starts == 3  # two PTT starts (discarded) + hands-free
    feed_audio(rec, 2)
    assert wait_for(lambda: typed.text == "こんにちは")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "こんにちは世界"


def test_slow_double_tap_is_two_discards():
    ctl, rec, typed = make()
    for t in (0.0, 0.8):
        ctl.handle_event(KeyEvent(RCTRL_DOWN, False, t))
        ctl.handle_event(KeyEvent(RCTRL_UP, False, t + 0.08))
        assert ctl.state == State.IDLE
    assert rec.starts == 2 and typed.calls == []


def test_tap_then_hold_is_ptt_and_inserts():
    ctl, rec, typed = make()
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 0.08))
    feed_audio(rec, 2)
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.3))
    assert ctl._mode == "ptt"
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 0.9))
    assert ctl.wait_idle()
    assert typed.calls == [(0, "こんにちは世界")]


def test_handsfree_stop_tap_does_not_chain():
    ctl, rec, typed = make()
    ctl.start_recording()  # hands-free
    feed_audio(rec, 2)
    assert wait_for(lambda: typed.text == "こんにちは")
    stop_press(ctl, 10.0)
    assert ctl.wait_idle()
    starts = rec.starts
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 10.4))  # one tap right after the stop
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 10.48))
    assert ctl.state == State.IDLE
    assert ctl._mode != "handsfree" or rec.starts == starts + 1


def test_mic_ready_status_only_after_recorder_start():
    import threading

    gate = threading.Event()

    class SlowRec(FakeRecorder):
        def start(self):
            gate.wait(3)
            super().start()

    rec = SlowRec()
    ctl, rec, typed = make(recorder=rec)
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))
    time.sleep(0.15)
    assert not any(s == "recording" for s, _ in ctl._notifier.states)
    gate.set()
    assert wait_for(lambda: any(s == "recording" for s, _ in ctl._notifier.states))
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 0.5))
    assert ctl.wait_idle()


def test_recorder_start_failure_error_then_idle_mic_closed():
    class BadRec(FakeRecorder):
        def start(self):
            raise OSError("no mic")

    ctl, rec, typed = make(recorder=BadRec())
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))
    assert ctl.wait_idle()
    assert State.ERROR in ctl.history and ctl.state == State.IDLE and not rec.open
    assert not any(s == "recording" for s, _ in ctl._notifier.states)
    assert ctl._notifier.states[-1][0] == "error"


def test_guard_refusal_warns_once_per_press():
    ctl, rec, _ = make(guard=FakeGuard((False, "password")))
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.0))
    ctl.handle_event(KeyEvent(RCTRL_DOWN, False, 0.03))  # auto-repeat
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 0.5))
    assert [s for s, _ in ctl._notifier.states].count("warn") == 1 and rec.starts == 0
