"""Panel (NSPanel), menu bar icon (NSStatusItem) and the notifier hub. AppKit, main thread only,
except UiHub's set_* methods, which any thread may call (they queue; pump() applies them).

- Panel: borderless, floating, click-through, never activates (orderFrontRegardless only).
- Icon: drawn in code (no image files): rounded square in the state color, white microphone,
  white x on error.
"""

from __future__ import annotations

import logging
import queue
import time
from typing import Callable

log = logging.getLogger("haas_onlink.ui")

HIDE_AFTER = {"cancel": 1.0, "idle": 3.0, "warn": 6.0, "error": 8.0}
STATE_COLORS = {  # panel status line (RGB 0-255)
    "loading": (240, 192, 64),
    "idle": (143, 209, 143),
    "recording": (255, 80, 80),
    "finalizing": (240, 192, 64),
    "warn": (240, 160, 64),
    "error": (255, 96, 96),
    "cancel": (240, 160, 64),
}
ICON_COLORS = {  # menu bar icon background
    "loading": (214, 158, 20),
    "idle": (55, 71, 90),
    "recording": (214, 48, 48),
    "finalizing": (214, 158, 20),
    "warn": (55, 71, 90),
    "error": (214, 48, 48),
}
TOOLTIPS = {
    "loading": "Haas-onLinK: 読み込み中",
    "idle": "Haas-onLinK: 待機中({key}を押して録音)",
    "recording": "Haas-onLinK: 録音中",
    "finalizing": "Haas-onLinK: 確定処理中",
    "warn": "Haas-onLinK: 待機中",
    "error": "Haas-onLinK: エラー",
}
# (label, vocab_alpha) of "語彙の効き" in the settings window (same as the Windows version)
VOCAB_STRENGTH_LEVELS: list[tuple[str, float]] = [
    ("自動(標準)", 0.0),
    ("弱め", 1.0),
    ("強め", 3.0),
    ("かなり強め", 5.0),
]
_ALPHA_TOL = 1e-6

TEXT_TAIL = 40
PANEL_W, PANEL_H, MARGIN = 560, 74, 16
GAP = 12  # between the caret / field and the panel
ANCHOR_FRESH_SECONDS = 2.0  # an input position older than this is not used
MAX_FIELD_COVER = 0.4  # a focused element bigger than this share of its screen is a whole document
ERROR_ICON_SECONDS = 8.0


class Toggle:
    """Menu entry with a check mark: get() -> bool, set(bool)."""

    def __init__(self, get: Callable[[], bool], set: Callable[[bool], None]):
        self.get = get
        self.set = set


# ---- pure helpers (tested) ----
def is_custom_alpha(value: float) -> bool:
    return all(abs(value - v) > _ALPHA_TOL for _, v in VOCAB_STRENGTH_LEVELS)


def strength_menu_state(value: float) -> list[tuple[str, bool, bool]]:
    """(title, checked, enabled) rows of the 語彙の効き choice; a disabled, checked "カスタム (x)" row first
    when the value is none of the levels."""
    rows = []
    if is_custom_alpha(value):
        rows.append((f"カスタム ({value:g})", True, False))
    rows += [(label, abs(value - v) <= _ALPHA_TOL, True) for label, v in VOCAB_STRENGTH_LEVELS]
    return rows


def icon_state(state: str) -> str:
    return {"hidden": "idle", "cancel": "idle"}.get(state, state)


def status_line(state: str, message: str, elapsed: float) -> str:
    if state == "recording":
        sec = int(elapsed)
        return f"{message} {sec // 60}:{sec % 60:02d}"
    return message


def text_tail(text: str, n: int = TEXT_TAIL) -> str:
    text = text.replace("\n", " ")
    return text if len(text) <= n else "…" + text[-n:]


def panel_origin(visible: tuple[float, float, float, float], position: str,
                 w: float = PANEL_W, h: float = PANEL_H, m: float = MARGIN) -> tuple[float, float]:
    """Bottom-left origin of the panel in Cocoa coordinates (y grows upwards).

    visible = (x, y, width, height) of the screen's visible frame (without menu bar and Dock).
    """
    x0, y0, vw, vh = visible
    if position == "bottom-left":
        return x0 + m, y0 + m
    if position == "bottom-right":
        return x0 + vw - w - m, y0 + m
    if position == "top-center":
        return x0 + (vw - w) / 2, y0 + vh - h - m
    return x0 + (vw - w) / 2, y0 + m


# Rects below are (x, y, w, h). "AX" rects (Accessibility, window server) have a top-left origin at
# the top-left of the primary screen, y growing downwards. Cocoa rects have a bottom-left origin at
# the bottom-left of the primary screen, y growing upwards. screens: [(frame, visible_frame)] in
# Cocoa coordinates, the primary screen first.
def ax_to_cocoa(rect, primary_height: float) -> tuple[float, float, float, float]:
    x, y, w, h = rect
    return x, primary_height - y - h, w, h


def _contains(frame, px: float, py: float) -> bool:
    x, y, w, h = frame
    return x <= px < x + w and y <= py < y + h


def screen_index(screens, rect) -> int:
    """Index of the screen holding the centre of `rect` (Cocoa); else the nearest screen."""
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    for i, (frame, _vis) in enumerate(screens):
        if _contains(frame, cx, cy):
            return i

    def dist(frame) -> float:
        x, y, w, h = frame
        dx = max(x - cx, 0, cx - (x + w))
        dy = max(y - cy, 0, cy - (y + h))
        return dx * dx + dy * dy

    return min(range(len(screens)), key=lambda i: dist(screens[i][0]))


def place_near_anchor(anchor, visible, w: float = PANEL_W, h: float = PANEL_H,
                      gap: float = GAP) -> tuple[float, float]:
    """Panel origin (Cocoa) centred on the anchor, `gap` above it; below it when there is no room
    above; kept inside `visible`."""
    ax, ay, aw, ah = anchor
    vx, vy, vw, vh = visible
    x = ax + aw / 2 - w / 2
    y = ay + ah + gap  # above (y grows upwards)
    if y + h > vy + vh:
        y = ay - gap - h  # below
    x = max(vx, min(x, vx + vw - w))
    y = max(vy, min(y, vy + vh - h))
    return x, y


def choose_origin(position: str, screens, caret=None, field=None, front=None,
                  w: float = PANEL_W, h: float = PANEL_H, m: float = MARGIN,
                  gap: float = GAP) -> tuple[float, float]:
    """Where the panel goes. caret / field / front: AX rects of the caret, the focused element and
    the front window (or None).

    "caret": above the caret; else above the focused element (unless it covers more than
    MAX_FIELD_COVER of its screen); else bottom-centre of the screen with the front window.
    Fixed positions: on the screen with the front window.
    """
    if not screens:
        return 0.0, 0.0
    primary_h = screens[0][0][3]
    if position == "caret":
        for rect, is_field in ((caret, False), (field, True)):
            if rect is None or rect[3] <= 0 or rect[2] < 0:
                continue
            r = ax_to_cocoa(rect, primary_h)
            frame, vis = screens[screen_index(screens, r)]
            if not _contains(frame, r[0] + r[2] / 2, r[1] + r[3] / 2):
                continue  # off every screen: a bogus rect
            if is_field and r[2] * r[3] > MAX_FIELD_COVER * frame[2] * frame[3]:
                continue
            return place_near_anchor(r, vis, w, h, gap)
        position = "bottom-center"
    idx = screen_index(screens, ax_to_cocoa(front, primary_h)) if front else 0
    return panel_origin(screens[idx][1], position, w, h, m)


def front_window_rect():
    """AX-style rect of the frontmost normal window (window server; no AX request, no
    permission needed for bounds), or None."""
    import Quartz as Q

    opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
    for win in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
        if win.get(Q.kCGWindowLayer, 1) == 0:
            b = win.get(Q.kCGWindowBounds)
            if b and b.get("Width", 0) > 1 and b.get("Height", 0) > 1:
                return (b["X"], b["Y"], b["Width"], b["Height"])
    return None


def screen_list():
    """[(frame, visible_frame)] of the screens (Cocoa), the primary screen first."""
    from AppKit import NSScreen

    out = []
    for scr in NSScreen.screens() or []:
        f, v = scr.frame(), scr.visibleFrame()
        out.append(((f.origin.x, f.origin.y, f.size.width, f.size.height),
                    (v.origin.x, v.origin.y, v.size.width, v.size.height)))
    return out


# ---- AppKit parts ----
def _color(rgb, alpha: float = 1.0):
    from AppKit import NSColor

    r, g, b = rgb
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, alpha)


def make_icon(state: str, size: float = 18.0):
    """NSImage of the menu bar icon (drawn on a 64-unit grid, y down, like the Windows icon)."""
    from AppKit import NSBezierPath, NSImage, NSMakeRect, NSMakeSize

    bg = ICON_COLORS.get(state, ICON_COLORS["idle"])

    def draw(rect) -> bool:
        k = size / 64.0

        def R(x0, y0, x1, y1):
            return NSMakeRect(x0 * k, y0 * k, (x1 - x0) * k, (y1 - y0) * k)

        _color(bg).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(R(2, 2, 61, 61), 14 * k, 14 * k).fill()
        white = _color((255, 255, 255))
        white.setFill()
        white.setStroke()
        if state == "error":
            for a, b in (((20, 20), (44, 44)), ((44, 20), (20, 44))):
                p = NSBezierPath.bezierPath()
                p.setLineWidth_(7 * k)
                p.moveToPoint_((a[0] * k, a[1] * k))
                p.lineToPoint_((b[0] * k, b[1] * k))
                p.stroke()
            return True
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(R(24, 10, 40, 36), 8 * k, 8 * k).fill()
        holder = NSBezierPath.bezierPath()  # U-shaped holder: lower half of a circle
        holder.setLineWidth_(4 * k)
        holder.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_clockwise_(
            (32 * k, 32 * k), 15 * k, 0, 180, False
        )
        holder.stroke()
        NSBezierPath.fillRect_(R(30, 46, 33, 52))  # stem
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(R(21, 51, 42, 55), 2 * k, 2 * k).fill()
        return True

    img = NSImage.imageWithSize_flipped_drawingHandler_(NSMakeSize(size, size), True, draw)
    img.setTemplate_(False)
    return img


class Panel:
    """Status panel. All methods: main thread."""

    def __init__(self, position: str = "caret", clock=time.monotonic):
        from AppKit import (
            NSBackingStoreBuffered, NSFont, NSMakeRect, NSPanel, NSStatusWindowLevel, NSTextField,
            NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
            NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
            NSWindowStyleMaskNonactivatingPanel,
        )

        self._position = position
        self._clock = clock
        self._anchor: tuple | None = None  # (caret, field, time) from the last recording start
        p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, PANEL_W, PANEL_H),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False,
        )
        p.setLevel_(NSStatusWindowLevel)
        p.setIgnoresMouseEvents_(True)  # click-through
        p.setHidesOnDeactivate_(False)
        p.setCanHide_(False)
        p.setOpaque_(False)
        p.setHasShadow_(True)
        p.setBackgroundColor_(_color((32, 33, 36), 0.94))
        p.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        view = p.contentView()
        view.setWantsLayer_(True)
        view.layer().setCornerRadius_(10)
        view.layer().setMasksToBounds_(True)

        def label(y, h, font, rgb):
            t = NSTextField.labelWithString_("")
            t.setFrame_(NSMakeRect(14, y, PANEL_W - 28, h))
            t.setFont_(font)
            t.setTextColor_(_color(rgb))
            t.setLineBreakMode_(4)  # truncate tail
            view.addSubview_(t)
            return t

        self._state_lbl = label(40, 22, NSFont.boldSystemFontOfSize_(14), (255, 255, 255))
        self._text_lbl = label(10, 24, NSFont.systemFontOfSize_(13), (207, 210, 214))
        self._win = p
        self._state, self._message, self._text = "idle", "", ""
        self._rec_start = 0.0
        self._hide_at: float | None = None
        self._visible = False
        self._last_render = 0.0

    def set_position(self, position: str) -> None:
        """Applies the next time the panel appears (a visible panel moves now)."""
        self._position = position
        if self._visible:
            self._place()

    def set_anchor(self, caret, field) -> None:
        """Where the input is (AX rects or None), reported at recording start. Used for the next
        placement only, and only while fresh."""
        self._anchor = (caret, field, self._clock())

    def set_state(self, state: str, message: str, now: float) -> None:
        if state == "hidden":
            self.hide()
            self._state, self._hide_at = "idle", None
            return
        starting = state == "recording" and self._state != "recording"
        if starting:
            self._rec_start = now
            self._text = ""
        self._state, self._message = state, message
        self._hide_at = now + HIDE_AFTER[state] if state in HIDE_AFTER else None
        self._render(now)
        if starting and self._visible:
            self._place()  # a new recording: move to where the input is now
        self.show()

    def set_text(self, text: str, now: float) -> None:
        self._text = text
        self._render(now)

    def tick(self, now: float) -> None:
        if self._state == "recording" and now - self._last_render >= 0.25:
            self._render(now)
        if self._visible and self._hide_at is not None and now >= self._hide_at:
            self.hide()

    def _render(self, now: float) -> None:
        self._last_render = now
        self._state_lbl.setStringValue_(status_line(self._state, self._message, now - self._rec_start))
        self._state_lbl.setTextColor_(_color(STATE_COLORS.get(self._state, (255, 255, 255))))
        self._text_lbl.setStringValue_(text_tail(self._text))

    def _place(self) -> None:
        caret = field = None
        anchor, self._anchor = self._anchor, None
        if anchor is not None and self._clock() - anchor[2] <= ANCHOR_FRESH_SECONDS:
            caret, field = anchor[0], anchor[1]
        try:
            front = front_window_rect()
        except Exception:
            log.debug("front window lookup failed", exc_info=True)
            front = None
        screens = screen_list()
        if screens:
            self._win.setFrameOrigin_(choose_origin(self._position, screens, caret, field, front))

    def show(self) -> None:
        if not self._visible:
            self._place()
            self._win.orderFrontRegardless()  # shows without activating this app
            self._visible = True

    def hide(self) -> None:
        if self._visible:
            self._win.orderOut_(None)
            self._visible = False

    @property
    def visible(self) -> bool:
        return self._visible


def _menu_target_class():
    """NSObject subclass that forwards menu actions to Python callables (defined once)."""
    import objc
    from Foundation import NSObject

    try:
        return objc.lookUpClass("HaasMenuTarget")
    except objc.nosuchclass_error:
        pass

    class HaasMenuTarget(NSObject):
        def initWithHandlers_(self, handlers):
            self = objc.super(HaasMenuTarget, self).init()
            if self is None:
                return None
            self.handlers = handlers
            return self

        def fire_(self, sender):
            fn = self.handlers.get(sender.tag())
            if fn is not None:
                try:
                    fn()
                except Exception as e:
                    log.exception("menu action failed: %s", sender.title())
                    on_error = self.handlers.get("error")
                    if on_error is not None:  # never fail silently: show it on screen too
                        try:
                            on_error(str(sender.title()), e)
                        except Exception:
                            log.exception("menu error report failed")

        def menuNeedsUpdate_(self, menu):
            fn = self.handlers.get("refresh")
            if fn is not None:
                try:
                    fn()
                except Exception:
                    log.exception("menu refresh failed")

    return HaasMenuTarget


class StatusIcon:
    """Menu bar icon and its menu. items: [(title, callable or Toggle) or None for a separator]."""

    def __init__(self, items: list, key_label: str, on_error=None):
        from AppKit import NSMenu, NSMenuItem, NSSquareStatusItemLength, NSStatusBar

        self._on_error = on_error  # (menu title, exception) -> None

        self._key = key_label
        self._item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSSquareStatusItemLength)
        handlers = {"error": on_error}
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        target = _menu_target_class().alloc().initWithHandlers_(handlers)
        toggles: list = []
        for i, entry in enumerate(items):
            if entry is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            title, fn = entry
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "fire:", "")
            mi.setTarget_(target)
            mi.setTag_(i)
            if isinstance(fn, Toggle):
                handlers[i] = (lambda tg: lambda: tg.set(not tg.get()))(fn)
                toggles.append((mi, fn))
            else:
                handlers[i] = fn
            menu.addItem_(mi)

        def refresh_toggles() -> None:
            from AppKit import NSControlStateValueOff, NSControlStateValueOn

            for mi, tg in toggles:
                mi.setState_(NSControlStateValueOn if tg.get() else NSControlStateValueOff)

        handlers["refresh"] = refresh_toggles
        menu.setDelegate_(target)
        refresh_toggles()
        self._target = target  # keep alive: NSMenuItem holds its target weakly
        self._item.setMenu_(menu)
        self._icons: dict = {}
        self._state = ""
        self.set_state("loading")

    def set_key_label(self, key_label: str) -> None:
        self._key = key_label
        state, self._state = self._state, ""
        self.set_state(state)  # refresh the tooltip

    def set_state(self, state: str) -> None:
        state = icon_state(state)
        if state == self._state:
            return
        self._state = state
        if state not in self._icons:
            self._icons[state] = make_icon(state)
        b = self._item.button()
        b.setImage_(self._icons[state])
        b.setToolTip_(TOOLTIPS.get(state, "Haas-onLinK").format(key=self._key))

    @property
    def state(self) -> str:
        return self._state

    def remove(self) -> None:
        from AppKit import NSStatusBar

        NSStatusBar.systemStatusBar().removeStatusItem_(self._item)


class UiHub:
    """Controller notifier: queues from any thread; pump() (main thread) updates panel and icon."""

    def __init__(self, panel, icon, echo: Callable[[str, str], None] | None = None,
                 clock=time.monotonic):
        self.panel = panel
        self.icon = icon
        self._echo = echo
        self._clock = clock
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self.last_result = ""
        self.engine_ready = False
        self._icon_revert_at: float | None = None

    # any thread
    def set_state(self, state: str, message: str) -> None:
        self._q.put(("state", state, message))
        if self._echo is not None and state != "hidden" and message:
            try:
                self._echo(state, message)
            except Exception:
                pass

    def set_text(self, text: str) -> None:
        self._q.put(("text", text))

    def set_anchor(self, caret, field) -> None:
        """Input position for the panel (queued before the state that shows it)."""
        self._q.put(("anchor", caret, field))

    def set_last_result(self, text: str) -> None:
        self.last_result = text

    def call(self, fn: Callable[[], None]) -> None:
        """Run fn on the main thread at the next pump."""
        self._q.put(("call", fn))

    # main thread
    def pump(self) -> None:
        now = self._clock()
        while True:
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                break
            try:
                if item[0] == "state":
                    _, state, message = item
                    self.panel.set_state(state, message, now)
                    self.icon.set_state(state)
                    revert = state == "error" and self.engine_ready
                    self._icon_revert_at = now + ERROR_ICON_SECONDS if revert else None
                elif item[0] == "text":
                    self.panel.set_text(item[1], now)
                elif item[0] == "anchor":
                    self.panel.set_anchor(item[1], item[2])
                else:
                    item[1]()
            except Exception:
                log.exception("ui update failed")
        if self._icon_revert_at is not None and now >= self._icon_revert_at:
            self._icon_revert_at = None
            self.icon.set_state("idle")
        try:
            self.panel.tick(now)
        except Exception:
            log.exception("panel tick failed")
