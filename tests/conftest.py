import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import shutil
import uuid

import pytest


@pytest.fixture
def tmp_path():
    """Project-local temp dir (the default system temp is not writable here)."""
    base = Path(__file__).resolve().parent.parent / ".pytest_cache" / "tmp"
    d = base / uuid.uuid4().hex
    d.mkdir(parents=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)
