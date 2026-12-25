"""Configuration loaded from config.toml (defaults mirror config.example.toml)."""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

log = logging.getLogger("haas_onlink.config")

from .paths import BUNDLED, BUNDLED_HAAS_ROOT, BUNDLED_MODEL_DIR, CONFIG_PATH, PROJECT_ROOT  # noqa: F401

PANEL_POSITIONS = ("caret", "bottom-center", "bottom-left", "bottom-right", "top-center")
HOLD_KEYS = ("right_command", "right_option", "right_control")
HOLD_KEY_LABELS = {"right_command": "右Command", "right_option": "右Option", "right_control": "右Control"}
PANEL_POSITION_LABELS = [
    ("caret", "入力位置の近く"),
    ("bottom-center", "画面の下中央"),
    ("bottom-left", "画面の左下"),
    ("bottom-right", "画面の右下"),
    ("top-center", "画面の上中央"),
]

# Remote-desktop clients (app name or bundle ID, exact match, case ignored). Names and IDs are the
# publicly known ones; none of these apps was installed on the development Mac to check against.
DEFAULT_PASSTHROUGH_APPS = [
    "Windows App", "Microsoft Remote Desktop", "com.microsoft.rdc.macos",
    "Jump Desktop", "com.p5sys.jump.mac.viewer",
    "Screens 5", "com.edovia.screens5.mac",
    "RustDesk", "com.carriez.rustdesk",
    "AnyDesk", "com.philandro.anydesk",
    "TeamViewer", "com.teamviewer.TeamViewer",
    "Parsec", "tv.parsec.www",
    "Splashtop Business", "Splashtop Personal",
    "Moonlight", "com.moonlight-stream.Moonlight",
    "VNC Viewer", "com.realvnc.vncviewer",
]
DEFAULT_PASSTHROUGH_TITLES = ["Chrome リモート デスクトップ", "Chrome Remote Desktop"]


@dataclass
class Config:
    haas_root: str = "~/AI_Work/Haas-onLinK-mac/Haas-ja-v1.5-ONNX-test"
    model_dir: str = "~/AI_Work/Haas-onLinK-mac/Haas-ja-v1.5-ONNX-test/models/Haas-ja-v1.5-int8"
    mode: str = "intended"
    threads: int = 6  # ONNX Runtime threads (6 was fastest on Apple M6; 0 = Haas default)
    input_device: str = ""  # microphone name (substring); "" = system default input
    hold_key: str = "right_command"  # "right_command" / "right_option" / "right_control"
    tap_ms: int = 250
    double_tap_ms: int = 350
    max_record_seconds: int = 300
    max_backspace: int = 10
    panel_position: str = "caret"  # near the text cursor; or a fixed place on the screen
    log_text: bool = False
    # False: push-to-talk only records while held and recognizes once on release (one-shot)
    live_preview: bool = True
    # Custom vocabulary entries: "表記=読み,読み" (Haas Vocabulary.parse format)
    vocabulary: list[str] = field(default_factory=list)
    vocab_alpha: float = 0.0  # boost strength; 0 = automatic
    correction_window_seconds: int = 30  # fix the previous result for this long (0 = off)
    correction_max_backspace: int = 40  # Backspace limit when applying a correction
    correction_log: bool = True  # record corrections to data/corrections.jsonl
    # Remote-desktop clients in the foreground: hotkeys pass through untouched
    passthrough_apps: list[str] = field(default_factory=lambda: list(DEFAULT_PASSTHROUGH_APPS))
    passthrough_titles: list[str] = field(default_factory=lambda: list(DEFAULT_PASSTHROUGH_TITLES))


def toml_literal(value: float | int | str | bool, as_int: bool = False) -> str:
    """TOML literal for a top-level setting. bool before number (bool is an int subclass).
    Numbers are written as floats unless as_int (the setting is an integer in Config)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        if any(c in value for c in '"\\') or any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
            raise ValueError("引用符・バックスラッシュ・制御文字を含む文字列は書き込めません")
        return f'"{value}"'
    if as_int:
        return str(int(value))
    return repr(float(value))


def save_config_value(key: str, value: float | int | str | bool, path: str | Path | None = None) -> None:
    """Write `key = value` (top-level) into config.toml, preserving everything else.

    Only the first line starting with `key =` changes; it is appended when missing, and the file is
    created when absent. The result must parse as TOML, else nothing is written (ValueError).
    Written to a temporary file first, then moved into place.
    """
    import os
    import re
    import tempfile

    p = Path(path) if path else CONFIG_PATH
    default = getattr(Config(), key, None)
    as_int = isinstance(default, int) and not isinstance(default, bool)
    new_line = f"{key} = {toml_literal(value, as_int)}"
    if p.is_file():
        raw = p.read_bytes().decode("utf-8")
        nl = "\r\n" if "\r\n" in raw else "\n"
        pat = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=[^\r\n]*(?=\r?$)", re.MULTILINE)
        if pat.search(raw):
            text = pat.sub(lambda m: new_line, raw, count=1)
        else:
            sep = "" if raw.endswith("\n") or not raw else nl
            text = raw + sep + nl + "# 設定ウインドウから変更した設定" + nl + new_line + nl
    else:
        nl = "\n"
        text = "# Haas-onLinK 設定(config.example.toml を参照)" + nl + new_line + nl
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"config.toml が TOML として読めないため書き込みませんでした: {e}") from e
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_config(path: str | Path | None = None) -> Config:
    """Load config. Missing file -> defaults. Unknown/invalid keys are ignored with a warning."""
    cfg = Config()
    if BUNDLED:  # the distributed app carries its own model and Haas code
        cfg.haas_root, cfg.model_dir = str(BUNDLED_HAAS_ROOT), str(BUNDLED_MODEL_DIR)
        cfg.hold_key = "right_command"
    p = Path(path) if path else CONFIG_PATH
    if not p.is_file():
        return cfg
    with open(p, "rb") as f:
        data = tomllib.load(f)
    known = {f.name: f for f in fields(Config)}
    for key, value in data.items():
        if key == "long_press_ms":  # retired setting: accepted and ignored
            continue
        if key not in known:
            log.warning("unknown config key ignored: %s", key)
            continue
        default = getattr(cfg, key)
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, list):
            ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
        elif isinstance(default, float):
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            value = float(value) if ok else value
        elif isinstance(default, int):
            ok = isinstance(value, int) and not isinstance(value, bool)
        else:
            ok = isinstance(value, str)
        if not ok:
            log.warning("config key %s has wrong type; using default", key)
            continue
        setattr(cfg, key, value)
    if cfg.panel_position not in PANEL_POSITIONS:
        log.warning("invalid panel_position; using default")
        cfg.panel_position = Config.panel_position
    if cfg.hold_key not in HOLD_KEYS:
        log.warning("invalid hold_key; using default")
        cfg.hold_key = Config.hold_key
    cfg.threads = min(16, max(0, cfg.threads))
    cfg.tap_ms = min(500, max(100, cfg.tap_ms))
    cfg.double_tap_ms = min(800, max(150, cfg.double_tap_ms))
    cfg.max_backspace = max(0, cfg.max_backspace)
    cfg.max_record_seconds = max(5, cfg.max_record_seconds)
    cfg.vocabulary = [v.strip() for v in cfg.vocabulary if v.strip()]
    cfg.passthrough_apps = [v.strip() for v in cfg.passthrough_apps if v.strip()]
    cfg.passthrough_titles = [v.strip() for v in cfg.passthrough_titles if v.strip()]
    cfg.vocab_alpha = min(10.0, max(0.0, cfg.vocab_alpha))
    cfg.correction_window_seconds = min(300, max(0, cfg.correction_window_seconds))
    cfg.correction_max_backspace = min(200, max(10, cfg.correction_max_backspace))
    return cfg


def expand(path: str) -> Path:
    """Config paths may start with ~ (home folder)."""
    return Path(path).expanduser()
