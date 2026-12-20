from haas_onlink.live_insert import LiveInserter, compute_diff


def test_append():
    assert compute_diff("こんにちは", "こんにちは世界") == (0, "世界")


def test_rewrite_within_limit():
    assert compute_diff("今日は早く", "今日は速く") == (2, "速く")


def test_rewrite_over_limit_appends_only():
    typed = "あ" * 12
    new = "い" * 13
    assert compute_diff(typed, new, max_backspace=10) == (0, "い")


def test_rewrite_disabled():
    assert compute_diff("abc", "abd!", rewrite_allowed=False) == (0, "!")
    assert compute_diff("abc", "ab", rewrite_allowed=False) == (0, "")


def test_surrogate_counts_code_points():
    assert compute_diff("a😀", "a😁", 10) == (1, "😁")
    assert compute_diff("😀😀", "😀", 10) == (1, "")


class Rec:
    def __init__(self):
        self.calls = []

    def __call__(self, bs, text):
        self.calls.append((bs, text))


def test_modifier_hold_buffers_then_flushes():
    rec = Rec()
    mods = ["LCONTROL"]
    ins = LiveInserter(rec, lambda: mods, 10)
    assert ins.update("こんにちは") is False
    assert rec.calls == []
    assert ins.update("こんにちは世界") is False
    mods.clear()
    assert ins.sync() is True
    assert rec.calls == [(0, "こんにちは世界")]
    assert ins.typed == "こんにちは世界"


def test_inserter_rewrite_and_disable():
    rec = Rec()
    ins = LiveInserter(rec, lambda: [], 10)
    ins.update("今日は早く")
    ins.update("今日は速く")
    assert rec.calls == [(0, "今日は早く"), (2, "速く")]
    ins.disable_rewrite()
    ins.update("今日は遅く")
    assert len(rec.calls) == 2
    assert ins.typed == "今日は速く"


def test_inserter_strips_control_chars():
    rec = Rec()
    ins = LiveInserter(rec, lambda: [], 10)
    ins.update("a\nb")
    assert rec.calls == [(0, "ab")]


class ProgSender:
    def __init__(self, result=None, exc=None):
        self.result, self.exc, self.calls = result, exc, []

    def __call__(self, bs, text):
        self.calls.append((bs, text))
        if self.exc:
            raise self.exc
        return self.result


def test_partial_send_keeps_typed_consistent():
    import pytest

    err = OSError("blocked")
    err.progress = (1, 1)
    ins = LiveInserter(ProgSender(exc=err), lambda: [], 10)
    ins.typed = "abc"
    with pytest.raises(OSError):
        ins.update("abXYZ")
    assert ins.typed == "abX"
    assert ins.rewrite_allowed is False


def test_partial_send_without_error_stays_pending_then_completes():
    s = ProgSender(result=(1, 0))
    ins = LiveInserter(s, lambda: [], 10)
    ins.typed = "abc"
    assert ins.update("abXY") is False
    assert ins.typed == "ab" and ins.pending
    s.result = None
    assert ins.sync() is True
    assert ins.typed == "abXY"


def test_sanitize_c1():
    from haas_onlink.live_insert import sanitize

    assert sanitize("a\x85b\x9fc") == "abc"
