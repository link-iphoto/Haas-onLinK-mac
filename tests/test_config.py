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


def test_bundled_mode_paths_and_defaults(tmp_path):
    """The distributed app keeps settings in Application Support and uses the bundled model."""
    import os
    import subprocess
    import sys

    res = tmp_path / "Resources"
    res.mkdir()
    (res / "config.starter.toml").write_text('hold_key = "right_command"\nvocabulary = []\n', encoding="utf-8")
    env = dict(os.environ, HOME=str(tmp_path), HAAS_ONLINK_BUNDLED="1", HAAS_ONLINK_RESOURCES=str(res))
    code = (
        "from haas_onlink import paths; from haas_onlink.config import load_config;"
        "print(paths.ensure_user_config()); c = load_config();"
        "print(paths.CONFIG_PATH); print(paths.LOG_DIR); print(c.model_dir); print(c.hold_key)"
    )
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True,
                         cwd=Path(__file__).resolve().parent.parent).stdout.splitlines()
    assert out[0] == "True"
    assert out[1] == str(tmp_path / "Library" / "Application Support" / "Haas-onLinK" / "config.toml")
    assert out[2] == str(tmp_path / "Library" / "Logs" / "Haas-onLinK")
    assert out[3] == str(res / "haas" / "models" / "Haas-ja-v1.5-int8")
    assert out[4] == "right_command"


def test_starter_config_parses():
    data = tomllib.loads((Path(__file__).resolve().parent.parent / "packaging" / "config.starter.toml").read_text("utf-8"))
    assert data["hold_key"] == "right_command" and data["vocabulary"] == []
