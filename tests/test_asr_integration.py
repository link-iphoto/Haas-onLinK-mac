import wave
from pathlib import Path

import numpy as np
import pytest

from haas_onlink.asr import HaasStreamEngine
from haas_onlink.config import Config, expand

CFG = Config()
HAAS_ROOT = expand(CFG.haas_root)
MODEL_DIR = expand(CFG.model_dir)
AUDIO = Path.home() / "AI_Work" / "Haas-onLinK-mac" / "Haas-onLinK" / "bench" / "audio"
WAV = AUDIO / "short.wav"
VOCAB_WAV = AUDIO / "vocab.wav"

pytestmark = pytest.mark.skipif(
    not (MODEL_DIR.is_dir() and (HAAS_ROOT / "Haas-ASR").is_dir()),
    reason="model dir missing",
)


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == 16000 and w.getsampwidth() == 2
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768


@pytest.fixture(scope="module")
def engine():
    eng = HaasStreamEngine(str(HAAS_ROOT), str(MODEL_DIR), "intended", threads=CFG.threads)
    eng.load()
    eng.warmup()
    return eng


@pytest.mark.skipif(not WAV.is_file(), reason="short.wav missing")
def test_stream_short_wav_contains_kaigi(engine):
    audio = read_wav(WAV)
    s = engine.new_session()
    for i in range(0, len(audio), 1600):
        s.push(audio[i : i + 1600])
        s.process()
    assert "会議" in s.flush()


@pytest.mark.skipif(not VOCAB_WAV.is_file(), reason="vocab.wav missing")
def test_custom_vocabulary_boosts_terms():
    audio = read_wav(VOCAB_WAV)
    eng = HaasStreamEngine(str(HAAS_ROOT), str(MODEL_DIR), "intended", ["IME=アイエムイー", "Haas-onLinK=ハースオンリンク"])
    eng.load()
    s = eng.new_session()
    s.push(audio)
    assert "IME" in s.flush()


def test_invalid_vocabulary_does_not_break_load():
    eng = HaasStreamEngine(str(HAAS_ROOT), str(MODEL_DIR), "intended", ["=だめ"])
    eng.load()
    assert eng._vocab is None


def test_tilde_paths_are_expanded():
    eng = HaasStreamEngine("~/x", "~/y")
    assert eng.haas_root == Path.home() / "x" and eng.model_dir == Path.home() / "y"
