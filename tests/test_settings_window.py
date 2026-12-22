"""Settings window, its pure helpers, setting saves and the menu (no microphone, no model).

The window is built but never put on screen (show() is not called with a real window)."""

import os
import threading

import numpy as np
import pytest

from haas_onlink import settings_window as sw
from haas_onlink.config import load_config, save_config_value
from haas_onlink.settings_window import SettingsWindow, level_percent, measure_speed, speed_verdict


# ---- speed verdict / level / measure ----
def test_verdict_preview_on_is_fast():
    on, off, advice = speed_verdict(10.0, 6.0, 0.3, 1.0)
    assert on == pytest.approx(0.3) and off == 1.0
    assert "表示オンのまま" in advice


def test_verdict_preview_on_slow_and_off_faster():
    on, off, advice = speed_verdict(10.0, 14.0, 0.5, 2.0)
    assert on == pytest.approx(4.5) and off == 2.0
    assert "表示オフがおすすめ" in advice


def test_verdict_similar():
    assert "大きな差はありません" in speed_verdict(10.0, 12.0, 0.2, 2.3)[2]


def test_verdict_boundary_is_ok():
    assert "表示オンのまま" in speed_verdict(10.0, 11.0, 0.5, 0.1)[2]  # exactly 1.5 s


def test_level_percent():
    assert level_percent(np.zeros(800, dtype=np.float32)) == 0.0
    assert level_percent(np.zeros(0, dtype=np.float32)) == 0.0
    assert level_percent(np.ones(800, dtype=np.float32)) == 100.0
    assert level_percent(np.full(800, 10 ** (-30 / 20), dtype=np.float32)) == pytest.approx(50.0, abs=0.1)


class FakeSession:
    def __init__(self):
        self.pushed = []

    def push(self, audio):
        self.pushed.append(len(audio))

    def process(self):
        pass

    def flush(self):
        return ""


class FakeEngine:
    def __init__(self):
        self.offline_ready = False
        self.session = FakeSession()
        self.transcribed = []

    def new_session(self):
        self.session = FakeSession()
        return self.session

    def prepare_offline(self):
        self.offline_ready = True

    def transcribe(self, audio):
        self.transcribed.append(len(audio))
        return "テスト"


def test_measure_speed_streams_in_blocks_and_prepares_once():
    engine = FakeEngine()
    r = measure_speed(engine, np.zeros(4000, dtype=np.float32))
    assert engine.session.pushed == [1600, 1600, 800]
    assert r["prepared"] is True and r["text"] == "テスト"
    assert set(r) >= {"compute", "flush", "offline", "prepare"}
    assert measure_speed(engine, np.zeros(1600, dtype=np.float32))["prepared"] is False


def test_vocab_choices_and_selection():
    rows = sw.vocab_choices(3.0)
    assert [t for t, _, _ in rows] == ["自動(標準)", "弱め", "強め", "かなり強め"]
    assert sw.vocab_selected(3.0) == 2
    rows = sw.vocab_choices(2.5)
    assert rows[0] == ("カスタム (2.5)", None, False) and sw.vocab_selected(2.5) == 0


# ---- saving settings ----
def test_save_bool_string_and_number(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('# 自分の設定\nhold_key = "right_control"\nvocab_alpha = 0.0\n', encoding="utf-8")
    save_config_value("live_preview", False, p)
    save_config_value("hold_key", "right_option", p)
    save_config_value("panel_position", "top-center", p)
    save_config_value("vocab_alpha", 3, p)
    save_config_value("tap_ms", 300, p)  # an integer setting stays an integer
    out = p.read_text(encoding="utf-8")
    assert out.startswith('# 自分の設定\nhold_key = "right_option"\nvocab_alpha = 3.0\n')
    assert "live_preview = false\n" in out and 'panel_position = "top-center"\n' in out
    assert "tap_ms = 300\n" in out
    cfg = load_config(p)
    assert cfg.hold_key == "right_option" and cfg.vocab_alpha == 3.0 and cfg.tap_ms == 300
    assert cfg.panel_position == "top-center"
    save_config_value("live_preview", True, p)
    assert "live_preview = true\n" in p.read_text(encoding="utf-8")


def test_save_keeps_crlf(tmp_path):
    p = tmp_path / "config.toml"
    p.write_bytes(b'hold_key = "right_command"\r\ntap_ms = 200\r\n')
    save_config_value("hold_key", "right_control", p)
    assert p.read_bytes() == b'hold_key = "right_control"\r\ntap_ms = 200\r\n'


def test_save_refuses_unsafe_strings(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('hold_key = "right_command"\n', encoding="utf-8")
    for bad in ('a"b', "a\\b", "a\nb"):
        with pytest.raises(ValueError):
            save_config_value("hold_key", bad, p)
    assert p.read_text(encoding="utf-8") == 'hold_key = "right_command"\n'


# ---- menu ----
def test_menu_order():
    from haas_onlink.app import menu_entries

    entries = menu_entries(*(object() for _ in range(7)))
    assert [e[0] for e in entries if e is not None] == [
        "誤変換辞書…", "設定…", "最後の結果をコピー", "訂正データのフォルダを開く", "ログフォルダを開く",
        "ログイン時に自動で起動", "終了"]


# ---- own app is never asked over AX ----
def test_ax_probe_skips_own_app(monkeypatch):
    from haas_onlink.focus import AxProbe

    probe = AxProbe()
    monkeypatch.setattr(probe, "_front_pid_ax", lambda: os.getpid())
    asked = []
    monkeypatch.setattr(probe._A, "AXUIElementCreateApplication", lambda pid: asked.append(pid))
    t = probe.target()
    assert t.pid == os.getpid() and t.element is None and asked == []
    assert probe.is_secure_field(t.element) is False and probe.caret(t.element) is None


# ---- window ----
class FakeRecorder:
    def __init__(self, chunks=None):
        self.chunks = list(chunks or [])
        self.started = 0
        self.stopped = 0

    def start(self):
        self.started += 1

    def read(self, timeout=0):
        return self.chunks.pop(0) if self.chunks else None

    def stop(self):
        self.stopped += 1


class Harness:
    def __init__(self, monkeypatch, refuse_key=False, live=True):
        from AppKit import NSApplication

        NSApplication.sharedApplication()
        monkeypatch.setattr(sw, "_activate_app", lambda: None)
        self.values = {"vocab": 2.0, "key": "right_control", "position": "bottom-center", "live": live}
        self.calls = []
        self.idle = True
        self.now = 0.0
        self.ui_calls = []
        self.recorders = []
        self.engine = FakeEngine()
        self.opened_config = 0
        self.next_chunks = []

        def pair(key, refuse=False):
            def set_(v):
                self.calls.append((key, v))
                if refuse:
                    return "⚠ 録音中は録音キーを変更できません"
                self.values[key] = v
                return None

            return (lambda: self.values[key]), set_

        def recorder():
            rec = FakeRecorder(self.next_chunks)
            self.recorders.append(rec)
            return rec

        def open_config():
            self.opened_config += 1

        self.win = SettingsWindow(
            vocab_strength=pair("vocab"), hold_key=pair("key", refuse=refuse_key),
            panel_position=pair("position"), live_preview=pair("live"), open_config=open_config,
            engine=self.engine, is_idle=lambda: self.idle, engine_ready=lambda: True,
            run_on_ui=self.ui_calls.append, recorder_factory=recorder,
            device_name_fn=lambda: "テストマイク", clock=lambda: self.now)
        self.win._build()  # never on screen
        self.win.refresh()


def test_window_shows_and_applies_settings(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    assert w.vocab_popup.titleOfSelectedItem() == "カスタム (2)"
    assert not w.vocab_popup.itemAtIndex_(0).isEnabled()
    assert w.hold_popup.titleOfSelectedItem() == "右Control"
    assert w.position_popup.titleOfSelectedItem() == "画面の下中央"
    assert w.live_check.state() == 1
    assert w.device_label.stringValue() == "使っているマイク: テストマイク"

    w.vocab_popup.selectItemWithTitle_("かなり強め")
    w.vocab_changed()
    assert ("vocab", 5.0) in h.calls and w.vocab_popup.titleOfSelectedItem() == "かなり強め"
    assert w.vocab_popup.numberOfItems() == 4  # the custom row is gone

    w.hold_popup.selectItemWithTitle_("右Option")
    w.hold_key_changed()
    assert ("key", "right_option") in h.calls and w.hold_popup.titleOfSelectedItem() == "右Option"

    w.position_popup.selectItemWithTitle_("画面の上中央")
    w.position_changed()
    assert ("position", "top-center") in h.calls

    w.live_check.setState_(0)
    w.live_changed()
    assert ("live", False) in h.calls and w.live_check.state() == 0

    w.open_config()
    assert h.opened_config == 1


def test_refused_hold_key_snaps_back_with_reason(monkeypatch):
    h = Harness(monkeypatch, refuse_key=True)
    w = h.win
    w.hold_popup.selectItemWithTitle_("右Command")
    w.hold_key_changed()
    assert ("key", "right_command") in h.calls
    assert w.hold_popup.titleOfSelectedItem() == "右Control"  # shows what is in effect
    assert "録音中" in w.settings_message.stringValue()


def test_window_without_live_preview_row(monkeypatch):
    from AppKit import NSApplication

    NSApplication.sharedApplication()
    w = SettingsWindow(
        vocab_strength=(lambda: 0.0, lambda v: None), hold_key=(lambda: "right_command", lambda v: None),
        panel_position=(lambda: "bottom-center", lambda v: None), open_config=lambda: None,
        engine=FakeEngine(), is_idle=lambda: True, engine_ready=lambda: True, run_on_ui=lambda fn: fn(),
        device_name_fn=lambda: "x")
    w._build()
    w.refresh()
    assert w.live_check is None


def test_show_is_single_window(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    first = w._win
    shown = []
    monkeypatch.setattr(sw, "_activate_app", lambda: shown.append("activate"))

    class FakeWin:  # stand-in so nothing appears on screen
        def makeKeyAndOrderFront_(self, sender):
            shown.append("front")

        def orderFrontRegardless(self):
            shown.append("top")

        def close(self):
            w.closed()

    w._win = FakeWin()
    w.show()
    w.show()
    assert shown == ["activate", "front", "top"] * 2
    assert isinstance(w._win, FakeWin)  # reused, not rebuilt
    first.close()


def test_mic_check_meter_timeout_and_close(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    loud = np.ones(800, dtype=np.float32)
    h.next_chunks = [loud]
    w.toggle_mic()
    rec = h.recorders[-1]
    assert rec.started == 1 and w.mic_button.title() == "停止" and w._timer is not None
    w._poll()
    assert w.level.doubleValue() == 100.0
    h.now = sw.MIC_CHECK_SECONDS + 0.1
    w._poll()
    assert rec.stopped == 1 and w._mic is None and w.mic_button.title() == "開始"
    assert w._timer is None  # nothing left to poll

    h.now = 0.0
    w.toggle_mic()
    rec = h.recorders[-1]
    w.toggle_mic()  # 停止
    assert rec.stopped == 1

    w.toggle_mic()
    rec = h.recorders[-1]
    w.close()  # closing the window closes the microphone
    assert rec.stopped == 1 and not w.is_open


def test_mic_check_stops_when_recording_starts(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    w.toggle_mic()
    rec = h.recorders[-1]
    h.idle = False
    w._poll()
    assert rec.stopped == 1 and "録音が始まった" in w.mic_message.stringValue()
    w.toggle_mic()  # not while recording
    assert len(h.recorders) == 1 and "開始できません" in w.mic_message.stringValue()
    w.close()


def test_speed_check_measures_and_reports(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    h.next_chunks = [np.zeros(16000, dtype=np.float32) for _ in range(3)]  # 3 s
    w.start_speed()
    rec = h.recorders[-1]
    assert not w.speed_button.isEnabled() and w.speed_stop_button.isEnabled()
    h.now = 1.0
    w._poll()
    assert "残り 10 秒" in w.speed_message.stringValue() or "残り 9 秒" in w.speed_message.stringValue()
    done = threading.Event()
    orig = w._measure

    def measure(audio, duration):
        orig(audio, duration)
        done.set()

    monkeypatch.setattr(w, "_measure", measure)
    h.now = sw.SPEED_SECONDS + 0.1
    w._poll()  # time is up
    assert rec.stopped == 1
    assert done.wait(5)
    assert h.engine.transcribed == [48000]
    h.ui_calls.pop()()  # back on the main thread
    msg = w.speed_message.stringValue()
    assert "話した長さ 3.0 秒" in msg and "表示オン" in msg and "表示オフ" in msg
    assert sw.PREPARE_NOTE in msg  # first one-shot run prepared the recognizer
    assert w.speed_text.string() == "テスト" and w.speed_button.isEnabled()
    w.close()


def test_speed_check_too_short_and_stop_button(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    h.next_chunks = [np.zeros(16000, dtype=np.float32)]  # 1 s
    w.start_speed()
    w.finish_speed()  # 途中で止める
    assert h.recorders[-1].stopped == 1
    assert "短すぎます" in w.speed_message.stringValue() and w.speed_button.isEnabled()
    assert h.engine.transcribed == []
    w.close()


def test_speed_check_aborts_when_recording_starts(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    h.next_chunks = [np.zeros(16000, dtype=np.float32) for _ in range(5)]
    w.start_speed()
    h.idle = False
    w._poll()
    assert h.recorders[-1].stopped == 1
    assert w.speed_message.stringValue() == sw.RECORDING_STARTED
    assert h.engine.transcribed == [] and w.speed_button.isEnabled()
    h.idle = True
    w.start_speed()
    h.idle = False
    w.finish_speed()  # pressing stop after recording started also aborts
    assert w.speed_message.stringValue() == sw.RECORDING_STARTED
    w.close()


def test_closing_window_stops_speed_recording(monkeypatch):
    h = Harness(monkeypatch)
    w = h.win
    w.start_speed()
    w.close()
    assert h.recorders[-1].stopped == 1 and w._speed is None
