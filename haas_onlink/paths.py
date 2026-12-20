"""Where files live.

- Development (run from the project with .venv): config.toml, data/ and logs/ in the project folder.
- Distributed app (HAAS_ONLINK_BUNDLED=1, set by the app's launcher): the app bundle is read-only,
  so settings and data go to ~/Library/Application Support/Haas-onLinK and logs to
  ~/Library/Logs/Haas-onLinK. Model and Haas code come from the bundle's Resources.
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUNDLED = os.environ.get("HAAS_ONLINK_BUNDLED") == "1"
RESOURCES = Path(os.environ.get("HAAS_ONLINK_RESOURCES", "") or PROJECT_ROOT)

if BUNDLED:
    USER_DIR = Path.home() / "Library" / "Application Support" / "Haas-onLinK"
    LOG_DIR = Path.home() / "Library" / "Logs" / "Haas-onLinK"
    BUNDLED_HAAS_ROOT = RESOURCES / "haas"
    BUNDLED_MODEL_DIR = RESOURCES / "haas" / "models" / "Haas-ja-v1.5-int8"
else:
    USER_DIR = PROJECT_ROOT
    LOG_DIR = PROJECT_ROOT / "logs"
    BUNDLED_HAAS_ROOT = BUNDLED_MODEL_DIR = None

CONFIG_PATH = USER_DIR / "config.toml"
DATA_DIR = USER_DIR / "data"
STARTER_CONFIG = RESOURCES / "config.starter.toml"


def ensure_user_config() -> bool:
    """Distributed app, first run: write the starter config.toml. True if it was created."""
    if not BUNDLED or CONFIG_PATH.exists():
        return False
    USER_DIR.mkdir(parents=True, exist_ok=True)
    text = STARTER_CONFIG.read_text(encoding="utf-8") if STARTER_CONFIG.is_file() else ""
    tmp = CONFIG_PATH.with_suffix(".toml.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)
    return True
