from dataclasses import asdict
from pathlib import Path
import tomllib

from haas_onlink.config import Config, load_config


def test_defaults_match_example():
    example = Path(__file__).resolve().parent.parent / "config.example.toml"
    with open(example, "rb") as f:
        data = tomllib.load(f)
    assert data == asdict(Config())


def test_missing_file_gives_defaults(tmp_path):
    assert load_config(tmp_path / "nope.toml") == Config()


def test_override(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('tap_ms = 400\nlog_text = true\npanel_position = "top-center"\nfoo = 1\n', encoding="utf-8")
    c = load_config(p)
    assert c.tap_ms == 400 and c.log_text is True and c.panel_position == "top-center"
    assert c.max_backspace == 10


def test_bad_values_fall_back(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('tap_ms = "x"\npanel_position = "middle"\n', encoding="utf-8")
    c = load_config(p)
    assert c.tap_ms == 250 and c.panel_position == "bottom-center"


def test_double_tap_clamped(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("double_tap_ms = 5000\n", encoding="utf-8")
    assert load_config(p).double_tap_ms == 800
    p.write_text("double_tap_ms = 10\n", encoding="utf-8")
    assert load_config(p).double_tap_ms == 150


def test_long_press_ms_silently_ignored_and_tap_clamped(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("long_press_ms = 300\ntap_ms = 9999\n", encoding="utf-8")
    c = load_config(p)
    assert c.tap_ms == 500 and not hasattr(c, "long_press_ms")


def test_vocabulary_list_and_alpha(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('vocabulary = ["IME=アイエムイー", "  ", "ゴウ=ごう,号"]\nvocab_alpha = 4\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.vocabulary == ["IME=アイエムイー", "ゴウ=ごう,号"]
    assert cfg.vocab_alpha == 4.0


def test_vocabulary_wrong_type_falls_back(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('vocabulary = "IME"\nvocab_alpha = 99\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.vocabulary == []
    assert cfg.vocab_alpha == 10.0


def test_hold_key_and_threads(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('hold_key = "right_option"\nthreads = 4\ninput_device = "MacBook"\n', encoding="utf-8")
    c = load_config(p)
    assert c.hold_key == "right_option" and c.threads == 4 and c.input_device == "MacBook"
    p.write_text('hold_key = "fn"\nthreads = 99\n', encoding="utf-8")
    c = load_config(p)
    assert c.hold_key == "right_command" and c.threads == 16


def test_passthrough_defaults():
    cfg = Config()
    assert "Jump Desktop" in cfg.passthrough_apps and "Windows App" in cfg.passthrough_apps
    assert "Jump Desktop Connect" not in cfg.passthrough_apps  # the host side must keep working
    assert "Chrome Remote Desktop" in cfg.passthrough_titles


def test_passthrough_override_and_empty(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('passthrough_apps = ["A", "  ", " B "]\npassthrough_titles = []\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.passthrough_apps == ["A", "B"]
    assert cfg.passthrough_titles == []


def test_passthrough_wrong_type_falls_back(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('passthrough_apps = "Jump Desktop"\n', encoding="utf-8")
    assert load_config(p).passthrough_apps == Config().passthrough_apps
