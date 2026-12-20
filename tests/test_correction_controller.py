import json
import time

from haas_onlink.controller import Controller, State
from haas_onlink.correction import CorrectionLog
from haas_onlink.live_insert import LiveInserter
from haas_onlink.longpress import OTHER_DOWN, RCTRL_UP, RSHIFT_DOWN, RSHIFT_UP, KeyEvent

from tests.test_controller import (
    Clock, FakeGuard, FakeNotifier, FakeRecorder, Typed, feed_audio, long_press, ptt_release,
    ptt_start, stop_press, wait_for,
)

LONG = "表情" + "あ" * 15


class S:
    """Session whose text/final are set by the test."""

    def __init__(self, text="", final=None):
        self.text = text
        self.final = text if final is None else final
        self.pushed = 0

    def push(self, audio):
        self.pushed += 1

    def process(self):
        pass

    def flush(self):
        return self.final


class SEngine:
    def __init__(self, *sessions):
        self.sessions = list(sessions)

    def new_session(self):
        return self.sessions.pop(0)


class CGuard(FakeGuard):
    def __init__(self):
        super().__init__()
        self.key = (1, 2)
        self.caret = (0, 0, 5, 10)
        self.caret_moved = False

    def target_key(self):
        return self.key

    def current_caret(self):
        return self.caret


def make_ctl(engine, guard=None, tmp_path=None, clock=None, window=30, mods=None, **kw):
    typed = Typed()
    mods = [] if mods is None else mods
    clog = CorrectionLog(tmp_path, True, []) if tmp_path is not None else None
    ctl = Controller(
        recorder=FakeRecorder(),
        engine=engine,
        inserter_factory=lambda: LiveInserter(typed, lambda: mods, 10),
        guard=guard or FakeGuard(),
        notifier=FakeNotifier(),
        clock=clock or time.monotonic,
        correction_window_seconds=window,
        correction_log=clog,
        **kw,
    )
    return ctl, ctl._recorder, typed


def rows(tmp_path):
    p = tmp_path / "corrections.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


def shift_down(ctl, t=1.0):
    ctl.handle_event(KeyEvent(RSHIFT_DOWN, False, t))


def shift_up(ctl, t=2.0):
    ctl.handle_event(KeyEvent(RSHIFT_UP, False, t))


def do_correction(ctl, eng, corr, utter):
    """Press right Shift, wait for the correction session to be created, speak, release."""
    n = len(eng.sessions)
    shift_down(ctl)
    assert wait_for(lambda: len(eng.sessions) == n - 1)
    corr.final = corr.text = utter
    shift_up(ctl)


def test_handsfree_correction_backspaces_and_retypes(tmp_path):
    main, corr = S(LONG), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    assert ctl.start_recording()
    assert wait_for(lambda: typed.text == LONG)
    do_correction(ctl, eng, corr, "表情じゃなくて表示")
    assert wait_for(lambda: typed.text == "表示" + "あ" * 15)
    assert typed.calls[-1] == (16, "示" + "あ" * 15)  # beyond max_backspace=10, allowed by 40
    assert any("✎ 表情→表示" in m for s, m in ctl._notifier.states)
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "表示" + "あ" * 15
    assert "(訂正1件)" in ctl._notifier.states[-1][1] or ctl._notifier.states[-1][1].startswith("✓")
    r = rows(tmp_path)
    assert len(r) == 1 and r[0]["applied"] is True and r[0]["mode"] == "handsfree"
    assert r[0]["matched"] == "表情" and r[0]["right"] == "表示"


def test_correction_audio_routing():
    main, corr = S("あいう"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng)
    ctl.start_recording()
    shift_down(ctl)
    assert wait_for(lambda: not eng.sessions)
    import numpy as np

    sent = []
    main.push = lambda a: sent.append(a)
    feed_audio(rec, 2)
    assert wait_for(lambda: corr.pushed >= 2)
    assert wait_for(lambda: len(sent) >= 2)
    assert all(not np.any(a) and len(a) == 1600 for a in sent)  # silence of the same length
    shift_up(ctl)
    ctl.request_stop()
    ctl.wait_idle()


def test_ptt_correction_changes_final_text(tmp_path):
    main, corr = S("今日は表情です"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    ptt_start(ctl, rec, n=0)
    shift_down(ctl)
    assert wait_for(lambda: not eng.sessions)
    corr.text = "表情じゃなくて"
    assert wait_for(lambda: "✎ 表情じゃなくて" in ctl._notifier.texts)
    corr.final = "表情じゃなくて表示"
    shift_up(ctl)
    assert wait_for(lambda: any("✎ 表情→表示" in m for s, m in ctl._notifier.states))
    assert typed.calls == []
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.calls == [(0, "今日は表示です")]
    assert ctl.last_result == "今日は表示です"
    assert rows(tmp_path)[0]["mode"] == "ptt"
    assert "訂正1件" in ctl._notifier.states[-1][1]


def test_ptt_correction_pending_at_stop_is_applied(tmp_path):
    main, corr = S("今日は表情です"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    ptt_start(ctl, rec, n=0)
    shift_down(ctl)
    assert wait_for(lambda: not eng.sessions)
    corr.final = "表情やなくて 表示"
    ptt_release(ctl)  # Shift still held at stop
    assert ctl.wait_idle()
    assert typed.text == "今日は表示です"


def test_correction_only_message(tmp_path):
    main, corr = S("", final=""), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    ptt_start(ctl, rec, n=0)
    shift_down(ctl)
    assert wait_for(lambda: not eng.sessions)
    corr.final = "表情じゃなくて表示"
    ptt_release(ctl)
    assert ctl.wait_idle()
    # nothing to fix -> not found; message is a normal "no result" one
    assert typed.text == "" and rows(tmp_path)[0]["error"] == "not_found"


def test_failures_leave_text_and_log_not_applied(tmp_path):
    for utter, err, msg in [
        ("あいうえお", "parse", "訂正の形が分かりません"),
        ("ほげじゃなくてふが", "not_found", "見つかりません"),
    ]:
        main, corr = S("今日は晴れです"), S()
        eng = SEngine(main, corr)
        ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
        ctl.start_recording()
        assert wait_for(lambda: typed.text == "今日は晴れです")
        do_correction(ctl, eng, corr, utter)
        assert wait_for(lambda: any(msg in m for s, m in ctl._notifier.states))
        stop_press(ctl)
        assert ctl.wait_idle()
        assert typed.text == "今日は晴れです"
        last = rows(tmp_path)[-1]
        assert last["applied"] is False and last["error"] == err


def test_handsfree_rewrite_disabled_refuses(tmp_path):
    main, corr = S("今日は表情です"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "今日は表情です")
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, False))  # user typed
    do_correction(ctl, eng, corr, "表情じゃなくて表示")
    assert wait_for(lambda: any("直接操作" in m for s, m in ctl._notifier.states))
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "今日は表情です"
    r = rows(tmp_path)[0]
    assert r["applied"] is False and r["error"] == "rewrite_disabled"


def test_repeated_rshift_down_and_idle_rshift_ignored():
    main, corr = S("あ"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng)
    shift_down(ctl)  # idle: nothing
    assert ctl._rshift_held is False
    ctl.start_recording()
    shift_down(ctl)
    shift_down(ctl)  # key repeat of a key held since before the recording: not armed
    time.sleep(0.15)
    assert ctl._rshift_held is False and len(eng.sessions) == 1
    shift_up(ctl)
    shift_down(ctl)  # fresh press
    shift_down(ctl)  # repeat
    assert wait_for(lambda: not eng.sessions)
    shift_up(ctl)
    ctl.request_stop()
    assert ctl.wait_idle()


def test_lost_rshift_up_resync():
    main, corr = S("あ"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, rshift_down_fn=lambda: False)
    ctl.start_recording()
    shift_down(ctl)
    for _ in range(3):
        ctl.tick()
    assert ctl._rshift_held is False
    ctl.request_stop()
    ctl.wait_idle()


def test_discard_and_cancel_drop_correction(tmp_path):
    main, corr = S("今日は表情です"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    ptt_start(ctl, rec, n=0)
    shift_down(ctl)
    assert wait_for(lambda: not eng.sessions)
    corr.final = "表情じゃなくて表示"
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, False))  # non-modifier key -> cancel
    assert ctl.wait_idle()
    assert typed.calls == [] and rows(tmp_path) == []
    assert ctl._notifier.states[-1][0] == "cancel"


# ---- carry-over ---------------------------------------------------------
def first_recording(guard, clock, tmp_path, extra=()):
    """Record "今日は表情です" in hands-free; returns (ctl, typed, eng) idle with a carry saved."""
    main1 = S("今日は表情です")
    main2, corr2 = S(""), S()
    eng = SEngine(main1, main2, corr2, *extra)
    ctl, rec, typed = make_ctl(eng, guard=guard, tmp_path=tmp_path, clock=clock)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "今日は表情です")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert ctl._carry is not None
    return ctl, typed, eng


def test_carry_over_fixes_previous_result(tmp_path):
    clock, guard = Clock(), CGuard()
    ctl, typed, eng = first_recording(guard, clock, tmp_path)
    clock.t = 10.0
    n = len(typed.calls)
    assert ctl.start_recording()
    assert ctl._prefix == "今日は表情です"
    assert wait_for(lambda: ctl._edit is not None and ctl._inserter.typed == "今日は表情です")
    assert len(typed.calls) == n  # seeding sent nothing
    corr = eng.sessions[0]
    do_correction(ctl, eng, corr, "表情じゃなくて表示")
    assert wait_for(lambda: typed.text == "今日は表示です")
    assert typed.calls[n:] == [(3, "示です")]
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "今日は表示です"
    r = rows(tmp_path)[0]
    assert r["in_previous"] is True and r["applied"] is True
    assert "訂正しました" in ctl._notifier.states[-1][1]


def test_carry_rejected_cases(tmp_path):
    def check(mutate):
        clock, guard = Clock(), CGuard()
        ctl, typed, eng = first_recording(guard, clock, tmp_path)
        mutate(ctl, clock, guard)
        assert ctl.start_recording()
        assert ctl._prefix == ""
        assert ctl._carry is None
        ctl.request_stop()
        ctl.wait_idle()

    check(lambda ctl, clock, g: setattr(clock, "t", 31.0))  # expired
    check(lambda ctl, clock, g: setattr(g, "caret", (0, 0, 9, 10)))  # caret moved
    check(lambda ctl, clock, g: setattr(g, "key", (1, 3)))  # target changed
    check(lambda ctl, clock, g: setattr(g, "caret", None))  # caret unknown
    check(lambda ctl, clock, g: ctl.handle_event(KeyEvent(OTHER_DOWN, False, 5.0, False)))  # typed while idle


def test_modifier_while_idle_keeps_carry_and_window_zero_disables(tmp_path):
    clock, guard = Clock(), CGuard()
    ctl, typed, eng = first_recording(guard, clock, tmp_path)
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 5.0, True))
    assert ctl._carry is not None
    main, corr = S(""), S()
    ctl2, rec, typed2 = make_ctl(SEngine(S("あ")), guard=CGuard(), window=0)
    ctl2.start_recording()
    stop_press(ctl2)
    ctl2.wait_idle()
    assert ctl2._carry is None


def test_guard_without_identity_disables_carry():
    ctl, rec, typed = make_ctl(SEngine(S("あ")))
    ctl.start_recording()
    stop_press(ctl)
    ctl.wait_idle()
    assert ctl._carry is None


def test_discard_keeps_carry(tmp_path):
    clock, guard = Clock(), CGuard()
    ctl, typed, eng = first_recording(guard, clock, tmp_path)
    carry = ctl._carry
    long_press(ctl, 20.0, release=False)
    assert wait_for(lambda: ctl._prefix == "今日は表情です")
    ctl.handle_event(KeyEvent(RCTRL_UP, False, 20.05))  # tap -> discard
    assert ctl.wait_idle()
    assert ctl._carry is carry


def test_cancel_by_typing_drops_carry(tmp_path):
    clock, guard = Clock(), CGuard()
    ctl, typed, eng = first_recording(guard, clock, tmp_path)
    ptt_start(ctl, ctl._recorder, n=0)
    assert ctl._prefix == "今日は表情です"
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, False))  # real key: cancel + field changed
    assert ctl.wait_idle()
    assert ctl._carry is None


# ---- review regressions ---------------------------------------------------
def test_blocked_rewrite_is_undone_not_appended(tmp_path):
    main, corr = S("表情です"), S()
    eng = SEngine(main, corr)
    mods = []
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path, mods=mods)
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "表情です")
    mods.append("RSHIFT")  # insertion is held while Shift is down
    do_correction(ctl, eng, corr, "表情じゃなくて表示画面")
    assert wait_for(lambda: any("✎" in m for s, m in ctl._notifier.states))
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, False))  # user types before it is sent
    assert wait_for(lambda: any("直接操作" in m for s, m in ctl._notifier.states))
    main.text = main.final = "表情です今日"
    mods.clear()
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "表情です今日"  # aligned append, no garbage
    rs = rows(tmp_path)
    assert len(rs) == 1 and rs[0]["applied"] is False and rs[0]["error"] == "rewrite_disabled"


def test_ptt_user_typed_after_release_undoes_prefix_correction(tmp_path):
    clock, guard = Clock(), CGuard()
    ctl, typed, eng = first_recording(guard, clock, tmp_path)
    corr = eng.sessions[1]
    ptt_start(ctl, ctl._recorder, n=0)
    do_correction(ctl, eng, corr, "表情じゃなくて表示")
    assert wait_for(lambda: any("✎" in m for s, m in ctl._notifier.states))
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, True))  # modifier only: fine
    ctl._user_typed.set()  # (a real key would cancel PTT; simulate the flag after the fact)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.text == "今日は表情です"
    assert rows(tmp_path)[-1]["error"] == "rewrite_disabled"


def test_carry_correction_result_accounting(tmp_path):
    clock, guard = Clock(), CGuard()
    ctl, typed, eng = first_recording(guard, clock, tmp_path)
    main2, corr2 = eng.sessions
    main2.text = main2.final = "続き"
    clock.t = 5.0
    ctl.start_recording()
    do_correction(ctl, eng, corr2, "表情じゃなくて表示")
    assert wait_for(lambda: typed.text == "今日は表示です続き")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert ctl.last_result == "続き" and ctl._notifier.last == "続き"
    assert ctl._notifier.states[-1][1] == "✓ 2文字を挿入(訂正1件)"


def test_empty_recording_keeps_carry(tmp_path):
    clock, guard = Clock(), CGuard()
    ctl, typed, eng = first_recording(guard, clock, tmp_path)
    ctl.start_recording()
    stop_press(ctl)
    assert ctl.wait_idle()
    assert ctl._notifier.states[-1][1] == "認識結果なし"
    assert ctl._carry is not None


def test_carry_not_saved_if_user_types_during_save(tmp_path):
    holder = {}

    def sleep(sec):
        if sec == 0.05 and holder:
            holder["ctl"]._user_typed.set()

    guard = CGuard()
    ctl, rec, typed = make_ctl(SEngine(S("あいう")), guard=guard, tmp_path=tmp_path, sleep=sleep)
    holder["ctl"] = ctl
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "あいう")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert ctl._carry is None


def test_ptt_rebuilds_corrections_on_flushed_text(tmp_path):
    # live text differs from the flushed text (extra "、"); the pair is re-applied to the final one
    main, corr = S("今日は表情", final="今日は、表情です"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    ptt_start(ctl, rec, n=0)
    do_correction(ctl, eng, corr, "表情じゃなくて表示")
    assert wait_for(lambda: any("✎ 表情→表示" in m for s, m in ctl._notifier.states))
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.calls == [(0, "今日は、表示です")]
    assert ctl.last_result == "今日は、表示です"


def test_ptt_rebuild_falls_back_when_pair_not_found(tmp_path):
    main, corr = S("今日は表情です", final="全然別の文"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng, tmp_path=tmp_path)
    ptt_start(ctl, rec, n=0)
    do_correction(ctl, eng, corr, "表情じゃなくて表示")
    assert wait_for(lambda: any("✎ 表情→表示" in m for s, m in ctl._notifier.states))
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.text == "今日は表示です全然別の文"  # incremental buffer kept


def test_handsfree_holds_diff_while_correction_active():
    # Swallowed right Shift is invisible to the physical modifier check (mods stays empty),
    # so the controller itself must hold the diff while the correction is armed.
    main, corr = S("あいう"), S()
    eng = SEngine(main, corr)
    ctl, rec, typed = make_ctl(eng)
    assert ctl.start_recording()
    assert wait_for(lambda: typed.text == "あいう")
    shift_down(ctl)
    assert wait_for(lambda: not eng.sessions)
    main.text = "あいうえお"
    time.sleep(0.4)
    assert typed.text == "あいう"  # held while right Shift is down
    corr.final = corr.text = "あいう"
    shift_up(ctl)
    assert wait_for(lambda: typed.text == "あいうえお")  # sent after release
    ctl.request_stop()
    assert ctl.wait_idle()
