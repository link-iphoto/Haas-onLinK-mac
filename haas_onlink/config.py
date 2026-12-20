"""Configuration loaded from config.toml (defaults mirror config.example.toml)."""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

log = logging.getLogger("haas_onlink.config")

PROJECT_ROOT = Path(__file__).resolve().parent.parent

PANEL_POSITIONS = ("bottom-center", "bottom-left", "bottom-right", "top-center")
HOLD_KEYS = ("right_command", "right_option", "right_control")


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
    panel_position: str = "bottom-center"
    log_text: bool = False
    # Custom vocabulary entries: "表記=読み,読み" (Haas Vocabulary.parse format)
    vocabulary: list[str] = field(default_factory=list)
    vocab_alpha: float = 0.0  # boost strength; 0 = automatic
    correction_window_seconds: int = 30  # fix the previous result for this long (0 = off)
    correction_max_backspace: int = 40  # Backspace limit when applying a correction
    correction_log: bool = True  # record corrections to data/corrections.jsonl


def load_config(path: str | Path | None = None) -> Config:
    """Load config. Missing file -> defaults. Unknown/invalid keys are ignored with a warning."""
    cfg = Config()
    p = Path(path) if path else PROJECT_ROOT / "config.toml"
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
    cfg.vocab_alpha = min(10.0, max(0.0, cfg.vocab_alpha))
    cfg.correction_window_seconds = min(300, max(0, cfg.correction_window_seconds))
    cfg.correction_max_backspace = min(200, max(10, cfg.correction_max_backspace))
    return cfg


def expand(path: str) -> Path:
    """Config paths may start with ~ (home folder)."""
    return Path(path).expanduser()
