"""live_preview=False: push-to-talk records only and recognizes once on release."""

import time

import numpy as np

from haas_onlink.asr import HaasStreamEngine
from haas_onlink.config import Config, load_config, save_config_value
from haas_onlink.controller import State
from haas_onlink.longpress import OTHER_DOWN, KeyEvent

from tests.test_controller import (
    Clock, double_tap, feed_audio, ptt_release, ptt_start, stop_press, wait_for,
)
from tests.test_correction_controller import (
    CGuard, S, do_correction, make_ctl, rows, shift_down, shift_up,
)


class OfflineEngine:
    """transcribe() returns the queued results in order; streaming sessions are counted."""

    def __init__(self, *results, fail_at=None):
        self.results = list(results)
        self.fail_at = fail_at
        self.calls = []
        self.created = 0

    def new_session(self):
        self.created += 1
        return S("ながれ")

    def transcribe(self, audio):
        self.calls.append(np.array(audio))
        if self.fail_at == len(self.calls):
            raise RuntimeError("boom")
        return self.results.pop(0)


def off(engine, **kw):
    return make_ctl(engine, live_preview=False, **kw)


def chunk(value, n=1600):
    return np.full(n, value, dtype=np.float32)


def put(rec, value):
    rec.q.put(chunk(value))
    assert wait_for(rec.q.empty)
    time.sleep(0.02)


def press_shift(ctl):
    shift_down(ctl)
    assert wait_for(lambda: ctl._notifier.texts[-1:] == ["✎ 訂正の言葉を聞いています"])


def release_shift(ctl):
    n = len(ctl._notifier.states)
    shift_up(ctl)
    assert wait_for(
        lambda: ("recording", "✎ 訂正は離した時に反映します") in ctl._notifier.states[n:])


def test_config_default_and_override(tmp_path):
    assert Config().live_preview is True
    p = tmp_path / "config.toml"
    p.write_text("live_preview = false\n", encoding="utf-8")
    assert load_config(p).live_preview is False


def test_save_config_bool_append_and_replace(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('mode = "intended"\n', encoding="utf-8")
    save_config_value("live_preview", False, p)
    assert "live_preview = false" in p.read_text(encoding="utf-8")
    assert load_config(p).live_preview is False
    save_config_value("live_preview", True, p)
    text = p.read_text(encoding="utf-8")
    assert "live_preview = true" in text and text.count("live_preview") == 1
    assert load_config(p).live_preview is True


def test_ptt_records_then_recognizes_once():
    eng = OfflineEngine("こんにちは世界")
    ctl, rec, typed = off(eng)
    ptt_start(ctl, rec, n=0)
    put(rec, 0.1)
    put(rec, 0.2)
    assert eng.calls == [] and eng.created == 0 and typed.calls == []
    assert not any(ctl._notifier.texts)
    assert ("recording", "● 録音中(離すと入力)") in ctl._notifier.states
    rec.q.put(chunk(0.3))  # still queued at release: must be included
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert eng.created == 0 and len(eng.calls) == 1
    assert np.array_equal(eng.calls[0], np.concatenate([chunk(0.1), chunk(0.2), chunk(0.3)]))
    assert typed.calls == [(0, "こんにちは世界")]
    assert ctl.last_result == "こんにちは世界"
    assert ctl._notifier.states[-1][1] == "✓ 7文字を挿入"


def test_correction_applied_on_release(tmp_path):
    eng = OfflineEngine("今日は表情です", "表情じゃなくて表示")
    ctl, rec, typed = off(eng, tmp_path=tmp_path)
    ptt_start(ctl, rec, n=0)
    put(rec, 0.1)
    press_shift(ctl)
    put(rec, 0.5)
    release_shift(ctl)
    put(rec, 0.2)
    assert eng.calls == [] and eng.created == 0
    ptt_release(ctl)
    assert ctl.wait_idle()
    main, seg = eng.calls
    assert np.array_equal(main, np.concatenate([chunk(0.1), chunk(0), chunk(0.2)]))
    assert np.array_equal(seg, chunk(0.5))
    assert typed.calls == [(0, "今日は表示です")]
    assert rows(tmp_path)[0]["applied"] is True
    assert "訂正1件" in ctl._notifier.states[-1][1]


def test_two_corrections_in_order_and_pending_at_stop():
    eng = OfflineEngine("表情と機会", "表情じゃなくて表示", "機会じゃなくて機械")
    ctl, rec, typed = off(eng)
    ptt_start(ctl, rec, n=0)
    press_shift(ctl)
    put(rec, 0.5)
    release_shift(ctl)
    press_shift(ctl)
    rec.q.put(chunk(0.7))
    ptt_release(ctl)  # Shift still held at stop
    assert ctl.wait_idle()
    assert [float(c.max()) for c in eng.calls[1:]] == [0.5, np.float32(0.7)]
    assert typed.text == "表示と機械"
    assert "訂正2件" in ctl._notifier.states[-1][1]


def test_carry_over_correction():
    clock, guard = Clock(), CGuard()
    eng = OfflineEngine("今日は表情です", "", "表情じゃなくて表示")
    ctl, rec, typed = off(eng, guard=guard, clock=clock)
    ptt_start(ctl, rec, n=0)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert ctl._carry is not None
    clock.t = 5.0
    ptt_start(ctl, rec, n=0)
    press_shift(ctl)
    put(rec, 0.5)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.text == "今日は表示です"
    assert typed.calls[-1] == (3, "示です")
    assert "訂正しました" in ctl._notifier.states[-1][1]


def test_transcribe_failure_falls_back_to_streaming():
    eng = OfflineEngine(fail_at=1)
    ctl, rec, typed = off(eng)
    ptt_start(ctl, rec, n=0)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert State.ERROR not in ctl.history
    assert eng.created == 1  # the same audio went through a streaming session instead
    assert typed.text == "ながれ" and not rec.open


def test_correction_transcribe_failure_keeps_main_text():
    eng = OfflineEngine("本文です", fail_at=2)
    ctl, rec, typed = off(eng)
    ptt_start(ctl, rec, n=0)
    press_shift(ctl)
    put(rec, 0.5)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert State.ERROR not in ctl.history
    assert typed.text == "本文です" and ctl.last_result == "本文です"
    assert "訂正の言葉を認識できませんでした" in ctl._notifier.states[-1][1]


def test_cancel_does_not_recognize():
    eng = OfflineEngine()
    ctl, rec, typed = off(eng)
    ptt_start(ctl, rec, n=0)
    ctl.handle_event(KeyEvent(OTHER_DOWN, False, 1.0, False))
    assert ctl.wait_idle()
    assert eng.calls == [] and typed.calls == []


def test_handsfree_ignores_live_preview():
    eng = OfflineEngine()
    ctl, rec, typed = off(eng)
    double_tap(ctl)
    feed_audio(rec)
    assert wait_for(lambda: typed.text == "ながれ")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert eng.calls == [] and eng.created >= 1


def test_set_live_preview_applies_to_next_recording():
    eng = OfflineEngine("あ")
    ctl, rec, typed = make_ctl(eng)
    assert ctl.live_preview is True
    ctl.set_live_preview(False)
    ptt_start(ctl, rec, n=0)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert eng.created == 0 and typed.text == "あ"


class _Tr:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def transcribe(self, x, mode=None, vocabulary=None):
        self.calls.append(len(x))
        if self.fail:
            raise RuntimeError("boom")
        return "ok"


def test_engine_offline_wrapper():
    eng = HaasStreamEngine("x", "y")
    eng.prepare_offline()  # not loaded: logged, never raises
    assert eng.offline_ready is False
    eng._tr = tr = _Tr()
    assert eng.transcribe(np.zeros(1599)) == "" and tr.calls == []
    eng.prepare_offline()
    eng.prepare_offline()
    assert eng.offline_ready and tr.calls == [8000]
    assert eng.transcribe(np.zeros(1600)) == "ok"
    eng2 = HaasStreamEngine("x", "y")
    eng2._tr = _Tr(fail=True)
    eng2.prepare_offline()
    assert eng2.offline_ready is False


def test_one_shot_failure_falls_back_to_streaming():
    from haas_onlink.controller import Controller

    calls = []

    class Sess:
        def __init__(self):
            self.n = 0
        def push(self, a):
            self.n += len(a)
        def process(self):
            pass
        def flush(self):
            calls.append(self.n)
            return "ストリームで認識"

    class Eng:
        def transcribe(self, audio):
            raise MemoryError("no room for the offline encoder")
        def new_session(self):
            return Sess()

    ctl = Controller.__new__(Controller)
    ctl._engine = Eng()
    assert ctl._transcribe_or_stream(np.zeros(4000, np.float32)) == "ストリームで認識"
    assert calls == [4000]


def test_prepare_offline_runs_once_at_a_time():
    import threading

    eng = HaasStreamEngine("x", "y")
    started, release = threading.Event(), threading.Event()

    class SlowTr:
        def __init__(self):
            self.calls = 0

        def transcribe(self, x, mode=None, vocabulary=None):
            self.calls += 1
            started.set()
            release.wait(2)
            return ""

    eng._tr = tr = SlowTr()
    t = threading.Thread(target=eng.prepare_offline)
    t.start()
    assert started.wait(2)
    eng.prepare_offline()  # another preparation is running: returns at once
    release.set()
    t.join(2)
    assert tr.calls == 1 and eng.offline_ready


def test_abort_records_nothing_and_does_not_recognize():
    eng = OfflineEngine()
    ctl, rec, typed = off(eng)
    ptt_start(ctl, rec, n=0)
    put(rec, 0.1)
    ctl.request_stop("abort")
    assert ctl.wait_idle()
    assert eng.calls == [] and typed.calls == [] and not rec.open
