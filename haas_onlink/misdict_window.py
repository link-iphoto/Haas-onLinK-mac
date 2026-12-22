"""Misrecognition dictionary window (AppKit, spec correction-plan.md 6.3). Main thread only.

A normal window that takes focus (unlike the panel). Recent results live in memory only.
Select part of a recent result and right-click → 「誤変換として登録…」 (or press the button) to copy
the selection into 「誤り」. Saved through MisrecognitionStore (data/misrecognition.json); entries
apply from the next recording.
"""

from __future__ import annotations

import logging

log = logging.getLogger("haas_onlink.misdict_window")

WARNING = "登録した誤りは、いつでも置き換わります。普段使う言葉は登録しないでください。"
TITLE = "誤変換辞書 - Haas-onLinK"
W, H = 540, 540


def _one_line(t: str) -> str:
    return t.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def _controller_class():
    """NSObject subclass: button/field actions, table data source, text view context menu."""
    import objc
    from Foundation import NSObject

    try:
        return objc.lookUpClass("HaasMisdictController")
    except objc.nosuchclass_error:
        pass

    class HaasMisdictController(NSObject):
        def initWithOwner_(self, owner):
            self = objc.super(HaasMisdictController, self).init()
            if self is None:
                return None
            self.owner = owner
            return self

        @objc.python_method
        def _safe(self, fn):
            try:
                fn()
            except Exception:
                log.exception("dictionary window action failed")

        def add_(self, sender):
            self._safe(self.owner.add)

        def delete_(self, sender):
            self._safe(self.owner.delete)

        def useSelection_(self, sender):
            self._safe(self.owner.use_selection)

        # NSTableViewDataSource
        def numberOfRowsInTableView_(self, table):
            return len(self.owner.rows)

        def tableView_objectValueForTableColumn_row_(self, table, column, row):
            rows = self.owner.rows
            return rows[row] if 0 <= row < len(rows) else ""

        # NSTextViewDelegate: add our item on top of the standard context menu
        def textView_menu_forEvent_atIndex_(self, view, menu, event, index):
            from AppKit import NSMenuItem

            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("誤変換として登録…", "useSelection:", "")
            item.setTarget_(self)
            menu.insertItem_atIndex_(NSMenuItem.separatorItem(), 0)
            menu.insertItem_atIndex_(item, 0)
            return menu

        # NSWindowDelegate
        def windowWillClose_(self, note):
            self._safe(self.owner.closed)

    return HaasMisdictController


def activate_app() -> None:
    """Bring this menu-bar-only (accessory) app to the front so its window gets key presses.

    It is not active when its menu bar menu is used. macOS 14+ activates cooperatively (only after
    the user's own action, such as choosing the menu item); callers also use orderFrontRegardless()
    so the window is on top even if the activation is declined.
    """
    from AppKit import NSApplication

    app = NSApplication.sharedApplication()
    if app.respondsToSelector_("activate"):
        app.activate()  # macOS 14+
    else:
        app.activateIgnoringOtherApps_(True)


def install_edit_menu(app) -> None:
    """Accessory apps have no main menu, so Cmd+C/V/X/A/Z would not work in text fields."""
    from AppKit import NSMenu, NSMenuItem

    if app.mainMenu() is not None and app.mainMenu().numberOfItems() > 0:
        return
    main = NSMenu.alloc().init()
    edit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("編集", None, "")
    edit = NSMenu.alloc().initWithTitle_("編集")
    for title, action, key in (
        ("取り消す", "undo:", "z"), ("やり直す", "redo:", "Z"), (None, None, None),
        ("カット", "cut:", "x"), ("コピー", "copy:", "c"), ("ペースト", "paste:", "v"),
        ("すべてを選択", "selectAll:", "a"), (None, None, None), ("閉じる", "performClose:", "w"),
    ):
        if title is None:
            edit.addItem_(NSMenuItem.separatorItem())
        else:
            edit.addItem_(NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key))
    edit_item.setSubmenu_(edit)
    main.addItem_(edit_item)
    app.setMainMenu_(main)


class MisdictWindow:
    def __init__(self, store, recent_fn):
        self._store = store
        self._recent_fn = recent_fn  # () -> list[str], newest first
        self._win = None
        self._ctl = None
        self.rows: list[str] = []
        self._entries: list[tuple[str, str]] = []

    @property
    def is_open(self) -> bool:
        return self._win is not None

    def show(self) -> None:
        if self._win is None:
            self._build()
        self.refresh()
        self._err.setStringValue_(getattr(self._store, "load_error", "") or "")
        activate_app()
        self._win.makeKeyAndOrderFront_(None)
        self._win.orderFrontRegardless()
        self._win.makeFirstResponder_(self._wrong)

    # ---- construction ----
    def _build(self) -> None:
        from AppKit import (
            NSBackingStoreBuffered, NSBezelStyleRounded, NSButton, NSColor, NSFont, NSMakeRect,
            NSScrollView, NSTableColumn, NSTableView, NSTextField, NSTextView, NSWindow,
            NSWindowStyleMaskClosable, NSWindowStyleMaskMiniaturizable, NSWindowStyleMaskTitled,
        )

        ctl = self._ctl = _controller_class().alloc().initWithOwner_(self)
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, H),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable,
            NSBackingStoreBuffered, False,
        )
        win.setTitle_(TITLE)
        win.setReleasedWhenClosed_(False)
        win.setDelegate_(ctl)
        win.center()
        view = win.contentView()
        pad = 14
        inner = W - 2 * pad

        def label(text, x, y, w, h=18, size=13, color=None):
            t = NSTextField.labelWithString_(text)
            t.setFrame_(NSMakeRect(x, y, w, h))
            t.setFont_(NSFont.systemFontOfSize_(size))
            if color is not None:
                t.setTextColor_(color)
            view.addSubview_(t)
            return t

        def button(title, x, y, w, action):
            b = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, w, 30))
            b.setTitle_(title)
            b.setBezelStyle_(NSBezelStyleRounded)
            b.setTarget_(ctl)
            b.setAction_(action)
            view.addSubview_(b)
            return b

        label("最近の結果(一部を選んで右クリック →「誤変換として登録…」)", pad, H - 32, inner)
        sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(pad, H - 150, inner, 112))
        sv.setHasVerticalScroller_(True)
        sv.setBorderType_(2)  # bezel
        tv = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, inner, 112))
        tv.setEditable_(False)
        tv.setSelectable_(True)
        tv.setRichText_(False)
        tv.setFont_(NSFont.systemFontOfSize_(13))
        tv.setDelegate_(ctl)
        tv.setAutoresizingMask_(2)  # width sizable
        sv.setDocumentView_(tv)
        view.addSubview_(sv)
        self._recent = tv
        button("選んだ部分を「誤り」へ", W - pad - 190, H - 184, 190, "useSelection:")

        y = H - 224
        label("誤り", pad, y + 4, 50)
        self._wrong = NSTextField.alloc().initWithFrame_(NSMakeRect(pad + 56, y, inner - 56 - 90, 24))
        y2 = y - 32
        label("正しい", pad, y2 + 4, 50)
        self._right = NSTextField.alloc().initWithFrame_(NSMakeRect(pad + 56, y2, inner - 56 - 90, 24))
        for f in (self._wrong, self._right):
            f.setTarget_(ctl)
            f.setAction_("add:")  # Enter registers
            f.setFont_(NSFont.systemFontOfSize_(13))
            view.addSubview_(f)
        button("登録", W - pad - 80, y2 + 12, 80, "add:")

        self._err = label("", pad, y2 - 30, inner, 20, 12, NSColor.systemRedColor())
        label("登録済み", pad, y2 - 54, inner)
        tsv = NSScrollView.alloc().initWithFrame_(NSMakeRect(pad, 76, inner, y2 - 54 - 76 - 6))
        tsv.setHasVerticalScroller_(True)
        tsv.setBorderType_(2)
        table = NSTableView.alloc().initWithFrame_(tsv.bounds())
        col = NSTableColumn.alloc().initWithIdentifier_("entry")
        col.setWidth_(inner - 20)
        col.setEditable_(False)
        table.addTableColumn_(col)
        table.setHeaderView_(None)
        table.setDataSource_(ctl)
        table.setAllowsEmptySelection_(True)
        tsv.setDocumentView_(table)
        view.addSubview_(tsv)
        self._table = table
        button("削除", W - pad - 80, 40, 80, "delete:")
        label(WARNING, pad, 12, inner, 18, 11, NSColor.secondaryLabelColor())
        self._win = win

    # ---- actions (main thread) ----
    def refresh(self) -> None:
        if self._win is None:
            return
        lines = [_one_line(t) for t in self._recent_fn()]
        self._recent.setString_("\n".join(lines))
        self._entries = self._store.entries()
        self.rows = [f"{w} → {r}" for w, r in self._entries]
        self._table.reloadData()

    def use_selection(self) -> None:
        r = self._recent.selectedRange()
        if r.length == 0:
            self._err.setStringValue_("最近の結果から、誤っている部分を選んでください")
            return
        text = self._recent.string()
        sel = _one_line(text[r.location:r.location + r.length]).strip()
        if sel:
            self._wrong.setStringValue_(sel)
            self._right.setStringValue_("")
            self._err.setStringValue_("")
            self._win.makeFirstResponder_(self._right)

    def add(self) -> None:
        try:
            self._store.add(self._wrong.stringValue(), self._right.stringValue())
        except ValueError as e:
            self._err.setStringValue_(str(e))
            return
        self._err.setStringValue_("")
        self._wrong.setStringValue_("")
        self._right.setStringValue_("")
        self.refresh()
        self._win.makeFirstResponder_(self._wrong)

    def delete(self) -> None:
        row = self._table.selectedRow()
        if row < 0 or row >= len(self._entries):
            self._err.setStringValue_("削除する行を選んでください")
            return
        try:
            self._store.remove(self._entries[row][0])
        except ValueError as e:
            self._err.setStringValue_(str(e))
            return
        self._err.setStringValue_("")
        self.refresh()

    def closed(self) -> None:
        """Window closed: drop it (rebuilt on the next show)."""
        self._win = None
