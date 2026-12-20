import json

import pytest

from haas_onlink.config import load_config
from haas_onlink.correction import CorrectionLog, EditBuffer, find_target, normalize, parse_correction
from haas_onlink.live_insert import LiveInserter
from haas_onlink.longpress import (
    CANCEL, OTHER_DOWN, RCTRL_DOWN, RCTRL_UP, RSHIFT_DOWN, RSHIFT_UP, START_PTT, STOP,
    GestureDetector, KeyEvent,
)


# ---- parse_correction -------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("表情じゃなくて表示", ("表情", "表示")),
        ("表情じゃなく表示", ("表情", "表示")),
        ("表情ではなくて表示", ("表情", "表示")),
        ("表情ではなく表示", ("表情", "表示")),
        ("表情やなくて表示", ("表情", "表示")),
        ("表情やなくて 表示", ("表情", "表示")),
        ("表情やなく表示", ("表情", "表示")),
        ("表情やのうて表示", ("表情", "表示")),
        ("「表情」じゃなくて、表示。", ("表情", "表示")),
        ("  表情 じゃなくて 表示!? ", ("表情", "表示")),
        ("\u3000表情\u3000じゃなくて\u3000表示\u3000", ("表情", "表示")),
    ],
)
def test_parse_ok(text, expected):
    assert parse_correction(text) == expected


@pytest.mark.parametrize("text", ["", "表情を表示", "じゃなくて表示", "表情じゃなくて", "、じゃなくて。", "表情じゃなくて、。"])
def test_parse_fail(text):
    assert parse_correction(text) is None


def test_parse_prefers_longer_separator():
    assert parse_correction("AじゃなくてB") == ("A", "B")


# ---- find_target ------------------------------------------------------
def test_find_exact_last_occurrence():
    t = "表情と表情です"
    m = find_target(t, "表情", 0)
    assert (m.start, m.end, m.kind, m.score) == (3, 5, "exact", 1.0)


def test_find_katakana_hiragana_and_width():
    m = find_target("これはテストです", "てすと")
    assert m.kind == "exact" and (m.start, m.end) == (3, 6)
    m = find_target("これはＩＭＥです", "ime".upper())  # full-width vs half-width, NFKC
    assert m is not None and (m.start, m.end) == (3, 6)


def test_normalize_keeps_length():
    s = "ｱﾞ㌫テスト㍿"
    assert len(normalize(s)) == len(s)


def test_find_fuzzy():
    m = find_target("今日は表情です", "表場")
    assert m is not None and m.kind == "fuzzy" and m.score >= 0.6
    assert m.start <= 3 < m.end or m.start <= 4 < m.end


def test_find_not_found():
    assert find_target("今日は晴れです", "ほげほげ") is None


def test_find_search_from_limit():
    t = "ぴよぴよはここ" + "あ" * 10
    assert find_target(t, "ぴよぴよ", 0) is not None
    assert find_target(t, "ぴよぴよ", 4) is None


# ---- EditBuffer -------------------------------------------------------
def test_editbuffer_multiple_and_append():
    e = EditBuffer()
    raw = "今日は表情と表現です"
    assert e.display(raw) == raw
    e.apply(raw, 3, 5, "表示")
    assert e.display(raw) == "今日は表示と表現です"
    raw2 = raw + "ね"
    assert e.display(raw2) == "今日は表示と表現ですね"  # text after the mark is appended
    e.apply(raw2, 6, 8, "表記")
    assert e.display(raw2) == "今日は表示と表記ですね"
    assert e.display(raw2 + "!") == "今日は表示と表記ですね!"


def test_editbuffer_prefix():
    e = EditBuffer("前の表情")
    assert e.display("") == "前の表情" and e.prefix_len == 4
    assert e.display("次") == "前の表情次"
    e.apply("次", 2, 4, "表示")
    assert e.display("次") == "前の表示次"
    assert e.display("次です") == "前の表示次です"[:5] + "です"


# ---- LiveInserter -----------------------------------------------------
class Sent:
    def __init__(self):
        self.calls = []

    def __call__(self, bs, t):
        self.calls.append((bs, t))


def test_inserter_seed_sends_nothing_and_diffs_against_seed():
    s = Sent()
    ins = LiveInserter(s, lambda: [], 10, typed="今日は表情")
    assert ins.typed == "今日は表情" and s.calls == []
    assert ins.update("今日は表情です") and s.calls == [(0, "です")]


def test_inserter_extended_allowance_is_one_shot():
    s = Sent()
    ins = LiveInserter(s, lambda: [], 3, typed="あ" * 12)
    ins.update("あ" * 6 + "い")  # needs 6 backspaces, limit 3 -> append only
    assert s.calls == [(0, "")] or s.calls == []  # nothing to append
    assert ins.typed == "あ" * 12
    assert ins.update("あ" * 6 + "い", max_backspace=20)
    assert s.calls[-1] == (6, "い") and ins.typed == "あ" * 6 + "い"
    # allowance is gone again
    ins.update("あ" * 6 + "い" + "うえおかき")
    ins.update("あ" * 6 + "いXXXXXXX")
    assert s.calls[-1] == (0, "XX")  # 5 backspaces > 3: not rewritten, append only


# ---- CorrectionLog ----------------------------------------------------
def lines(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


def rec(clog, right="表示", wrong="表情", applied=True, **kw):
    clog.record(mode="ptt", utterance=f"{wrong}じゃなくて{right}", wrong=wrong, right=right,
                matched=wrong, match="exact", score=1.0, applied=applied, **kw)


def test_log_writes_jsonl_and_candidates(tmp_path):
    clog = CorrectionLog(tmp_path / "data", True, [])
    rec(clog, before="今日は", after="です")
    rec(clog, wrong="表場")
    rows = lines(tmp_path / "data" / "corrections.jsonl")
    assert len(rows) == 2
    r = rows[0]
    assert r["mode"] == "ptt" and r["right"] == "表示" and r["applied"] is True
    assert r["before"] == "今日は" and r["after"] == "です" and "error" not in r and "ts" in r
    cand = json.loads((tmp_path / "data" / "vocabulary_candidates.json").read_text(encoding="utf-8"))
    assert cand["表示"]["count"] == 2 and cand["表示"]["wrong"] == ["表情", "表場"]


def test_log_failure_has_error_and_no_candidate(tmp_path):
    clog = CorrectionLog(tmp_path, True, [])
    clog.record(mode="handsfree", utterance="ほげ", applied=False, error="parse")
    assert lines(tmp_path / "corrections.jsonl")[0]["error"] == "parse"
    assert not (tmp_path / "vocabulary_candidates.json").exists()


def test_log_skips_vocabulary_words_and_empty_utterance(tmp_path):
    clog = CorrectionLog(tmp_path, True, ["表示=ひょうじ", "IME＝あいえむいー"])
    rec(clog)
    rec(clog, right="IME")
    clog.record(mode="ptt", utterance="  ")
    assert len(lines(tmp_path / "corrections.jsonl")) == 2
    assert not (tmp_path / "vocabulary_candidates.json").exists()


def test_log_disabled_and_unwritable_dir(tmp_path):
    CorrectionLog(tmp_path / "d", False, []).record(mode="ptt", utterance="a")
    assert not (tmp_path / "d").exists()
    blocker = tmp_path / "file"
    blocker.write_text("x")
    rec(CorrectionLog(blocker / "sub", True, []))  # must not raise


# ---- config -----------------------------------------------------------
def test_config_correction_ranges(tmp_path):
    p = tmp_path / "c.toml"
    c = load_config(tmp_path / "none.toml")
    assert (c.correction_window_seconds, c.correction_max_backspace, c.correction_log) == (30, 40, True)
    p.write_text("correction_window_seconds = 9999\ncorrection_max_backspace = 1\ncorrection_log = false\n")
    c = load_config(p)
    assert (c.correction_window_seconds, c.correction_max_backspace, c.correction_log) == (300, 10, False)
    p.write_text("correction_window_seconds = -5\ncorrection_max_backspace = 999\n")
    c = load_config(p)
    assert (c.correction_window_seconds, c.correction_max_backspace) == (0, 200)


# ---- gesture ----------------------------------------------------------
def test_rshift_does_not_cancel_ptt():
    d = GestureDetector()
    assert d.feed(KeyEvent(RCTRL_DOWN, False, 0.0)) == [START_PTT]
    d.set_recording("ptt")
    assert d.feed(KeyEvent(RSHIFT_DOWN, False, 0.5)) == []
    assert d.feed(KeyEvent(RSHIFT_UP, False, 0.9)) == []
    assert d.feed(KeyEvent(RCTRL_UP, False, 1.0)) == [STOP]


def test_rshift_when_idle_is_ignored_but_other_key_still_cancels():
    d = GestureDetector()
    assert d.feed(KeyEvent(RSHIFT_DOWN, False, 0.0)) == []
    d.feed(KeyEvent(RCTRL_DOWN, False, 1.0))
    d.set_recording("ptt")
    assert d.feed(KeyEvent(OTHER_DOWN, False, 1.1, False)) == [CANCEL]


# ---- EditBuffer: raw changes before the mark, body --------------------------
def test_editbuffer_raw_revised_before_mark_uses_common_prefix():
    e = EditBuffer()
    e.apply("今日は表情", 3, 5, "表示")
    assert e.display("今日は、表示です") == "今日は表示、表示です"
    assert e.display("今日は表情です") == "今日は表示です"  # unchanged head: normal


def test_editbuffer_raw_shorter_than_mark():
    e = EditBuffer()
    e.apply("今日は表情です", 3, 5, "表示")
    assert e.display("今日") == "今日は表示です"  # nothing duplicated


def test_editbuffer_body_tracks_prefix_corrections():
    e = EditBuffer("前の表情")
    assert e.body("次") == "次"
    e.apply("次", 2, 4, "表示です")  # inside the carried part, changes its length
    assert e.prefix_len == 6 and e.body("次") == "次" and e.display("次") == "前の表示です次"
    e.apply("次", 6, 7, "続")  # inside the new text
    assert e.body("次") == "続"
    snap = e.snapshot()
    e.apply("次", 0, 1, "後")
    e.restore(snap)
    assert e.display("次") == "前の表示です続"


def test_editbuffer_suffix_realignment_after_flush_revision():
    e = EditBuffer()
    e.apply("今日は表情", 3, 5, "表示")
    # flush revised the text but it still contains the misrecognition
    assert e.display("今日は、表情です") == "今日は表示です"
    assert e.display("今日は、表情です、また") == "今日は表示です、また"


def test_editbuffer_realign_falls_back_to_common_prefix():
    e = EditBuffer()
    e.apply("今日は表情", 3, 5, "表示")
    assert e.display("今日は全く別") == "今日は表示全く別"
