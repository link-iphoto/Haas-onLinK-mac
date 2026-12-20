"""UI helpers and the notifier hub (no windows are shown)."""

from haas_onlink import ui


def test_icon_state_and_status_line():
    assert ui.icon_state("hidden") == "idle" and ui.icon_state("cancel") == "idle"
    assert ui.icon_state("recording") == "recording"
    assert ui.status_line("recording", "● 録音中", 75.4) == "● 録音中 1:15"
    assert ui.status_line("idle", "✓ 3文字を挿入", 99) == "✓ 3文字を挿入"


def test_text_tail():
    assert ui.text_tail("短い") == "短い"
    long = "あ" * 50 + "おわり"
    out = ui.text_tail(long)
    assert out.startswith("…") and out.endswith("おわり") and len(out) == ui.TEXT_TAIL + 1


def test_panel_origin_positions():
    vis = (0, 50, 1000, 700)  # Dock at the bottom: visible frame starts at y=50
    assert ui.panel_origin(vis, "bottom-center", 560, 74, 16) == (220, 66)
    assert ui.panel_origin(vis, "bottom-left", 560, 74, 16) == (16, 66)
    assert ui.panel_origin(vis, "bottom-right", 560, 74, 16) == (424, 66)
    assert ui.panel_origin(vis, "top-center", 560, 74, 16) == (220, 50 + 700 - 74 - 16)


def test_icon_colors_follow_the_spec():
    c = ui.ICON_COLORS
    assert c["idle"] == c["warn"] and c["loading"] == c["finalizing"]
    assert c["recording"] == c["error"] and c["idle"] != c["recording"] != c["loading"]


def test_make_icon_draws_every_state():
    from AppKit import NSApplication

    NSApplication.sharedApplication()
    for st in ("loading", "idle", "recording", "finalizing", "warn", "error"):
        img = ui.make_icon(st)
        assert img.size().width == 18 and img.TIFFRepresentation() is not None


class FakePanel:
    def __init__(self):
        self.calls = []

    def set_state(self, state, message, now):
        self.calls.append(("state", state, message))

    def set_text(self, text, now):
        self.calls.append(("text", text))

    def tick(self, now):
        self.calls.append(("tick",))


class FakeIcon:
    def __init__(self):
        self.states = []

    def set_state(self, state):
        self.states.append(state)


def make_hub():
    t = {"now": 0.0}
    echoed = []
    hub = ui.UiHub(FakePanel(), FakeIcon(), echo=lambda s, m: echoed.append((s, m)),
                   clock=lambda: t["now"])
    return hub, t, echoed


def test_hub_queues_until_pump_and_echoes_states_only():
    hub, t, echoed = make_hub()
    hub.set_state("recording", "● 録音中")
    hub.set_text("こんにちは")
    hub.set_state("hidden", "")
    assert hub.panel.calls == []  # nothing touches AppKit before pump()
    hub.pump()
    assert hub.panel.calls[:3] == [("state", "recording", "● 録音中"), ("text", "こんにちは"),
                                   ("state", "hidden", "")]
    assert hub.icon.states == ["recording", "hidden"]
    assert echoed == [("recording", "● 録音中")]  # recognized text is never echoed


def test_hub_error_icon_reverts_only_when_engine_ready():
    hub, t, _ = make_hub()
    hub.set_state("error", "⚠ モデルの読み込みに失敗")
    hub.pump()
    t["now"] = 100
    hub.pump()
    assert hub.icon.states == ["error"]  # engine never loaded: keep showing the error
    hub.engine_ready = True
    hub.set_state("error", "⚠ エラー")
    hub.pump()
    t["now"] = 100 + ui.ERROR_ICON_SECONDS + 1
    hub.pump()
    assert hub.icon.states[-1] == "idle"


def test_hub_call_runs_on_pump_and_survives_errors():
    hub, t, _ = make_hub()
    ran = []
    hub.call(lambda: 1 / 0)
    hub.call(lambda: ran.append(1))
    hub.pump()
    assert ran == [1]


def test_hub_last_result():
    hub, _, _ = make_hub()
    hub.set_last_result("結果")
    assert hub.last_result == "結果"


def test_misdict_window_register_and_delete(tmp_path):
    from AppKit import NSApplication, NSIndexSet

    from haas_onlink.misdict import MisrecognitionStore
    from haas_onlink.misdict_window import MisdictWindow

    NSApplication.sharedApplication()
    store = MisrecognitionStore(tmp_path / "m.json")
    w = MisdictWindow(store, lambda: ["今日はタッチ悪い天気", "二行目\nの続き"])
    w._build()  # not shown on screen
    w.refresh()
    assert w._recent.string() == "今日はタッチ悪い天気\n二行目 の続き"
    w._recent.setSelectedRange_((3, 5))
    w.use_selection()
    assert w._wrong.stringValue() == "タッチ悪い" and w._right.stringValue() == ""
    w._right.setStringValue_("たち悪い")
    w.add()
    assert store.entries() == [("タッチ悪い", "たち悪い")] and w.rows == ["タッチ悪い → たち悪い"]
    w._wrong.setStringValue_("同じ")
    w._right.setStringValue_("同じ")
    w.add()
    assert w._err.stringValue() and len(store.entries()) == 1
    w._table.selectRowIndexes_byExtendingSelection_(NSIndexSet.indexSetWithIndex_(0), False)
    w.delete()
    assert store.entries() == [] and w.rows == []
    w._win.close()
    assert not w.is_open


def test_menu_errors_are_reported_on_screen():
    from AppKit import NSApplication

    NSApplication.sharedApplication()
    errors = []

    def boom():
        raise TypeError("x")

    icon = ui.StatusIcon([("誤変換辞書…", boom)], "右Control", on_error=lambda t, e: errors.append((t, str(e))))
    try:
        item = icon._item.menu().itemAtIndex_(0)
        icon._target.fire_(item)
        assert errors == [("誤変換辞書…", "x")]
    finally:
        icon.remove()


def test_recent_results_is_a_property():
    """The dictionary window reads controller.recent_results without calling it."""
    from haas_onlink.controller import Controller

    assert isinstance(Controller.__dict__["recent_results"], property)
