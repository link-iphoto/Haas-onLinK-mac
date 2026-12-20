"""Application wiring (Step 2: console notifier; panel and menu bar come in Step 3).

Main thread: NSRunLoop (needed for TIS input-source calls) + a 20 ms timer that feeds key events
to the controller. Event tap: its own thread. Recording/recognition: the controller's thread.

    .venv/bin/python -m haas_onlink
"""

from __future__ import annotations

import fcntl
import logging
import os
import queue
import shutil
import sys
import threading
import time
import unicodedata

from .config import PROJECT_ROOT, Config, load_config
from .logging_setup import LOG_DIR, setup_logging

log = logging.getLogger("haas_onlink.app")

KEY_LABELS = {"right_command": "右Command", "right_option": "右Option", "right_control": "右Control"}
TAP_WATCHDOG_SECONDS = 1.0


def display_width(text: str) -> int:
    """Terminal columns: East Asian wide/full-width characters take two."""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def fit_tail(text: str, cols: int) -> str:
    """The end of `text` that fits in `cols` columns, with a leading … when cut."""
    text = text.replace("\n", " ")
    if display_width(text) <= cols:
        return text
    out, w = [], 1  # 1 column for the …
    for c in reversed(text):
        cw = display_width(c)
        if w + cw > cols:
            break
        out.append(c)
        w += cw
    return "…" + "".join(reversed(out))


class ConsoleNotifier:
    """Prints state changes on their own line and the live text on one rewritten line."""

    def __init__(self, out=sys.stdout):
        self._out = out
        self._lock = threading.Lock()
        self._live = False
        self.last_result = ""

    def _line(self, s: str, live: bool) -> None:
        with self._lock:
            if self._live:
                self._out.write("\r\033[K")
            self._out.write(s if live else s + "\n")
            self._out.flush()
            self._live = live

    def set_state(self, state: str, message: str) -> None:
        if state == "hidden" or not message:
            if self._live:
                self._line("", True)
            return
        self._line(f"[{state}] {message}", False)

    def set_text(self, text: str) -> None:
        # The rewritten line must never wrap: \r only returns to the start of the last line.
        cols = shutil.get_terminal_size((80, 24)).columns
        self._line("  » " + fit_tail(text, max(10, cols - 6)), True)

    def set_last_result(self, text: str) -> None:
        self.last_result = text


class PhysicalKey:
    """'Is the key physically down' for the lost key-up resync.

    Remote-desktop input may never show up in the key state. Until the state has been seen
    'down' once, this answers True, so a missing reading can never stop a recording.
    """

    def __init__(self, keycode: int, dev_bit: int):
        self.keycode, self.dev_bit = keycode, dev_bit
        self.seen = False

    def __call__(self) -> bool:
        from .keyhook import key_is_down, modifier_flags

        down = key_is_down(self.keycode) or bool(modifier_flags() & self.dev_bit)
        if down:
            self.seen = True
        return down or not self.seen


def _quit_on_q(stdin=None) -> None:
    """'q' + Enter in the terminal quits, like Ctrl+C (which a remote keyboard may not send)."""
    import signal

    stdin = stdin or sys.stdin
    try:
        for line in stdin:
            if line.strip().lower() in ("q", "quit", "exit"):
                log.info("quit requested from the terminal")
                os.kill(os.getpid(), signal.SIGINT)
                return
    except Exception:
        log.debug("stdin reader stopped", exc_info=True)


def _single_instance():
    """Open file with an exclusive lock, or None if another instance holds it."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    f = open(LOG_DIR / ".haas-onlink.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    f.write(str(os.getpid()))
    f.flush()
    return f


def main(argv=None) -> int:
    setup_logging()
    log.info("starting Haas-onLinK for Mac")
    try:
        cfg = load_config()
    except Exception as e:
        log.exception("config load failed; using defaults")
        print(f"⚠ config.toml を読み込めませんでした。既定値で起動します: {e}")
        cfg = Config()

    lock = _single_instance()
    if lock is None:
        print("Haas-onLinK はすでに起動しています。")
        return 1

    try:
        from PyObjCTools import AppHelper

        from .asr import HaasStreamEngine
        from .audio import Recorder
        from .controller import Controller
        from .correction import CorrectionLog
        from .focus import FocusGuard
        from .ime import MacIme
        from .keyhook import DEV_RSHIFT, HOLD_DEV_BITS, HOLD_KEYCODES, RSHIFT_KEYCODE, KeyTap
        from .live_insert import LiveInserter
        from .mac_input import can_post_events, modifiers_down, request_accessibility, send_edit
        from .misdict import MisrecognitionStore

        key_label = KEY_LABELS[cfg.hold_key]
        if not can_post_events():
            request_accessibility()
            print(
                "⚠ アクセシビリティの許可がありません。システム設定 →「プライバシーとセキュリティ」→"
                "「アクセシビリティ」で、起動したアプリ(ターミナルなど)をオンにして、起動し直してください。"
            )
            log.error("not trusted for Accessibility")
            return 1

        notifier = ConsoleNotifier()
        data_dir = PROJECT_ROOT / "data"
        engine = HaasStreamEngine(
            cfg.haas_root, cfg.model_dir, cfg.mode, cfg.vocabulary, cfg.vocab_alpha, cfg.threads
        )
        recorder = Recorder(device=cfg.input_device)
        hold_code = HOLD_KEYCODES[cfg.hold_key]
        controller = Controller(
            recorder=recorder,
            engine=engine,
            inserter_factory=lambda: LiveInserter(send_edit, modifiers_down, cfg.max_backspace),
            guard=FocusGuard(),
            notifier=notifier,
            rctrl_down_fn=PhysicalKey(hold_code, HOLD_DEV_BITS[hold_code]),
            rshift_down_fn=PhysicalKey(RSHIFT_KEYCODE, DEV_RSHIFT),
            correction_window_seconds=cfg.correction_window_seconds,
            correction_max_backspace=cfg.correction_max_backspace,
            correction_log=CorrectionLog(data_dir, cfg.correction_log, cfg.vocabulary),
            misdict=MisrecognitionStore(data_dir / "misrecognition.json"),
            tap_ms=cfg.tap_ms,
            double_tap_ms=cfg.double_tap_ms,
            max_record_seconds=cfg.max_record_seconds,
            log_text=cfg.log_text,
            engine_ready=False,
            ime=MacIme(),
            key_label=key_label,
        )

        events: "queue.Queue" = queue.Queue()
        tap = KeyTap(events, cfg.hold_key)
        try:
            tap.start()
        except OSError as e:
            log.error("event tap failed: %s", e)
            print(f"⚠ {e}")
            return 1

        notifier.set_state("loading", "モデルを読み込み中…")

        def load_engine() -> None:
            try:
                engine.load()
                engine.warmup()
            except Exception as e:
                log.exception("engine load failed")
                notifier.set_state("error", f"⚠ モデルの読み込みに失敗しました: {e}(ログ: {LOG_DIR})")
                return
            controller.set_engine_ready(True)
            notifier.set_state(
                "idle",
                f"準備完了({key_label}を押している間だけ録音、素早く2回でハンズフリー。終了は q + Enter)",
            )

        threading.Thread(target=load_engine, name="engine-load", daemon=True).start()

        state = {"tap_t": time.monotonic(), "err_logged": False}

        def pump(_timer=None) -> None:
            try:
                if tap.errors and not state["err_logged"]:
                    state["err_logged"] = True
                    log.error("event tap callback raised %d exception(s)", tap.errors)
                now = time.monotonic()
                if now - state["tap_t"] >= TAP_WATCHDOG_SECONDS:
                    state["tap_t"] = now
                    if not tap.is_enabled():
                        log.warning("event tap was disabled by macOS; re-enabling")
                        tap.reenable()
                while True:
                    try:
                        ev = events.get_nowait()
                    except queue.Empty:
                        break
                    controller.handle_event(ev)
                controller.tick()
            except Exception:
                log.exception("pump error")

        from Foundation import NSTimer

        timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.02, True, pump)
        threading.Thread(target=_quit_on_q, name="stdin-quit", daemon=True).start()
        try:
            AppHelper.runConsoleEventLoop(installInterrupt=True)
        finally:
            log.info("shutting down")
            timer.invalidate()
            controller.shutdown()
            tap.stop()
            recorder.stop()
            print("\n終了しました")
        return 0
    except Exception as e:
        log.exception("fatal startup error")
        print(f"⚠ 起動に失敗しました: {e}\n  ログ: {LOG_DIR}")
        return 2
    finally:
        lock.close()
