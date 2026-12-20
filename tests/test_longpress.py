from haas_onlink.longpress import (
    CANCEL, MODE_HANDSFREE, MODE_PTT, OTHER_DOWN, RCTRL_DOWN, RCTRL_UP,
    START_HANDSFREE, START_PTT, STOP, TAP_DISCARD, GestureDetector, KeyEvent,
)


def ev(kind, t, injected=False, mod=False):
    return KeyEvent(kind, injected, t, mod)


def det():
    return GestureDetector(250, 350)


def press(d, t0, dur):
    """Down at t0, up at t0+dur. Emulates the controller's mode changes. Returns all actions."""
    acts = d.feed(ev(RCTRL_DOWN, t0))
    if START_PTT in acts:
        d.set_recording(MODE_PTT)
    up = d.feed(ev(RCTRL_UP, t0 + dur))
    acts += up
    if TAP_DISCARD in up:
        d.set_recording(None, keep_tap=True)
    elif STOP in up:
        d.set_recording(None)
    elif START_HANDSFREE in up:
        d.set_recording(None, keep_tap=True)
        d.set_recording(MODE_HANDSFREE)
    return acts


def test_ptt_starts_instantly_on_down():
    d = det()
    assert d.feed(ev(RCTRL_DOWN, 0.0)) == [START_PTT]
    assert d.feed(ev(RCTRL_DOWN, 0.03)) == []  # auto-repeat


def test_tap_is_discarded():
    d = det()
    assert press(d, 0.0, 0.1) == [START_PTT, TAP_DISCARD]


def test_hold_stops_on_release():
    d = det()
    assert press(d, 0.0, 0.5) == [START_PTT, STOP]


def test_hold_exactly_tap_ms_is_stop():
    d = det()
    assert press(d, 0.0, 0.25) == [START_PTT, STOP]


def test_non_modifier_key_cancels_modifier_does_not():
    d = det()
    d.feed(ev(RCTRL_DOWN, 0.0))
    d.set_recording(MODE_PTT)
    assert d.feed(ev(OTHER_DOWN, 0.1, mod=True)) == []
    assert d.feed(ev(OTHER_DOWN, 0.2, mod=False)) == [CANCEL]


def test_ptt_stop_on_up_with_modifier_pressed():
    d = det()
    d.feed(ev(RCTRL_DOWN, 0.0))
    d.set_recording(MODE_PTT)
    d.feed(ev(OTHER_DOWN, 0.3, mod=True))
    assert d.feed(ev(RCTRL_UP, 0.8)) == [STOP]


def test_double_tap_starts_handsfree():
    d = det()
    assert press(d, 0.0, 0.1) == [START_PTT, TAP_DISCARD]
    assert press(d, 0.3, 0.1) == [START_PTT, START_HANDSFREE]  # gap 0.2s
    assert d.mode == MODE_HANDSFREE


def test_slow_double_tap_gives_two_discards():
    d = det()
    assert press(d, 0.0, 0.1) == [START_PTT, TAP_DISCARD]
    assert press(d, 0.1 + 0.5, 0.1) == [START_PTT, TAP_DISCARD]
    assert d.mode is None


def test_tap_then_hold_is_ptt():
    d = det()
    press(d, 0.0, 0.1)
    assert press(d, 0.3, 0.6) == [START_PTT, STOP]


def test_key_between_taps_breaks_double_tap():
    d = det()
    press(d, 0.0, 0.1)
    d.feed(ev(OTHER_DOWN, 0.15))
    assert press(d, 0.25, 0.1) == [START_PTT, TAP_DISCARD]


def test_handsfree_stop_tap_does_not_chain():
    d = det()
    press(d, 0.0, 0.1)
    press(d, 0.3, 0.1)
    assert d.mode == MODE_HANDSFREE
    acts = press(d, 5.0, 0.1)
    assert acts == [STOP]
    assert d.mode is None
    # a single tap right after the stop is just a first tap, not a hands-free start
    assert press(d, 5.3, 0.1) == [START_PTT, TAP_DISCARD]


def test_handsfree_stop_not_triggered_by_other_key():
    d = det()
    d.set_recording(MODE_HANDSFREE)
    d.feed(ev(RCTRL_DOWN, 0.0))
    d.feed(ev(OTHER_DOWN, 0.1))
    assert d.feed(ev(RCTRL_UP, 0.2)) == []


def test_set_recording_clears_tap_memory():
    d = det()
    press(d, 0.0, 0.1)
    d.set_recording(MODE_HANDSFREE)
    d.set_recording(None)
    assert press(d, 0.2, 0.1) == [START_PTT, TAP_DISCARD]


def test_injected_ignored():
    d = det()
    assert d.feed(ev(RCTRL_DOWN, 0.0, injected=True)) == []
    d.feed(ev(RCTRL_DOWN, 1.0))
    d.set_recording(MODE_PTT)
    assert d.feed(ev(OTHER_DOWN, 1.1, injected=True)) == []
    assert d.feed(ev(RCTRL_UP, 1.2, injected=True)) == []


def test_lost_up_ptt_tap_and_hold():
    d = det()
    d.feed(ev(RCTRL_DOWN, 0.0))
    d.set_recording(MODE_PTT)
    assert d.lost_up(0.1) == [TAP_DISCARD]
    d2 = det()
    d2.feed(ev(RCTRL_DOWN, 0.0))
    d2.set_recording(MODE_PTT)
    assert d2.lost_up(2.0) == [STOP]


def test_lost_up_handsfree_never_stops():
    d = det()
    d.set_recording(MODE_HANDSFREE)
    d.feed(ev(RCTRL_DOWN, 0.0))
    assert d.lost_up(0.1) == []
    assert not d.held
