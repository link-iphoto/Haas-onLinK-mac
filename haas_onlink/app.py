"""Application wiring: menu bar icon + panel + event tap + controller + ASR engine.

Main thread: NSApplication run loop (AppKit, TIS input-source calls) + a 20 ms timer that feeds key events
to the controller. Event tap: its own thread. Recording/recognition: the controller's thread.

    .venv/bin/python -m haas_onlink
"""

from __future__ import annotations

import fcntl
import logging
import os
import queue
import sys
import threading
import time

from .config import HOLD_KEY_LABELS, load_config
from .logging_setup import LOG_DIR, setup_logging
from .paths import CONFIG_PATH, DATA_DIR, ensure_user_config

log = logging.getLogger("haas_onlink.app")

KEY_LABELS = HOLD_KEY_LABELS
TAP_WATCHDOG_SECONDS = 1.0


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


def _quit_on_q(request_quit, stdin=None) -> None:
    """'q' + Enter in the terminal quits, like Ctrl+C (which a remote keyboard may not send)."""
    stdin = stdin or sys.stdin
    try:
        for line in stdin:
            if line.strip().lower() in ("q", "quit", "exit"):
                log.info("quit requested from the terminal")
                request_quit()
                return
    except Exception:
        log.debug("stdin reader stopped", exc_info=True)


def install_quit_signals(request_quit) -> None:
    """Ctrl+C / SIGTERM request a clean quit. Python runs the handler at the next timer tick."""
    import signal

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda signum, frame: request_quit())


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


def _alert(title: str, text: str) -> None:
    """Startup errors: log + terminal + a dialog (the app may run without a terminal later)."""
    print(f"⚠ {text}")
    try:
        from AppKit import NSAlert, NSApplication

        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        a = NSAlert.alloc().init()
        a.setMessageText_(title)
        a.setInformativeText_(text)
        a.runModal()
    except Exception:
        log.exception("could not show the alert")


def _delegate_class():
    import objc
    from Foundation import NSObject

    try:
        return objc.lookUpClass("HaasAppDelegate")
    except objc.nosuchclass_error:
        pass

    class HaasAppDelegate(NSObject):
        def initWithCleanup_(self, cleanup):
            self = objc.super(HaasAppDelegate, self).init()
            if self is None:
                return None
            self.cleanup = cleanup
            return self

        def applicationWillTerminate_(self, note):
            self.cleanup()

    return HaasAppDelegate


def _open_folder(path) -> None:
    from AppKit import NSWorkspace
    from Foundation import NSURL

    path.mkdir(parents=True, exist_ok=True)
    NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(path)))


def _copy_to_clipboard(text: str) -> None:
    """Only on the user's explicit menu choice."""
    from AppKit import NSPasteboard, NSPasteboardTypeString

    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    pb.setString_forType_(text, NSPasteboardTypeString)


def menu_entries(open_misdict, open_settings, copy_last, open_data, open_logs, login_toggle, quit_app) -> list:
    """Menu bar menu, top to bottom (None = separator)."""
    return [
        ("誤変換辞書…", open_misdict),
        ("設定…", open_settings),
        None,
        ("最後の結果をコピー", copy_last),
        ("訂正データのフォルダを開く", open_data),
        ("ログフォルダを開く", open_logs),
        None,
        ("ログイン時に自動で起動", login_toggle),
        None,
        ("終了", quit_app),
    ]


def main(argv=None) -> int:
    setup_logging()
    log.info("starting Haas-onLinK for Mac")
    config_warning = ""
    try:
        if ensure_user_config():
            log.info("created the starter settings file")
        cfg = load_config()
    except Exception as e:
        log.exception("config load failed; using defaults")
        config_warning = f"⚠ 設定ファイルを読み込めなかったため、既定値で動いています: {e}"
        print(config_warning)
        cfg = load_config(CONFIG_PATH.with_name("(none)"))  # defaults (incl. the bundled model paths)

    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory

    nsapp = NSApplication.sharedApplication()
    nsapp.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon

    lock = _single_instance()
    if lock is None:
        _alert("Haas-onLinK", "Haas-onLinK はすでに起動しています。")
        return 1

    try:
        from Foundation import NSTimer

        from .asr import HaasStreamEngine
        from .audio import Recorder
        from .config import save_config_value
        from .controller import Controller, State
        from .correction import CorrectionLog
        from .focus import FocusGuard, FrontApp, remote_checker
        from .ime import MacIme, run_main_tasks
        from .keyhook import DEV_RSHIFT, HOLD_DEV_BITS, HOLD_KEYCODES, RSHIFT_KEYCODE, KeyTap, PassthroughGate
        from .live_insert import LiveInserter
        from .mac_input import can_post_events, modifiers_down, request_accessibility, send_edit
        from .misdict import MisrecognitionStore
        from .misdict_window import MisdictWindow, install_edit_menu
        from .settings_window import SettingsWindow
        from .ui import VOCAB_STRENGTH_LEVELS, Panel, Toggle, StatusIcon, UiHub

        current = {"hold_key": cfg.hold_key, "position": cfg.panel_position}
        key_label = KEY_LABELS[cfg.hold_key]
        from . import permissions as perm

        if not perm.all_ready():
            # First run (or a permission was switched off): ask for each one, then restart.
            log.info("permissions missing (accessibility=%s, input monitoring=%s); showing setup",
                     perm.ax_ok(), perm.listen_ok())
            if not perm.PermissionWindow(nsapp).run():
                log.info("setup closed without restarting")
                return 1
            if perm.running_as_app():
                return perm.RELAUNCH_EXIT_CODE  # the launcher starts the app again
            _alert("Haas-onLinK", "許可を確認しました。Haas-onLinK を起動し直してください。")
            return 0
        if perm.mic_status() == perm.MIC_UNDETERMINED:
            perm.request_mic()  # only the system question; nothing is recorded
        if not can_post_events():
            request_accessibility()
            log.error("not trusted for Accessibility")
            _alert(
                "Haas-onLinK:許可が必要です",
                "アクセシビリティの許可がありません。システム設定 →「プライバシーとセキュリティ」→"
                "「アクセシビリティ」で、起動したアプリ(ターミナルなど)をオンにして、起動し直してください。",
            )
            return 1

        data_dir = DATA_DIR
        refs: dict = {}

        def copy_last() -> None:
            hub = refs["hub"]
            text = hub.last_result
            if not text:
                hub.set_state("warn", "コピーできる結果がありません")
                return
            _copy_to_clipboard(text)
            hub.set_state("idle", "最後の結果をクリップボードにコピーしました")

        def open_config() -> None:
            try:
                ensure_user_config()
                if not CONFIG_PATH.exists():
                    from .config import save_config_value

                    save_config_value("vocab_alpha", cfg.vocab_alpha)  # creates a minimal file
                from AppKit import NSWorkspace

                if not NSWorkspace.sharedWorkspace().openFile_withApplication_(str(CONFIG_PATH), "TextEdit"):
                    raise OSError("テキストエディットで開けませんでした")
                refs["hub"].set_state("idle", "設定を保存したら、Haas-onLinK を終了して起動し直すと反映されます")
            except Exception as e:
                log.exception("open config failed")
                refs["hub"].set_state("warn", f"⚠ 設定ファイルを開けませんでした: {e}")

        def open_dir(path):
            def run() -> None:
                try:
                    _open_folder(path)
                except Exception as e:
                    log.exception("open folder failed")
                    refs["hub"].set_state("warn", f"⚠ フォルダを開けませんでした: {e}")
            return run

        def open_misdict() -> None:
            win = refs.get("misdict_window")
            if win is None:
                win = refs["misdict_window"] = MisdictWindow(misdict, lambda: refs["controller"].recent_results)
            win.show()

        def get_strength() -> float:
            return cfg.vocab_alpha

        def save_setting(key: str, value) -> str | None:
            """Save one setting to config.toml; a message for the window if that failed."""
            try:
                save_config_value(key, value)
            except Exception as e:
                log.exception("saving %s to config.toml failed", key)
                msg = f"⚠ 設定の保存に失敗しました(この起動中だけ有効です): {e}"
                refs["hub"].set_state("warn", msg)
                return msg
            return None

        def set_strength(alpha: float) -> str | None:
            cfg.vocab_alpha = alpha
            engine.set_vocab_alpha(alpha)  # next recording; a running session keeps its vocabulary
            log.info("vocab_alpha set to %.1f", alpha)
            err = save_setting("vocab_alpha", alpha)
            if err is None and refs["controller"].state == State.IDLE:  # never overwrite the recording display
                label = next((lab for lab, v in VOCAB_STRENGTH_LEVELS if v == alpha), f"{alpha:g}")
                refs["hub"].set_state("idle", f"語彙の効き:{label}(次の録音から)")
            return err

        def get_hold_key() -> str:
            return current["hold_key"]

        def set_hold_key(name: str) -> str | None:
            if name == current["hold_key"]:
                return None
            ctl = refs["controller"]
            if not ctl.idle_and_released:
                return "⚠ 録音中は録音キーを変更できません。録音が終わってから変えてください"
            code = HOLD_KEYCODES[name]
            label = KEY_LABELS[name]
            tap.set_hold_key(name)
            ctl.set_hold_key(label, PhysicalKey(code, HOLD_DEV_BITS[code]))
            icon.set_key_label(label)
            current["hold_key"] = name
            log.info("hold_key set to %s", name)
            err = save_setting("hold_key", name)
            if err is None and ctl.state == State.IDLE and hub.engine_ready:
                refs["hub"].set_state("idle", f"録音キーを{label}に変更しました(次の録音から)")
            return err

        def get_position() -> str:
            return current["position"]

        def set_position(name: str) -> str | None:
            panel.set_position(name)
            current["position"] = name
            log.info("panel_position set to %s", name)
            return save_setting("panel_position", name)

        def get_live_preview() -> bool:
            return refs["controller"].live_preview

        def set_live_preview(on: bool) -> str | None:
            ctl = refs["controller"]
            ctl.set_live_preview(on)  # from the next recording
            cfg.live_preview = bool(on)
            if not on and hub.engine_ready:  # else load_engine prepares it
                prepare_offline_in_background()
            log.info("live_preview set to %s", on)
            return save_setting("live_preview", bool(on))

        def prepare_offline_in_background() -> None:
            """Load the one-shot recognizer once (about 1 s, 0.7 GB); never raises, never unloads."""
            threading.Thread(target=engine.prepare_offline, name="offline-load", daemon=True).start()

        def open_settings() -> None:
            win = refs.get("settings_window")
            if win is None:
                win = refs["settings_window"] = SettingsWindow(
                    vocab_strength=(get_strength, set_strength),
                    hold_key=(get_hold_key, set_hold_key),
                    panel_position=(get_position, set_position),
                    live_preview=(get_live_preview, set_live_preview),
                    open_config=open_config,
                    engine=engine,
                    is_idle=lambda: controller.state == State.IDLE,
                    engine_ready=lambda: hub.engine_ready,
                    run_on_ui=hub.call,
                    recorder_factory=lambda: Recorder(block_ms=50, device=cfg.input_device),
                    device_name_fn=lambda: Recorder(device=cfg.input_device).device_name(),
                )
            win.show()

        login = {"state": perm.LOGIN_UNAVAILABLE}
        try:
            login["state"] = perm.login_item("status")
        except Exception:
            log.exception("login item status failed")

        def login_on() -> bool:
            return login["state"] in (perm.LOGIN_ENABLED, perm.LOGIN_APPROVAL)

        def set_login(on: bool) -> None:
            if login["state"] == perm.LOGIN_UNAVAILABLE:
                refs["hub"].set_state("warn", "ターミナルから起動している時は使えません(Haas-onLinK.app で起動してください)")
                return
            try:
                login["state"] = perm.login_item("on" if on else "off")
            except Exception as e:
                log.exception("login item change failed")
                refs["hub"].set_state("warn", f"⚠ 自動起動を切り替えられませんでした: {e}")
                return
            log.info("open at login: %s", login["state"])
            if login["state"] == perm.LOGIN_APPROVAL:
                refs["hub"].set_state("warn", "システム設定の「ログイン時に開く」で Haas-onLinK をオンにしてください")
                perm.login_item("settings")
            elif login["state"] == perm.LOGIN_ENABLED:
                refs["hub"].set_state("idle", "Mac にログインした時に、自動で起動します")
            else:
                refs["hub"].set_state("idle", "自動では起動しません")

        misdict = MisrecognitionStore(data_dir / "misrecognition.json")
        engine = HaasStreamEngine(
            cfg.haas_root, cfg.model_dir, cfg.mode, cfg.vocabulary, cfg.vocab_alpha, cfg.threads
        )
        install_edit_menu(nsapp)
        icon = StatusIcon(
            menu_entries(open_misdict, open_settings, copy_last, open_dir(data_dir), open_dir(LOG_DIR),
                         Toggle(login_on, set_login), lambda: nsapp.terminate_(None)),
            key_label,
            on_error=lambda title, e: refs["hub"].set_state("error", f"⚠ 「{title}」に失敗しました: {e}(ログ: {LOG_DIR})"),
        )
        panel = Panel(cfg.panel_position)
        hub = UiHub(panel, icon, echo=lambda st, msg: print(f"[{st}] {msg}", flush=True))
        refs["hub"] = hub

        recorder = Recorder(device=cfg.input_device)
        hold_code = HOLD_KEYCODES[cfg.hold_key]
        controller = Controller(
            recorder=recorder,
            engine=engine,
            inserter_factory=lambda: LiveInserter(send_edit, modifiers_down, cfg.max_backspace),
            guard=FocusGuard(on_anchor=hub.set_anchor),
            notifier=hub,
            rctrl_down_fn=PhysicalKey(hold_code, HOLD_DEV_BITS[hold_code]),
            rshift_down_fn=PhysicalKey(RSHIFT_KEYCODE, DEV_RSHIFT),
            correction_window_seconds=cfg.correction_window_seconds,
            correction_max_backspace=cfg.correction_max_backspace,
            correction_log=CorrectionLog(data_dir, cfg.correction_log, cfg.vocabulary),
            misdict=misdict,
            tap_ms=cfg.tap_ms,
            double_tap_ms=cfg.double_tap_ms,
            max_record_seconds=cfg.max_record_seconds,
            log_text=cfg.log_text,
            engine_ready=False,
            ime=MacIme(),
            while_waiting=run_main_tasks,
            key_label=key_label,
            live_preview=cfg.live_preview,
        )
        refs["controller"] = controller

        front = FrontApp()
        front.start()
        gate = PassthroughGate(
            remote_checker(front, cfg.passthrough_apps, cfg.passthrough_titles),
            lambda: controller.state != State.IDLE,  # recording/finalizing: keep reacting (to stop)
        )
        events: "queue.Queue" = queue.Queue()
        tap = KeyTap(events, cfg.hold_key, passthrough=gate)
        try:
            tap.start()
        except OSError as e:
            log.error("event tap failed: %s", e)
            icon.remove()
            _alert("Haas-onLinK:許可が必要です", str(e))
            return 1

        hub.set_state("loading", "モデルを読み込み中…")

        def load_engine() -> None:
            try:
                engine.load()
                engine.warmup()
            except Exception as e:
                log.exception("engine load failed")
                hub.set_state("error", f"⚠ モデルの読み込みに失敗しました: {e}(ログ: {LOG_DIR})")
                return
            controller.set_engine_ready(True)
            hub.engine_ready = True
            hub.set_state("idle", f"準備完了({key_label}を押している間だけ録音、素早く2回でハンズフリー)")
            if config_warning:
                hub.set_state("warn", config_warning)
            if not controller.live_preview:
                engine.prepare_offline()  # this thread; once, never raises

        threading.Thread(target=load_engine, name="engine-load", daemon=True).start()

        state = {"tap_t": time.monotonic(), "err_logged": False, "done": False, "was_rec": False,
                 "pass_n": 0}
        quit_requested = threading.Event()

        def pump(_timer=None) -> None:
            if quit_requested.is_set():
                quit_requested.clear()
                nsapp.terminate_(None)  # -> applicationWillTerminate_ -> cleanup
                return
            try:
                if tap.errors and not state["err_logged"]:
                    state["err_logged"] = True
                    log.error("event tap callback raised %d exception(s)", tap.errors)
                if tap.passthrough_count != state["pass_n"]:
                    state["pass_n"] = tap.passthrough_count
                    log.debug("hotkey passed through: remote-desktop app in foreground (%s)", front.label())
                rec = controller.state == State.RECORDING
                if rec and not state["was_rec"]:
                    # bundle ID only (never the window title), so users can extend passthrough_apps
                    log.info("recording started; foreground app: %s", front.label())
                state["was_rec"] = rec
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
            hub.pump()

        timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.02, True, pump)

        def cleanup() -> None:
            if state["done"]:
                return
            state["done"] = True
            log.info("shutting down")
            try:
                timer.invalidate()
                if "settings_window" in refs:
                    refs["settings_window"].close()  # closes a check's microphone
                controller.shutdown()  # stops a recording; the microphone is closed
                tap.stop()
                front.stop()
                recorder.stop()
                icon.remove()
                panel.hide()
            except Exception:
                log.exception("cleanup failed")
            print("終了しました", flush=True)

        delegate = _delegate_class().alloc().initWithCleanup_(cleanup)
        nsapp.setDelegate_(delegate)
        install_quit_signals(quit_requested.set)
        threading.Thread(target=_quit_on_q, args=(quit_requested.set,), name="stdin-quit",
                         daemon=True).start()
        print("(メニューバーのマイクから「終了」、またはここで q + Enter で終了)", flush=True)
        try:
            nsapp.run()
        finally:
            cleanup()  # if the loop returns without terminate
        return 0
    except Exception as e:
        log.exception("fatal startup error")
        _alert("Haas-onLinK 起動エラー", f"起動に失敗しました: {e}\nログ: {LOG_DIR}")
        return 2
    finally:
        lock.close()
