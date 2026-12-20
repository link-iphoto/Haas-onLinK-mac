"""First-run permission setup: Accessibility, Input Monitoring, Microphone.

macOS never lets an app grant itself these; the user switches the app on. This module shows a
small window that asks for each missing permission in turn (the system prompt, plus the matching
System Settings page), watches for the switch, and asks to be restarted once the key permissions
are on. The microphone request only shows the system question; nothing is recorded.
"""

from __future__ import annotations

import logging
import os
from typing import Callable

log = logging.getLogger("haas_onlink.permissions")

RELAUNCH_EXIT_CODE = 75  # the app launcher starts the app again on this exit code
APP_ENV = "HAAS_ONLINK_APP"  # set by the launcher

SETTINGS_URLS = {
    "ax": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "listen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
    "mic": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
}
MIC_GRANTED, MIC_DENIED, MIC_UNDETERMINED, MIC_UNKNOWN = "granted", "denied", "undetermined", "unknown"


def running_as_app() -> bool:
    return os.environ.get(APP_ENV) == "1"


# ---- status / requests (never raise) ----
def ax_ok() -> bool:
    try:
        import ApplicationServices as AS

        return bool(AS.AXIsProcessTrusted())
    except Exception:
        log.exception("AXIsProcessTrusted failed")
        return False


def listen_ok() -> bool:
    try:
        import Quartz as Q

        return bool(Q.CGPreflightListenEventAccess())
    except Exception:
        log.exception("CGPreflightListenEventAccess failed")
        return False


def request_ax() -> None:
    try:
        import ApplicationServices as AS

        AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True})
    except Exception:
        log.exception("accessibility prompt failed")


def request_listen() -> None:
    try:
        import Quartz as Q

        Q.CGRequestListenEventAccess()
    except Exception:
        log.exception("input monitoring prompt failed")


_av_class = None


def _avcapture():
    global _av_class
    if _av_class is None:
        import objc

        objc.registerMetaDataForSelector(
            b"AVCaptureDevice", b"requestAccessForMediaType:completionHandler:",
            {"arguments": {3: {"callable": {"retval": {"type": b"v"},
                                            "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}}}}}},
        )
        objc.loadBundle("AVFoundation", {}, scan_classes=False,
                        bundle_path=objc.pathForFramework("/System/Library/Frameworks/AVFoundation.framework"))
        _av_class = objc.lookUpClass("AVCaptureDevice")
    return _av_class


def mic_status() -> str:
    try:
        st = int(_avcapture().authorizationStatusForMediaType_("soun"))  # AVMediaTypeAudio
    except Exception:
        log.exception("microphone status failed")
        return MIC_UNKNOWN
    return {0: MIC_UNDETERMINED, 3: MIC_GRANTED}.get(st, MIC_DENIED)  # 1 restricted, 2 denied


def request_mic(done: Callable[[bool], None] | None = None) -> None:
    """Shows the system question only (no recording)."""
    try:
        _avcapture().requestAccessForMediaType_completionHandler_(
            "soun", lambda granted: done(bool(granted)) if done else None
        )
    except Exception:
        log.exception("microphone prompt failed")


def open_settings(kind: str) -> None:
    try:
        from AppKit import NSWorkspace
        from Foundation import NSURL

        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(SETTINGS_URLS[kind]))
    except Exception:
        log.exception("could not open System Settings")


def all_ready() -> bool:
    return ax_ok() and listen_ok()


# ---- pure step logic (tested) ----
def next_action(ax: bool, listen: bool, mic: str, requested: set) -> str:
    """What to do next: 'ax' / 'listen' / 'mic' (ask for it), 'wait', or 'done' (restart).

    One permission at a time, in this order. Done once Accessibility and Input Monitoring are on and
    the microphone question has been answered (or cannot be asked); a denied microphone does not
    block (it can be switched on later).
    """
    if not ax:
        return "wait" if "ax" in requested else "ax"
    if not listen:
        return "wait" if "listen" in requested else "listen"
    if mic == MIC_UNDETERMINED:
        return "wait" if "mic" in requested else "mic"
    return "done"


# ---- window ----
def _target_class():
    import objc
    from Foundation import NSObject

    try:
        return objc.lookUpClass("HaasPermissionTarget")
    except objc.nosuchclass_error:
        pass

    class HaasPermissionTarget(NSObject):
        def initWithOwner_(self, owner):
            self = objc.super(HaasPermissionTarget, self).init()
            if self is None:
                return None
            self.owner = owner
            return self

        @objc.python_method
        def _safe(self, fn, *args):
            try:
                fn(*args)
            except Exception:
                log.exception("permission window action failed")

        def openAx_(self, sender):
            self._safe(self.owner.open, "ax")

        def openListen_(self, sender):
            self._safe(self.owner.open, "listen")

        def openMic_(self, sender):
            self._safe(self.owner.open, "mic")

        def restart_(self, sender):
            self._safe(self.owner.finish, True)

        def toggleLogin_(self, sender):
            self._safe(self.owner.toggle_login, bool(sender.state()))

        def quit_(self, sender):
            self._safe(self.owner.finish, False)

        def tick_(self, timer):
            self._safe(self.owner.tick)

        def windowWillClose_(self, note):
            self._safe(self.owner.finish, False)

    return HaasPermissionTarget


ROWS = [
    ("ax", "アクセシビリティ",
     "文字の入力と、入力欄・パスワード欄の確認に使います(設定では「システムとアプリの保護の上書き」)"),
    ("listen", "入力監視", "録音キー(押している間だけ録音)を見分けるのに使います"),
    ("mic", "マイク", "録音キーを押している間だけ使います。音声は保存も送信もしません"),
]

# What the Accessibility steps look like on this macOS (seen by the user, 2026-12-20).
AX_STEPS = (
    "アクセシビリティの手順(システム設定では「システムとアプリの保護の上書き」):\n"
    "① [設定を開く] を押し、一覧の左下の「+」を押します。\n"
    "② アプリを選ぶ画面で「アプリケーション」の「Haas-onLinK」を選び、「開く」を押します。\n"
    "③ 「“Haas-onLinK” が制御できるアプリを選択」と出たら、左下の「システム保護を上書き」を押します。"
    "(右下の「アプリを選択」は決まったアプリにだけ入力できる設定で、どこにでも入力する音声入力には向きません)\n"
    "④ 赤い確認画面が出ます。macOS がこの種類のアプリすべてに出す決まった画面で、「写真」「ウェブサイト」なども"
    "並びますが、Haas-onLinK が使うのは録音した文字をカーソルの位置に入れることだけです。何も読み取らず、外へも送りません。\n"
    "⑤ 5つの「OK」を上から順に押し、いちばん下の「システムとアプリの保護の上書きを許可」を押して、パスワードを入れます。\n"
    "一覧に「Haas-onLinK」が出ていれば完了です。"
)


class PermissionWindow:
    """Main thread. run() blocks in the app's run loop until finished; returns True to restart."""

    def __init__(self, nsapp, status_fns=None, requests=None, opener=open_settings, login_fn=None):
        self._app = nsapp
        self._status = status_fns or {"ax": ax_ok, "listen": listen_ok, "mic": mic_status}
        self._requests = requests or {"ax": request_ax, "listen": request_listen, "mic": request_mic}
        self._open = opener
        self._login = login_fn or login_item
        self.ready = False  # permissions done; waiting for 「始める」
        self.requested: set = set()
        self.result: bool | None = None
        self._win = None
        self._timer = None
        self._labels: dict = {}

    def _state(self) -> tuple[bool, bool, str]:
        return self._status["ax"](), self._status["listen"](), self._status["mic"]()

    def build(self) -> None:
        from AppKit import (
            NSBackingStoreBuffered, NSBezelStyleRounded, NSButton, NSColor, NSFont, NSMakeRect, NSTextField,
            NSWindow, NSWindowStyleMaskClosable, NSWindowStyleMaskTitled,
        )

        W, H = 640, 590
        self._target = t = _target_class().alloc().initWithOwner_(self)
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, H), NSWindowStyleMaskTitled | NSWindowStyleMaskClosable, NSBackingStoreBuffered, False
        )
        win.setTitle_("Haas-onLinK の初期設定")
        win.setReleasedWhenClosed_(False)
        win.setDelegate_(t)
        win.center()
        v = win.contentView()

        def label(text, x, y, w, h, size=13, bold=False, color=None, wrap=False):
            f = NSTextField.wrappingLabelWithString_(text) if wrap else NSTextField.labelWithString_(text)
            f.setFrame_(NSMakeRect(x, y, w, h))
            f.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
            if color is not None:
                f.setTextColor_(color)
            v.addSubview_(f)
            return f

        def button(title, x, y, w, action):
            b = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, w, 30))
            b.setTitle_(title)
            b.setBezelStyle_(NSBezelStyleRounded)
            b.setTarget_(t)
            b.setAction_(action)
            v.addSubview_(b)
            return b

        label(
            "音声入力には、次の3つの許可が必要です。表示される確認画面か、[設定を開く] で出るシステム設定で、"
            "「Haas-onLinK」をオンにしてください。macOS の決まりで、オンにする操作だけはご自身で行います。",
            20, H - 82, W - 40, 60, wrap=True,
        )
        y = H - 130
        actions = {"ax": "openAx:", "listen": "openListen:", "mic": "openMic:"}
        for key, name, why in ROWS:
            label(name, 20, y + 14, 150, 20, bold=True)
            label(why, 20, y - 4, W - 160, 18, size=11, color=NSColor.secondaryLabelColor())
            self._labels[key] = label("", W - 250, y + 14, 100, 20)
            button("設定を開く", W - 20 - 110, y + 4, 110, actions[key])
            y -= 56
            if key == "ax":
                self._ax_steps = label(AX_STEPS, 32, y - 132, W - 52, 168, size=11, wrap=True)
                y -= 162
        from AppKit import NSBox, NSButtonTypeSwitch

        sep = NSBox.alloc().initWithFrame_(NSMakeRect(20, y + 40, W - 40, 1))
        sep.setBoxType_(2)  # separator
        v.addSubview_(sep)
        cb = NSButton.alloc().initWithFrame_(NSMakeRect(18, y + 8, W - 40, 24))
        cb.setButtonType_(NSButtonTypeSwitch)
        cb.setTitle_("Mac の起動時に Haas-onLinK を自動で起動する")
        cb.setFont_(NSFont.boldSystemFontOfSize_(13))
        cb.setTarget_(t)
        cb.setAction_("toggleLogin:")
        v.addSubview_(cb)
        self._login_cb = cb
        self._login_note = label(
            "Mac を起動するたびに使うなら、ここにチェックを入れてください。ログインした時に、メニューバーのマイクが"
            "自動で出ます。あとからメニューの「ログイン時に自動で起動」で、いつでも変えられます。",
            40, y - 34, W - 60, 40, size=11, color=NSColor.secondaryLabelColor(), wrap=True,
        )
        self._note = label("3つの許可がそろったら、[始める] を押してください。", 20, 52, W - 40, 20, size=12,
                           color=NSColor.secondaryLabelColor())
        button("終了", 20, 14, 90, "quit:")
        self._start_btn = button("今すぐ起動し直す", W - 20 - 170, 14, 170, "restart:")
        self.refresh_login()
        self._win = win

    def show(self) -> None:
        from Foundation import NSTimer

        if self._win is None:
            self.build()
        self._app.activateIgnoringOtherApps_(True)
        self._win.makeKeyAndOrderFront_(None)
        self._timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0, self._target, "tick:", None, True
        )
        self.tick()

    def refresh_labels(self, ax: bool, listen: bool, mic: str) -> None:
        from AppKit import NSColor

        for key, ok, text in (
            ("ax", ax, None), ("listen", listen, None),
            ("mic", mic == MIC_GRANTED, {MIC_DENIED: "オフ", MIC_UNKNOWN: "確認できません"}.get(mic)),
        ):
            lab = self._labels.get(key)
            if lab is None:
                continue
            lab.setStringValue_("✓ 許可済み" if ok else (text or "まだです"))
            lab.setTextColor_(NSColor.systemGreenColor() if ok else NSColor.systemOrangeColor())

    def tick(self) -> None:
        if self.result is not None:
            return
        ax, listen, mic = self._state()
        self.refresh_labels(ax, listen, mic)
        act = next_action(ax, listen, mic, self.requested)
        if act in ("ax", "listen"):
            self.requested.add(act)
            log.info("asking for permission: %s", act)
            self._requests[act]()
            self._open(act)
        elif act == "mic":
            self.requested.add(act)
            log.info("asking for permission: mic")
            self._requests["mic"](lambda granted: log.info("microphone permission: %s", granted))
        elif act == "done" and not self.ready:
            # Not restarted automatically: the user picks "open at login" first, then 「始める」.
            log.info("permissions ready; waiting for start")
            self.ready = True
            if self._win is not None:
                self._note.setStringValue_("準備ができました。自動で起動するかを選んで、[始める] を押してください。")
                self._start_btn.setTitle_("始める")
                self._start_btn.setKeyEquivalent_("\r")  # default button

    # ---- open at login ----
    def refresh_login(self) -> None:
        if self._win is None and getattr(self, "_login_cb", None) is None:
            return
        try:
            st = self._login("status")
        except Exception as e:
            log.exception("login item status failed")
            st = LOGIN_DISABLED
            self._login_note.setStringValue_(f"⚠ 状態を確認できませんでした: {e}")
        from AppKit import NSControlStateValueOff, NSControlStateValueOn

        if st == LOGIN_UNAVAILABLE:
            self._login_cb.setEnabled_(False)
            self._login_note.setStringValue_("ターミナルから起動している時は使えません(Haas-onLinK.app で起動した時に選べます)。")
            return
        self._login_cb.setState_(NSControlStateValueOn if st in (LOGIN_ENABLED, LOGIN_APPROVAL)
                                 else NSControlStateValueOff)

    def toggle_login(self, on: bool) -> None:
        try:
            st = self._login("on" if on else "off")
        except Exception as e:
            log.exception("login item change failed")
            self._login_note.setStringValue_(f"⚠ 切り替えられませんでした: {e}")
            self.refresh_login()
            return
        log.info("open at login: %s", st)
        if st == LOGIN_APPROVAL:
            self._login_note.setStringValue_(
                "あと一歩です。開いたシステム設定の「ログイン時に開く」(または「バックグラウンドでの実行を許可」)で、"
                "Haas-onLinK をオンにしてください。"
            )
            try:
                self._login("settings")
            except Exception:
                log.exception("could not open login items settings")
        elif st == LOGIN_ENABLED:
            self._login_note.setStringValue_("✓ 登録しました。次に Mac にログインした時から、自動で起動します。")
        else:
            self._login_note.setStringValue_("自動では起動しません。使う時は Haas-onLinK をダブルクリックしてください。")

    def open(self, kind: str) -> None:
        if kind == "mic" and self._status["mic"]() == MIC_UNDETERMINED:
            self.requested.add("mic")
            self._requests["mic"](lambda granted: None)
            return
        self._open(kind)

    def finish(self, restart: bool) -> None:
        if self.result is not None:
            return
        self.result = restart
        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None
        if self._win is not None:
            win, self._win = self._win, None
            win.setDelegate_(None)
            win.orderOut_(None)
        self._stop_loop()

    def _stop_loop(self) -> None:
        from AppKit import NSApplicationDefined, NSEvent, NSMakePoint

        self._app.stop_(None)
        # stop: takes effect after the next event; post one so run() returns right away
        ev = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            NSApplicationDefined, NSMakePoint(0, 0), 0, 0, 0, None, 0, 0, 0
        )
        self._app.postEvent_atStart_(ev, True)

    def run(self) -> bool:
        self.show()
        self._app.run()
        return bool(self.result)


# ---- open at login (SMAppService through the app's launcher) ----
LOGIN_ENABLED, LOGIN_DISABLED, LOGIN_APPROVAL, LOGIN_UNAVAILABLE = (
    "enabled", "disabled", "requires_approval", "unavailable",
)


def _launcher() -> str | None:
    exe = os.environ.get("HAAS_ONLINK_APP_EXE", "")
    return exe if running_as_app() and exe and os.path.exists(exe) else None


def login_item(cmd: str = "status", runner=None) -> str:
    """cmd: status / on / off / settings. Returns one of the LOGIN_* values; raises RuntimeError with
    the reason when switching fails. Unavailable when not started from Haas-onLinK.app."""
    import subprocess

    exe = _launcher()
    if exe is None:
        return LOGIN_UNAVAILABLE
    run = runner or (lambda args: subprocess.run(args, capture_output=True, text=True, timeout=10))
    p = run([exe, "--login-item", cmd])
    out = (p.stdout or "").strip().splitlines()
    line = out[-1] if out else ""
    if line.startswith("error:") or p.returncode != 0:
        raise RuntimeError(line[6:] if line.startswith("error:") else f"exit {p.returncode}")
    if line == "not_found":
        return LOGIN_DISABLED
    return line if line in (LOGIN_ENABLED, LOGIN_DISABLED, LOGIN_APPROVAL) else LOGIN_DISABLED
