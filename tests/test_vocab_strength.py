"""Vocab strength: saving vocab_alpha to config.toml, engine swap without reload, menu rows."""

import pytest

from haas_onlink.asr import HaasStreamEngine
from haas_onlink.config import load_config, save_config_value
from haas_onlink.ui import VOCAB_STRENGTH_LEVELS, is_custom_alpha, strength_menu_state


def test_replace_existing_line_keeps_rest(tmp_path):
    p = tmp_path / "config.toml"
    src = '# vocab_alpha = 9.0 in comment\nvocabulary = [\n  "vocab_alpha = 1",\n]\nvocab_alpha = 0.0 # x\ntap_ms = 200\n'
    p.write_text(src, encoding="utf-8")
    save_config_value("vocab_alpha", 3, p)
    out = p.read_text(encoding="utf-8")
    assert "vocab_alpha = 3.0\n" in out
    assert "# vocab_alpha = 9.0 in comment" in out
    assert '  "vocab_alpha = 1",' in out
    assert "tap_ms = 200" in out
    assert out.replace("vocab_alpha = 3.0\n", "vocab_alpha = 0.0 # x\n") == src  # nothing else changed
    cfg = load_config(p)
    assert cfg.vocab_alpha == 3.0 and cfg.vocabulary == ["vocab_alpha = 1"]


def test_append_when_missing(tmp_path):
    p = tmp_path / "config.toml"
    p.write_bytes('tap_ms = 200\r\nvocabulary = ["あ"]'.encode("utf-8"))
    save_config_value("vocab_alpha", 5.0, p)
    raw = p.read_bytes().decode("utf-8")
    assert "\r\nvocab_alpha = 5.0\r\n" in raw
    assert "\n" not in raw.replace("\r\n", "")
    cfg = load_config(p)
    assert cfg.vocab_alpha == 5.0 and cfg.vocabulary == ["あ"] and cfg.tap_ms == 200


def test_append_keeps_multiline_vocabulary(tmp_path):
    p = tmp_path / "config.toml"
    src = 'vocabulary = [\n    "IME=アイエムイー",\n    "ゴウ=ごう,号",\n]\nhold_key = "right_control"\n'
    p.write_text(src, encoding="utf-8")
    save_config_value("vocab_alpha", 1.0, p)
    out = p.read_text(encoding="utf-8")
    assert out.startswith(src)
    cfg = load_config(p)
    assert cfg.vocabulary == ["IME=アイエムイー", "ゴウ=ごう,号"] and cfg.vocab_alpha == 1.0


def test_create_when_file_missing(tmp_path):
    p = tmp_path / "config.toml"
    save_config_value("vocab_alpha", 1.0, p)
    assert load_config(p).vocab_alpha == 1.0
    assert list(tmp_path.iterdir()) == [p]


def test_invalid_result_not_written(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("a = [\n", encoding="utf-8")  # already broken
    with pytest.raises(ValueError):
        save_config_value("vocab_alpha", 1.0, p)
    assert p.read_text(encoding="utf-8") == "a = [\n"
    assert list(tmp_path.iterdir()) == [p]  # no temp file left


def test_engine_set_alpha_before_load():
    e = HaasStreamEngine("x", "y", "intended", ["foo"], 0.0)
    e.set_vocab_alpha(3.0)
    assert e.vocab_alpha == 3.0 and e._vocab is None


def test_engine_set_alpha_after_load_swaps_vocab_only():
    e = HaasStreamEngine("x", "y", "intended", ["foo"], 0.0)
    e._tr = object()  # pretend loaded
    built = []
    e._build_vocabulary = lambda: built.append(e.vocab_alpha) or ("vocab", e.vocab_alpha)
    old = e._vocab
    e.set_vocab_alpha(5.0)
    assert built == [5.0] and e._vocab == ("vocab", 5.0) and e._vocab is not old


def test_levels_within_clamp():
    assert [v for _, v in VOCAB_STRENGTH_LEVELS] == [0.0, 1.0, 3.0, 5.0]
    assert all(0.0 <= v <= 10.0 for _, v in VOCAB_STRENGTH_LEVELS)


def test_menu_rows():
    rows = strength_menu_state(3.0)
    assert rows == [("自動(標準)", False, True), ("弱め", False, True), ("強め", True, True),
                    ("かなり強め", False, True)]
    rows = strength_menu_state(2.5)
    assert rows[0] == ("カスタム (2.5)", True, False) and not any(c for _, c, _ in rows[1:])
    assert is_custom_alpha(2.5) and not is_custom_alpha(0.0)
