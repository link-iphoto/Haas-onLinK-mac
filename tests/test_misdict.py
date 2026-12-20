import json

import pytest

from haas_onlink.misdict import MisrecognitionStore, apply_dictionary

from tests.test_controller import Clock, stop_press, wait_for
from tests.test_correction_controller import CGuard, S, SEngine, make_ctl
from tests.test_controller import ptt_release, ptt_start


# ---- apply_dictionary ----
def test_apply_basic_and_count():
    assert apply_dictionary("タッチ悪いね、タッチ悪い", [("タッチ悪い", "たち悪い")]) == ("たち悪いね、たち悪い", 2)


def test_apply_no_entries_or_match():
    assert apply_dictionary("abc", []) == ("abc", 0)
    assert apply_dictionary("abc", [("x", "y")]) == ("abc", 0)
    assert apply_dictionary("", [("x", "y")]) == ("", 0)


def test_apply_longest_first_and_non_overlapping():
    assert apply_dictionary("abcd", [("ab", "X"), ("abc", "Y")]) == ("Yd", 1)
    # left to right, no overlap: "aa" in "aaa" matches once
    assert apply_dictionary("aaa", [("aa", "b")]) == ("ba", 1)
    # replacements are not re-scanned
    assert apply_dictionary("ab", [("a", "b"), ("b", "c")]) == ("bc", 2)


def test_hold_partial():
    e = [("タッチ悪い", "たち悪い")]
    assert apply_dictionary("タッチ", e, hold_partial=True) == ("", 0)
    assert apply_dictionary("今日はタッチ悪", e, hold_partial=True) == ("今日は", 0)
    assert apply_dictionary("タッチ悪い", e, hold_partial=True) == ("たち悪い", 1)
    assert apply_dictionary("タッチ悪いよ", e, hold_partial=True) == ("たち悪いよ", 1)
    assert apply_dictionary("タッチ", e) == ("タッチ", 0)  # flush/final: nothing held
    # a complete short match that is also a prefix of a longer wrong is held
    assert apply_dictionary("ab", [("ab", "X"), ("abcd", "Y")], hold_partial=True) == ("", 0)


def test_unsorted_input_still_correct():
    assert apply_dictionary("abcd", [("ab", "X"), ("abcd", "Y")]) == ("Y", 1)


def test_snapshot_sorted_longest_first(tmp_path):
    s = MisrecognitionStore(tmp_path / "m.json")
    s.add("ab", "1")
    s.add("abcd", "2")
    s.add("abc", "3")
    assert [w for w, _ in s.snapshot()] == ["abcd", "abc", "ab"]


# ---- store ----
def test_store_add_overwrite_remove_persist(tmp_path):
    p = tmp_path / "d" / "m.json"
    s = MisrecognitionStore(p)
    assert s.snapshot() == ()
    s.add("タッチ悪い", "たち悪い")
    s.add("タッチ悪い", "質が悪い")
    s.add("a", "b")
    assert s.entries() == [("タッチ悪い", "質が悪い"), ("a", "b")]
    assert isinstance(s.snapshot(), tuple)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["entries"][0]["wrong"] == "タッチ悪い" and data["entries"][0]["added"]
    assert MisrecognitionStore(p).entries() == s.entries()
    s.remove("a")
    assert MisrecognitionStore(p).entries() == [("タッチ悪い", "質が悪い")]
    assert not list(p.parent.glob("*.tmp"))


def test_store_validation(tmp_path):
    s = MisrecognitionStore(tmp_path / "m.json")
    for w, r in [("", "x"), ("x", ""), ("  ", "x"), ("x", "x"), ("あ" * 31, "x")]:
        with pytest.raises(ValueError) as e:
            s.add(w, r)
        assert str(e.value)
    s.add("あ" * 30, "x")
    assert len(s.entries()) == 1


def test_store_corrupt_file_empty_and_backed_up(tmp_path):
    p = tmp_path / "m.json"
    p.write_text("{not json", encoding="utf-8")
    s = MisrecognitionStore(p)
    assert s.entries() == [] and s.load_error
    assert p.exists()
    s.add("a", "b")
    baks = list(tmp_path.glob("m.json.bak-*"))
    assert len(baks) == 1 and baks[0].read_text(encoding="utf-8") == "{not json"
    assert MisrecognitionStore(p).entries() == [("a", "b")]


def test_store_unwritable_path_raises_valueerror_not_crash(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    s = MisrecognitionStore(blocker / "sub" / "m.json")  # parent is a file
    with pytest.raises(ValueError):
        s.add("a", "b")
    assert s.entries() == []


# ---- controller ----
def test_ptt_final_applies_dictionary(tmp_path):
    store = MisrecognitionStore(tmp_path / "m.json")
    store.add("タッチ悪い", "たち悪い")
    eng = SEngine(S("それはタッチ悪い"))
    ctl, rec, typed = make_ctl(eng, misdict=store)
    ptt_start(ctl, rec, n=0)
    ptt_release(ctl)
    assert ctl.wait_idle()
    assert typed.text == "それはたち悪い"
    assert ctl.last_result == "それはたち悪い"


def test_handsfree_live_insert_applies_and_snapshot_at_start(tmp_path):
    store = MisrecognitionStore(tmp_path / "m.json")
    store.add("表情", "表示")
    eng = SEngine(S("表情と画面"))
    ctl, rec, typed = make_ctl(eng, misdict=store)
    assert ctl.start_recording()
    assert wait_for(lambda: typed.text == "表示と画面")
    store.add("画面", "ガメン")  # mid-recording: not applied now
    import time
    time.sleep(0.15)
    stop_press(ctl)
    assert ctl.wait_idle()
    assert typed.text == "表示と画面"
    # next recording picks it up
    eng2 = SEngine(S("表情と画面"))
    ctl._engine = eng2
    assert ctl.start_recording()
    assert wait_for(lambda: typed.text.endswith("表示とガメン"))
    stop_press(ctl)
    assert ctl.wait_idle()


def test_not_applied_to_carry_prefix(tmp_path):
    store = MisrecognitionStore(tmp_path / "m.json")
    store.add("表情", "表示")
    clock, guard = Clock(), CGuard()
    eng = SEngine(S("今日は"), S("表情"))
    ctl, rec, typed = make_ctl(eng, guard=guard, tmp_path=tmp_path, clock=clock)
    # first recording without dictionary
    ctl.start_recording()
    assert wait_for(lambda: typed.text == "今日は")
    stop_press(ctl)
    assert ctl.wait_idle()
    assert ctl._carry is not None
    # carried text contains a dictionary key; it must stay untouched
    ctl._carry.tail = "表情は"
    ctl._misdict = store
    clock.t = 10.0
    assert ctl.start_recording()
    assert ctl._prefix == "表情は"
    assert wait_for(lambda: ctl._edit is not None and ctl._inserter.typed == "表情は")
    assert wait_for(lambda: ctl._inserter.typed == "表情は表示")
    stop_press(ctl)
    assert ctl.wait_idle()


def test_recent_results_order_and_max(tmp_path):
    eng = SEngine(*[S(f"結果{i}") for i in range(12)])
    ctl, rec, typed = make_ctl(eng)
    assert ctl.recent_results == []
    for i in range(12):
        assert ctl.start_recording()
        assert wait_for(lambda i=i: typed.text.endswith(f"結果{i}"))
        stop_press(ctl)
        assert ctl.wait_idle()
        ctl._carry = None
    r = ctl.recent_results
    assert len(r) == 10 and r[0] == "結果11" and r[-1] == "結果2"


# ---- icon ----
