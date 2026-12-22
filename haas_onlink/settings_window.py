"""Settings window with operation checks (AppKit). Main thread only, except the speed-check worker.

Upper part 「設定」: each change applies at once (the setter saves config.toml).
Lower part 「動作チェック」: microphone level meter, a text box to try dictation into, and a speed
check that recommends live preview on or off.

The microphone is open only while a check runs; it is closed when the check ends, when recording
starts, when the window closes and when the app quits (close()). Audio is never saved, and the
recognized text of the speed check is shown in the window only (never logged).

Setters given to the window are (get, set) pairs. set(value) returns None, or a message to show
(a refusal or a save failure); the window then shows what get() reports, so a refused change
snaps back.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import numpy as np

from .audio import TARGET_RATE, Recorder
from .config import HOLD_KEY_LABELS, HOLD_KEYS, PANEL_POSITION_LABELS

log = logging.getLogger("haas_onlink.settings_window")

TITLE = "設定 - Haas-onLinK"
W = 560
PAD = 18
POLL_SECONDS = 0.05
MIC_CHECK_SECONDS = 15.0
SPEED_SECONDS = 10.0
SPEED_MIN_SECONDS = 2.0
STREAM_BLOCK = 1600  # 0.1 s at 16 kHz
ON_OK_SECONDS = 1.5

LIVE_HINT = "オフにすると、長押し録音は離した時にまとめて認識します(性能の低いPC向け。ハンズフリーは常にオン)"
INPUT_HINT = "ここをクリックしてから、録音キーで話してみてください。文字がここに入れば OK です"
CONFIG_HINT = "ほかの項目は設定ファイルで変えられます。保存したら Haas-onLinK を終了して起動し直すと反映されます"
PREPARE_NOTE = "表示オフの認識は、初めて使うときに準備が約1秒かかり、メモリを約0.6GB多く使います(アプリを終了するまで)"
BUSY_NOTE = "測定中に録音すると結果が遅く出ます"
RECORDING_STARTED = "録音が始まったため、測定を止めました"


# ---- pure helpers (tested) ----
def speed_verdict(duration: float, stream_compute: float, flush: float, offline: float) -> tuple[float, float, str]:
    """(wait with preview on, wait with preview off, recommendation), in seconds after release.

    Live recognition runs while you speak, so only the part of the computation that exceeds the
    speech is waited for, plus the final flush.
    """
    on = max(0.0, stream_compute - duration) + flush
    off = offline
    if on <= ON_OK_SECONDS:
        advice = "この Mac は表示オンのままで大丈夫です"
    elif off < on:
        advice = "表示オフがおすすめです(上の「話しながら文字を表示する」をオフに)"
    else:
        advice = "どちらでも大きな差はありません"
    return on, off, advice


def level_percent(chunk: np.ndarray) -> float:
    """RMS level of an audio block, -60..0 dBFS mapped to 0..100."""
    rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64)))) if len(chunk) else 0.0
    db = 20.0 * np.log10(max(rms, 1e-9))
    return float(min(100.0, max(0.0, (db + 60.0) / 60.0 * 100.0)))


def measure_speed(engine, audio: np.ndarray) -> dict:
    """Time streaming and one-shot recognition of the same audio. Runs on a worker thread.

    compute: streaming computation over the whole audio; flush: the final flush;
    offline: one-shot recognition (the first-time preparation is measured apart, not included).
    """
    session = engine.new_session()
    compute = 0.0
    for i in range(0, len(audio), STREAM_BLOCK):
        t0 = time.perf_counter()
        session.push(audio[i:i + STREAM_BLOCK])
        session.process()
        compute += time.perf_counter() - t0
    t0 = time.perf_counter()
    session.flush()
    flush = time.perf_counter() - t0
    prepared = False
    prepare = 0.0
    if not engine.offline_ready:
        t0 = time.perf_counter()
        engine.prepare_offline()
        prepare = time.perf_counter() - t0
        log.info("speed check: offline recognizer prepared in %.2fs", prepare)
        prepared = True
    t0 = time.perf_counter()
    text = engine.transcribe(audio)
    offline = time.perf_counter() - t0
    return {"compute": compute, "flush": flush, "offline": offline, "prepared": prepared,
            "prepare": prepare, "text": text}


def vocab_choices(value: float) -> list[tuple[str, float | None, bool]]:
    """(title, alpha, enabled) of the 語彙の効き popup; a disabled 「カスタム (x)」 first when the
    value is none of the levels (same rows as the former submenu)."""
    from .ui import VOCAB_STRENGTH_LEVELS, strength_menu_state

    levels = dict(VOCAB_STRENGTH_LEVELS)
    return [(title, levels.get(title), enabled) for title, _checked, enabled in strength_menu_state(value)]


def vocab_selected(value: float) -> int:
    """Index of the popup row that shows `value`."""
    from .ui import strength_menu_state

    return next(i for i, (_t, checked, _e) in enumerate(strength_menu_state(value)) if checked)


# ---- AppKit ----
def _classes():
    """(flipped view class, controller class), defined once per process."""
    import objc
    from AppKit import NSView
    from Foundation import NSObject

    try:
        return objc.lookUpClass("HaasFlippedView"), objc.lookUpClass("HaasSettingsController")
    except objc.nosuchclass_error:
        pass

    class HaasFlippedView(NSView):
        def isFlipped(self):
            return True

    class HaasSettingsController(NSObject):
        def initWithOwner_(self, owner):
            self = objc.super(HaasSettingsController, self).init()
            if self is None:
                return None
            self.owner = owner
            return self

        @objc.python_method
        def _safe(self, fn, *args):
            try:
                fn(*args)
            except Exception:
                log.exception("settings window action failed")

        def vocabChanged_(self, sender):
            self._safe(self.owner.vocab_changed)

        def holdKeyChanged_(self, sender):
            self._safe(self.owner.hold_key_changed)

        def positionChanged_(self, sender):
            self._safe(self.owner.position_changed)

        def liveChanged_(self, sender):
            self._safe(self.owner.live_changed)

        def openConfig_(self, sender):
            self._safe(self.owner.open_config)

        def micToggle_(self, sender):
            self._safe(self.owner.toggle_mic)

        def clearInput_(self, sender):
            self._safe(self.owner.clear_input)

        def speedStart_(self, sender):
            self._safe(self.owner.start_speed)

        def speedStop_(self, sender):
            self._safe(self.owner.finish_speed)

        def windowWillClose_(self, note):
            self._safe(self.owner.closed)

    return HaasFlippedView, HaasSettingsController


def _activate_app() -> None:
    from .misdict_window import activate_app

    activate_app()


def _default_device_name() -> str:
    return Recorder().device_name()


class SettingsWindow:
    def __init__(
        self,
        *,
        vocab_strength: tuple[Callable[[], float], Callable[[float], str | None]],
        hold_key: tuple[Callable[[], str], Callable[[str], str | None]],
        panel_position: tuple[Callable[[], str], Callable[[str], str | None]],
        open_config: Callable[[], None],
        engine,
        is_idle: Callable[[], bool],
        engine_ready: Callable[[], bool],
        run_on_ui: Callable[[Callable[[], None]], None],
        live_preview: tuple[Callable[[], bool], Callable[[bool], str | None]] | None = None,
        recorder_factory: Callable[[], object] = lambda: Recorder(block_ms=50),
        device_name_fn: Callable[[], str] = _default_device_name,
        positions: list[tuple[str, str]] | None = None,
        clock=time.monotonic,
    ):
        self._vocab = vocab_strength
        self._hold = hold_key
        self._position = panel_position
        self._live = live_preview
        self._open_config = open_config
        self._engine = engine
        self._is_idle = is_idle
        self._engine_ready = engine_ready
        self._run_on_ui = run_on_ui
        self._recorder_factory = recorder_factory
        self._device_name_fn = device_name_fn
        self._positions = list(positions or PANEL_POSITION_LABELS)
        self._clock = clock
        self._win = None
        self._ctl = None
        self._timer = None
        self._vocab_rows: list[tuple[str, float | None, bool]] = []
        self._mic = None  # recorder while the microphone check runs
        self._mic_until = 0.0
        self._speed = None  # recorder while the speed check records
        self._speed_t0 = 0.0
        self._speed_chunks: list = []
        self._computing = False  # worker running (survives closing the window)

    # ---- public (main thread) ----
    @property
    def is_open(self) -> bool:
        return self._win is not None

    def show(self) -> None:
        """Open the window, or bring the open one to the front (only one window)."""
        if self._win is None:
            self._build()
        self.refresh()
        _activate_app()
        self._win.makeKeyAndOrderFront_(None)
        self._win.orderFrontRegardless()  # on top even if macOS declined the activation

    def close(self) -> None:
        """Stop every check (closes the microphone) and close the window. Safe to call twice."""
        self._stop_mic()
        self._abort_speed()
        win = self._win
        if win is not None:
            win.close()  # -> windowWillClose_ -> closed()
        self._win = None

    def closed(self) -> None:
        """Window closed by the user: the microphone must not stay open."""
        self._stop_mic()
        self._abort_speed()
        self._stop_timer()
        self._win = None

    # ---- construction ----
    def _build(self) -> None:
        from AppKit import (
            NSBackingStoreBuffered, NSBezelStyleRounded, NSBox, NSButton, NSColor, NSFont,
            NSLevelIndicator, NSMakeRect, NSPopUpButton, NSScreen, NSScrollView, NSTextField,
            NSTextView, NSWindow, NSWindowStyleMaskClosable, NSWindowStyleMaskMiniaturizable,
            NSWindowStyleMaskTitled,
        )

        Flipped, Controller = _classes()
        ctl = self._ctl = Controller.alloc().initWithOwner_(self)
        doc = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, W, 2000))
        inner = W - 2 * PAD
        y = PAD

        def add(view):
            doc.addSubview_(view)
            return view

        def label(text, x, y_, w, h=18, size=13, bold=False, color=None, wrap=False):
            t = NSTextField.wrappingLabelWithString_(text) if wrap else NSTextField.labelWithString_(text)
            t.setFrame_(NSMakeRect(x, y_, w, h))
            t.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
            if color is not None:
                t.setTextColor_(color)
            return add(t)

        def hint(text, y_, h=18, x=PAD, w=inner):
            return label(text, x, y_, w, h, 11, color=NSColor.secondaryLabelColor(), wrap=True)

        def button(title, x, y_, w, action):
            b = NSButton.alloc().initWithFrame_(NSMakeRect(x, y_, w, 30))
            b.setTitle_(title)
            b.setBezelStyle_(NSBezelStyleRounded)
            b.setTarget_(ctl)
            b.setAction_(action)
            return add(b)

        def popup(y_, action):
            p = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(PAD + 130, y_ - 3, 260, 26), False)
            p.menu().setAutoenablesItems_(False)
            p.setTarget_(ctl)
            p.setAction_(action)
            return add(p)

        def separator(y_):
            box = NSBox.alloc().initWithFrame_(NSMakeRect(PAD, y_, inner, 1))
            box.setBoxType_(2)  # NSBoxSeparator
            add(box)

        def text_box(y_, h, editable):
            sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(PAD, y_, inner, h))
            sv.setHasVerticalScroller_(True)
            sv.setBorderType_(2)  # bezel
            tv = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, inner, h))
            tv.setEditable_(editable)
            tv.setSelectable_(True)
            tv.setRichText_(False)
            tv.setFont_(NSFont.systemFontOfSize_(13))
            tv.setAutoresizingMask_(2)  # width sizable
            if not editable:
                tv.setDrawsBackground_(False)
            sv.setDocumentView_(tv)
            add(sv)
            return tv

        # ---- 設定 ----
        label("設定", PAD, y, inner, 20, 15, bold=True)
        y += 30
        label("語彙の効き", PAD, y, 125)
        self.vocab_popup = popup(y, "vocabChanged:")
        y += 34
        label("録音キー", PAD, y, 125)
        self.hold_popup = popup(y, "holdKeyChanged:")
        for name in HOLD_KEYS:
            self.hold_popup.addItemWithTitle_(HOLD_KEY_LABELS[name])
        y += 34
        label("パネルの位置", PAD, y, 125)
        self.position_popup = popup(y, "positionChanged:")
        for _name, title in self._positions:
            self.position_popup.addItemWithTitle_(title)
        y += 34
        self.live_check = None
        if self._live is not None:
            b = NSButton.alloc().initWithFrame_(NSMakeRect(PAD, y, inner, 22))
            b.setButtonType_(3)  # NSButtonTypeSwitch (checkbox)
            b.setTitle_("話しながら文字を表示する")
            b.setTarget_(ctl)
            b.setAction_("liveChanged:")
            self.live_check = add(b)
            y += 24
            hint(LIVE_HINT, y, 32, x=PAD + 20, w=inner - 20)
            y += 38
        self.settings_message = label("", PAD, y, inner, 32, 12, color=NSColor.systemOrangeColor(), wrap=True)
        y += 34
        separator(y)
        y += 14

        # ---- 動作チェック ----
        label("動作チェック", PAD, y, inner, 20, 15, bold=True)
        y += 30
        label("マイクチェック", PAD, y, inner, 18, 13, bold=True)
        y += 24
        self.mic_button = button("開始", PAD - 6, y - 4, 92, "micToggle:")
        meter = NSLevelIndicator.alloc().initWithFrame_(NSMakeRect(PAD + 96, y + 3, inner - 96, 16))
        meter.setLevelIndicatorStyle_(1)  # continuous capacity
        meter.setMinValue_(0)
        meter.setMaxValue_(100)
        meter.setWarningValue_(75)
        meter.setCriticalValue_(92)
        self.level = add(meter)
        y += 30
        self.device_label = hint("", y)
        y += 18
        self.mic_message = hint("", y)
        y += 26

        label("入力チェック", PAD, y, inner, 18, 13, bold=True)
        y += 22
        hint(INPUT_HINT, y, 32)
        y += 34
        self.input_text = text_box(y, 78, True)
        y += 82
        button("クリア", W - PAD - 86, y, 92, "clearInput:")
        y += 38

        label("速度チェック", PAD, y, inner, 18, 13, bold=True)
        y += 24
        self.speed_button = button(f"録音して測る({SPEED_SECONDS:.0f}秒)", PAD - 6, y - 4, 190, "speedStart:")
        self.speed_stop_button = button("途中で止める", PAD + 186, y - 4, 130, "speedStop:")
        self.speed_stop_button.setEnabled_(False)
        if self._computing:
            self.speed_button.setEnabled_(False)
        y += 32
        self.speed_message = label("計測中です…" if self._computing else "", PAD, y, inner, 112, 12, wrap=True)
        y += 116
        hint("聞き取った内容(この画面にだけ表示し、ログには残しません)", y)
        y += 20
        self.speed_text = text_box(y, 44, False)
        y += 56
        separator(y)
        y += 14

        button("設定ファイルを開く…", PAD - 6, y, 190, "openConfig:")
        y += 34
        hint(CONFIG_HINT, y, 32)
        y += 34 + PAD

        doc.setFrameSize_((W, y))
        screen = NSScreen.mainScreen() or (NSScreen.screens() or [None])[0]
        limit = screen.visibleFrame().size.height - 60 if screen is not None else y
        height = min(y, limit)
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, height),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable,
            NSBackingStoreBuffered, False,
        )
        win.setTitle_(TITLE)
        win.setReleasedWhenClosed_(False)
        win.setDelegate_(ctl)
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, W, height))
        scroll.setHasVerticalScroller_(y > height)  # only when the screen is too short
        scroll.setDrawsBackground_(False)
        scroll.setDocumentView_(doc)
        win.setContentView_(scroll)
        doc.scrollPoint_((0, 0))
        win.center()
        self._win = win

    # ---- settings ----
    def _apply(self, pair, value) -> None:
        try:
            message = pair[1](value)
        except Exception as e:
            log.exception("changing a setting failed")
            message = f"⚠ 変更できませんでした: {e}"
        self.settings_message.setStringValue_(message or "")
        self.refresh()  # the setter may refuse: show what is really in effect

    def vocab_changed(self) -> None:
        i = self.vocab_popup.indexOfSelectedItem()
        if 0 <= i < len(self._vocab_rows) and self._vocab_rows[i][1] is not None:
            self._apply(self._vocab, self._vocab_rows[i][1])

    def hold_key_changed(self) -> None:
        i = self.hold_popup.indexOfSelectedItem()
        if 0 <= i < len(HOLD_KEYS):
            self._apply(self._hold, HOLD_KEYS[i])

    def position_changed(self) -> None:
        i = self.position_popup.indexOfSelectedItem()
        if 0 <= i < len(self._positions):
            self._apply(self._position, self._positions[i][0])

    def live_changed(self) -> None:
        if self._live is not None and self.live_check is not None:
            self._apply(self._live, bool(self.live_check.state()))

    def open_config(self) -> None:
        self._open_config()

    def refresh(self) -> None:
        if self._win is None:
            return
        alpha = self._vocab[0]()
        self._vocab_rows = vocab_choices(alpha)
        self.vocab_popup.removeAllItems()
        for title, _v, enabled in self._vocab_rows:
            self.vocab_popup.addItemWithTitle_(title)
            self.vocab_popup.lastItem().setEnabled_(enabled)
        self.vocab_popup.selectItemAtIndex_(vocab_selected(alpha))
        key = self._hold[0]()
        self.hold_popup.selectItemAtIndex_(HOLD_KEYS.index(key) if key in HOLD_KEYS else 0)
        pos = self._position[0]()
        names = [n for n, _ in self._positions]
        self.position_popup.selectItemAtIndex_(names.index(pos) if pos in names else 0)
        if self._live is not None and self.live_check is not None:
            self.live_check.setState_(1 if self._live[0]() else 0)
        try:
            name = self._device_name_fn()
        except Exception:
            log.debug("no default input device", exc_info=True)
            name = "見つかりません"
        self.device_label.setStringValue_(f"使っているマイク: {name}")

    # ---- polling timer (runs while a check records) ----
    def _start_timer(self) -> None:
        if self._timer is not None:
            return
        from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer

        def tick(_timer) -> None:
            try:
                self._poll()
            except Exception:
                log.exception("settings window poll failed")

        t = NSTimer.timerWithTimeInterval_repeats_block_(POLL_SECONDS, True, tick)
        # common modes: keep running while a popup menu is open or the window is dragged
        NSRunLoop.currentRunLoop().addTimer_forMode_(t, NSRunLoopCommonModes)
        self._timer = t

    def _stop_timer(self) -> None:
        t, self._timer = self._timer, None
        if t is not None:
            t.invalidate()

    def _poll(self) -> None:
        if self._mic is not None:
            self._poll_mic()
        if self._speed is not None:
            self._poll_speed()
        if self._mic is None and self._speed is None:
            self._stop_timer()

    # ---- microphone check ----
    def _open_recorder(self):
        rec = self._recorder_factory()
        rec.start()
        return rec

    def toggle_mic(self) -> None:
        if self._mic is not None:
            self._stop_mic()
            return
        if not self._is_idle() or self._speed is not None or self._computing:
            self.mic_message.setStringValue_("録音中や測定中は開始できません")
            return
        try:
            self._mic = self._open_recorder()
        except Exception as e:
            log.warning("microphone check failed to start: %s", e)
            self.mic_message.setStringValue_(f"マイクを開けませんでした(未接続か、許可がない可能性があります): {e}")
            return
        self._mic_until = self._clock() + MIC_CHECK_SECONDS
        self.mic_button.setTitle_("停止")
        self.mic_message.setStringValue_(f"話すとメーターが動きます({MIC_CHECK_SECONDS:.0f}秒で自動で止まります)")
        self._start_timer()

    def _poll_mic(self) -> None:
        mic = self._mic
        if not self._is_idle():
            self._stop_mic("録音が始まったため止めました")
            return
        if self._clock() >= self._mic_until:
            self._stop_mic()
            return
        try:
            chunks = []
            while (chunk := mic.read(0)) is not None:
                chunks.append(chunk)
            if chunks:
                self.level.setDoubleValue_(level_percent(np.concatenate(chunks)))
        except Exception as e:
            log.exception("microphone check failed")
            self._stop_mic(f"マイクの読み取りに失敗しました: {e}")

    def _stop_mic(self, message: str = "") -> None:
        mic, self._mic = self._mic, None
        if mic is None:
            return
        try:
            mic.stop()
        except Exception:
            log.exception("closing the microphone failed")
        if self._win is not None:
            self.mic_button.setTitle_("開始")
            self.mic_message.setStringValue_(message)
            self.level.setDoubleValue_(0)

    # ---- input check ----
    def clear_input(self) -> None:
        self.input_text.setString_("")

    # ---- speed check ----
    def start_speed(self) -> None:
        if self._speed is not None or self._computing:
            return
        if not self._engine_ready():
            self.speed_message.setStringValue_("モデルの読み込み中です。少し待ってからもう一度押してください")
            return
        if not self._is_idle():
            self.speed_message.setStringValue_("録音中は測定できません")
            return
        self._stop_mic()
        try:
            self._speed = self._open_recorder()
        except Exception as e:
            log.warning("speed check could not open the microphone: %s", e)
            self.speed_message.setStringValue_(f"マイクを開けませんでした(未接続か、許可がない可能性があります): {e}")
            return
        self._speed_chunks = []
        self._speed_t0 = self._clock()
        self._show_speed_text("")
        self.speed_button.setEnabled_(False)
        self.speed_stop_button.setEnabled_(True)
        self.speed_message.setStringValue_(f"録音中です。何か話してください(残り {SPEED_SECONDS:.0f} 秒)")
        self._start_timer()

    def _drain_speed(self, rec) -> None:
        while (chunk := rec.read(0)) is not None:
            self._speed_chunks.append(chunk)

    def _poll_speed(self) -> None:
        rec = self._speed
        if not self._is_idle():
            self._abort_speed(RECORDING_STARTED)
            return
        left = SPEED_SECONDS - (self._clock() - self._speed_t0)
        if left <= 0:
            self.finish_speed()
            return
        try:
            self._drain_speed(rec)
        except Exception as e:
            log.exception("speed check recording failed")
            self._abort_speed(f"録音に失敗しました: {e}")
            return
        self.speed_message.setStringValue_(f"録音中です。何か話してください(残り {int(left) + 1} 秒)")

    def _abort_speed(self, message: str = "") -> None:
        rec, self._speed = self._speed, None
        if rec is None:
            return
        try:
            rec.stop()
        except Exception:
            log.exception("closing the microphone failed")
        self._speed_chunks = []
        if self._win is not None:
            self.speed_button.setEnabled_(True)
            self.speed_stop_button.setEnabled_(False)
            self.speed_message.setStringValue_(message)

    def finish_speed(self) -> None:
        if self._speed is not None and not self._is_idle():
            self._abort_speed(RECORDING_STARTED)
            return
        rec, self._speed = self._speed, None
        if rec is None:
            return
        try:
            self._drain_speed(rec)
        except Exception:
            log.exception("speed check: could not read the last audio")
        try:
            rec.stop()
        except Exception:
            log.exception("closing the microphone failed")
        self.speed_stop_button.setEnabled_(False)
        chunks, self._speed_chunks = self._speed_chunks, []
        audio = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, dtype=np.float32)
        duration = len(audio) / TARGET_RATE
        if duration < SPEED_MIN_SECONDS:
            self.speed_button.setEnabled_(True)
            self.speed_message.setStringValue_(f"録音が短すぎます。{SPEED_MIN_SECONDS:.0f}秒以上話してください")
            return
        self._computing = True
        self.speed_message.setStringValue_(f"計測中です…({BUSY_NOTE})")
        threading.Thread(target=self._measure, args=(audio, duration), name="speed-check", daemon=True).start()

    def _measure(self, audio: np.ndarray, duration: float) -> None:
        """Worker thread: never touches AppKit."""
        try:
            result, error = measure_speed(self._engine, audio), None
        except Exception as e:
            log.exception("speed check failed")
            result, error = None, e
        self._run_on_ui(lambda: self._show_result(duration, result, error))

    def _show_result(self, duration: float, result: dict | None, error: Exception | None) -> None:
        self._computing = False
        if self._win is None:
            return
        self.speed_button.setEnabled_(True)
        if result is None:
            self.speed_message.setStringValue_(f"測定に失敗しました: {error}")
            return
        on, off, advice = speed_verdict(duration, result["compute"], result["flush"], result["offline"])
        log.info("speed check: audio %.1fs, on %.2fs, off %.2fs", duration, on, off)  # never the text
        lines = [f"話した長さ {duration:.1f} 秒",
                 f"表示オン: 離してから 約 {on:.1f} 秒",
                 f"表示オフ: 離してから 約 {off:.1f} 秒",
                 advice]
        if result["prepared"]:
            lines.append(PREPARE_NOTE)
        self.speed_message.setStringValue_("\n".join(lines))
        self._show_speed_text(result["text"] or "(聞き取れませんでした)")

    def _show_speed_text(self, text: str) -> None:
        self.speed_text.setString_(text)
