"""Panel placement near the input position (pure functions; no window is shown)."""

import pytest

from haas_onlink import ui
from haas_onlink.config import PANEL_POSITION_LABELS, PANEL_POSITIONS, Config, load_config
from haas_onlink.focus import FocusGuard, Target
from haas_onlink.ui import ax_to_cocoa, choose_origin, place_near_anchor, screen_index

W, H, GAP, M = 560, 74, 12, 16
# Primary screen 1920x1080 with a 25 pt menu bar and a 60 pt Dock at the bottom.
PRIMARY = ((0, 0, 1920, 1080), (0, 60, 1920, 995))
# Second screen to the right, 2560x1440, its bottom 200 pt below the primary's bottom.
RIGHT = ((1920, -200, 2560, 1440), (1920, -200, 2560, 1415))
SCREENS = [PRIMARY, RIGHT]


def test_ax_to_cocoa_flips_y():
    assert ax_to_cocoa((100, 0, 10, 20), 1080) == (100, 1060, 10, 20)
    assert ax_to_cocoa((100, 1060, 10, 20), 1080) == (100, 0, 10, 20)


def test_above_the_anchor_centred():
    anchor = (1000, 500, 2, 18)  # Cocoa
    x, y = place_near_anchor(anchor, PRIMARY[1], W, H, GAP)
    assert x == 1001 - W / 2 and y == 500 + 18 + GAP


def test_below_when_no_room_above():
    anchor = (1000, 1030, 2, 18)  # near the top of the visible frame (top = 1055)
    _, y = place_near_anchor(anchor, PRIMARY[1], W, H, GAP)
    assert y == 1030 - GAP - H


def test_kept_inside_the_screen_edges():
    vis = PRIMARY[1]
    assert place_near_anchor((3, 500, 2, 18), vis, W, H, GAP)[0] == 0
    assert place_near_anchor((1915, 500, 2, 18), vis, W, H, GAP)[0] == 1920 - W
    # a tall field reaching the bottom and top: clamped inside
    x, y = place_near_anchor((800, 0, 100, 1080), vis, W, H, GAP)
    assert vis[1] <= y <= vis[1] + vis[3] - H


def test_screen_index_and_nearest():
    assert screen_index(SCREENS, (100, 100, 10, 10)) == 0
    assert screen_index(SCREENS, (3000, 900, 10, 10)) == 1
    assert screen_index(SCREENS, (3000, -190, 10, 10)) == 1  # below the primary's bottom
    assert screen_index(SCREENS, (-500, 500, 10, 10)) == 0  # off every screen: nearest


def test_caret_on_the_primary_screen():
    caret = (700, 300, 2, 18)  # AX: 300 pt from the top
    x, y = choose_origin("caret", SCREENS, caret=caret)
    assert x == 701 - W / 2
    assert y == (1080 - 300 - 18) + 18 + GAP  # just above the caret


def test_caret_on_the_second_screen():
    # AX y of the right screen's top = 1080 - (−200 + 1440) = −160
    caret = (2500, -100, 2, 20)
    x, y = choose_origin("caret", SCREENS, caret=caret)
    cocoa_y = 1080 - (-100) - 20
    assert x == 2501 - W / 2 and 1920 <= x
    assert y == cocoa_y - GAP - H  # top edge of that screen: below the caret instead


def test_field_used_when_no_caret_and_big_fields_skipped():
    field = (600, 400, 300, 24)
    x, y = choose_origin("caret", SCREENS, field=field)
    assert x == 750 - W / 2 and y == (1080 - 400 - 24) + 24 + GAP
    page = (0, 25, 1920, 1000)  # a whole document: not used
    front = (2000, 100, 800, 600)  # front window on the right screen
    assert choose_origin("caret", SCREENS, field=page, front=front) == (1920 + (2560 - W) / 2, -200 + M)


def test_no_anchor_bottom_centre_of_the_front_windows_screen():
    assert choose_origin("caret", SCREENS) == ((1920 - W) / 2, 60 + M)  # no front window: primary
    assert choose_origin("caret", SCREENS, front=(2200, 300, 500, 400)) == (1920 + (2560 - W) / 2, -200 + M)


def test_bogus_caret_off_screen_is_ignored():
    assert choose_origin("caret", SCREENS, caret=(-5000, -5000, 1, 18)) == ((1920 - W) / 2, 60 + M)
    assert choose_origin("caret", SCREENS, caret=(700, 300, 0, 0)) == ((1920 - W) / 2, 60 + M)


def test_fixed_positions_follow_the_front_window():
    front = (2200, 300, 500, 400)
    assert choose_origin("top-center", SCREENS, front=front) == (1920 + (2560 - W) / 2, -200 + 1415 - H - M)
    assert choose_origin("bottom-left", SCREENS, caret=(700, 300, 2, 18)) == (M, 60 + M)  # caret ignored


def test_config_caret_is_default_and_listed():
    assert Config().panel_position == "caret" and "caret" in PANEL_POSITIONS
    assert PANEL_POSITION_LABELS[0] == ("caret", "入力位置の近く")
    assert [n for n, _ in PANEL_POSITION_LABELS] == list(PANEL_POSITIONS)


def test_config_accepts_caret(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('panel_position = "bottom-left"\n', encoding="utf-8")
    assert load_config(p).panel_position == "bottom-left"
    p.write_text('panel_position = "caret"\n', encoding="utf-8")
    assert load_config(p).panel_position == "caret"


# ---- the guard reports where the input is ----
class Probe:
    def __init__(self, caret, frame=(10, 20, 300, 24), target=Target(10, "el")):
        self.c, self.frame, self.t = caret, frame, target
        self.frames_asked = 0

    def target(self):
        return self.t

    def is_secure_field(self, el):
        return False

    def caret(self, el):
        return self.c

    def element_frame(self, el):
        self.frames_asked += 1
        return self.frame


def make_guard(probe):
    got = []
    g = FocusGuard(password_interval=0.0, probe=probe, secure_fn=lambda: False,
                   on_anchor=lambda c, f: got.append((c, f)))
    return g, got


def test_guard_reports_caret_without_extra_requests():
    probe = Probe(caret=(5, 6, 1, 18))
    g, got = make_guard(probe)
    assert g.begin()[0]
    assert got == [((5, 6, 1, 18), None)] and probe.frames_asked == 0


def test_guard_falls_back_to_field_frame():
    probe = Probe(caret=(12, 0, 0, 0))  # text offset only, no bounds
    g, got = make_guard(probe)
    g.begin()
    assert got == [(None, (10, 20, 300, 24))]


def test_guard_reports_nothing_found_and_survives_errors():
    g, got = make_guard(Probe(caret=None, target=None))
    assert g.begin()[0] is False and got == [(None, None)]

    class Broken(Probe):
        def element_frame(self, el):
            raise RuntimeError("ax")

    g, got = make_guard(Broken(caret=None))
    assert g.begin()[0] and got == [(None, None)]


def test_hub_passes_anchor_before_the_state():
    calls = []

    class Panel:
        def set_anchor(self, c, f):
            calls.append(("anchor", c, f))

        def set_state(self, s, m, now):
            calls.append(("state", s))

        def tick(self, now):
            pass

    class Icon:
        def set_state(self, s):
            pass

    hub = ui.UiHub(Panel(), Icon(), clock=lambda: 0.0)
    hub.set_anchor((1, 2, 3, 4), None)
    hub.set_state("recording", "● 録音中")
    hub.pump()
    assert calls == [("anchor", (1, 2, 3, 4), None), ("state", "recording")]


def test_panel_uses_fresh_anchor_once(monkeypatch):
    from AppKit import NSApplication

    NSApplication.sharedApplication()
    t = {"now": 0.0}
    panel = ui.Panel("caret", clock=lambda: t["now"])
    monkeypatch.setattr(ui, "screen_list", lambda: SCREENS)
    monkeypatch.setattr(ui, "front_window_rect", lambda: None)
    origins = []

    class FakeWin:
        def setFrameOrigin_(self, o):
            origins.append(o)

    panel._win = FakeWin()
    panel.set_anchor((700, 300, 2, 18), None)
    panel._place()
    panel._place()  # used once: the next placement falls back
    panel.set_anchor((700, 300, 2, 18), None)
    t["now"] = ui.ANCHOR_FRESH_SECONDS + 1  # stale
    panel._place()
    assert origins[0] == pytest.approx((701 - W / 2, 1080 - 300 + GAP))
    assert origins[1] == origins[2] == ((1920 - W) / 2, 60 + M)
