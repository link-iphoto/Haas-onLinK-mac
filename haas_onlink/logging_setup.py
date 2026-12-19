"""File logging. Transcript text and key codes must never be logged unless config.log_text."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from .config import PROJECT_ROOT

LOG_DIR = PROJECT_ROOT / "logs"


def setup_logging(log_dir: Path | None = None, level: int = logging.INFO) -> logging.Logger:
    d = Path(log_dir) if log_dir else LOG_DIR
    d.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("haas_onlink")
    logger.setLevel(level)
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    handler = logging.handlers.RotatingFileHandler(
        d / "haas-onlink.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    return logger
