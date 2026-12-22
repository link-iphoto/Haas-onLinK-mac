"""ASR engine wrapper around the official Haas ONNX code (streaming sessions and one-shot)."""

from __future__ import annotations

import logging
import sys
import threading
import time
from pathlib import Path
from typing import Protocol

import numpy as np

log = logging.getLogger("haas_onlink.asr")


class AsrSession(Protocol):
    def push(self, audio: np.ndarray) -> None: ...
    def process(self) -> None: ...
    @property
    def text(self) -> str: ...
    def flush(self) -> str: ...


class AsrEngine(Protocol):
    def load(self) -> None: ...
    def transcribe(self, audio: np.ndarray) -> str:
        """One-shot (offline) recognition. Serialized: the recording thread and the speed check
        may call it at the same time."""
        if self._tr is None:
            raise RuntimeError("engine not loaded")
        x = np.asarray(audio, dtype=np.float32)
        if x.size < self.MIN_OFFLINE_SAMPLES:
            return ""
        with self._offline_lock:
            text = self._tr.transcribe(x, mode=self.mode, vocabulary=self._vocab)
            self._offline_ready = True
        return text

    @property
    def offline_ready(self) -> bool:
        return self._offline_ready

    def prepare_offline(self) -> None:
        """Load the offline encoder ahead of time. Idempotent; never raises."""
        if self._offline_ready or self._tr is None:
            return
        try:
            t0 = time.perf_counter()
            self.transcribe(np.zeros(8000, dtype=np.float32))
            log.info("offline recognizer ready in %.2fs", time.perf_counter() - t0)
        except Exception:
            log.exception("could not prepare the offline recognizer")

    def warmup(self) -> None: ...
    def new_session(self) -> AsrSession: ...
    def transcribe(self, audio: np.ndarray) -> str: ...
    def prepare_offline(self) -> None: ...


class _StreamSession:
    def __init__(self, session):
        self._s = session

    def push(self, audio: np.ndarray) -> None:
        self._s.push(np.asarray(audio, dtype=np.float32))

    def process(self) -> None:
        while self._s.ready():
            self._s.step()

    @property
    def text(self) -> str:
        return self._s.text

    def flush(self) -> str:
        return self._s.flush()


class HaasStreamEngine:
    """Streaming sessions, plus one-shot transcribe() (speed check, live preview off).

    The offline encoder (encoder.onnx) is loaded only on the first transcribe() call (about 1 s and
    0.6 GB more memory), so it costs nothing while only streaming is used. Once loaded it stays
    until the app quits.
    """

    MIN_OFFLINE_SAMPLES = 1600  # 0.1 s at 16 kHz

    def __init__(
        self,
        haas_root: str,
        model_dir: str,
        mode: str = "intended",
        vocabulary: list[str] | None = None,
        vocab_alpha: float = 0.0,
        threads: int = 0,
    ):
        self.haas_root = Path(haas_root).expanduser()
        self.model_dir = Path(model_dir).expanduser()
        self.threads = threads
        self.mode = mode
        self.vocab_entries = list(vocabulary or [])
        self.vocab_alpha = vocab_alpha
        self._vocab = None
        self._tr = None
        self._offline_lock = threading.Lock()
        self._offline_ready = False

    def load(self) -> None:
        asr_dir = self.haas_root / "Haas-ASR"
        if not asr_dir.is_dir():
            raise FileNotFoundError(f"Haas-ASR folder not found: {asr_dir}")
        if not self.model_dir.is_dir():
            raise FileNotFoundError(f"model folder not found: {self.model_dir}")
        if str(asr_dir) not in sys.path:
            sys.path.insert(0, str(asr_dir))
        t0 = time.perf_counter()
        from ondevice.onnx.run import OnnxTranscriber

        self._tr = OnnxTranscriber(self.model_dir, threads=self.threads or None)
        log.info(
            "model loaded in %.2fs (providers %s, threads %s)",
            time.perf_counter() - t0, self._tr.providers, self.threads or "default",
        )
        self._vocab = self._build_vocabulary()

    def set_vocab_alpha(self, alpha: float) -> None:
        """Change the boost strength without reloading the model. Applies from the next session:
        a running session keeps the Vocabulary it was created with. Safe before/while loading
        (load() builds the vocabulary from the current alpha)."""
        self.vocab_alpha = alpha
        if self._tr is not None:
            self._vocab = self._build_vocabulary()  # single assignment

    def _build_vocabulary(self):
        """Invalid entries never stop the app: log and run without the vocabulary."""
        if not self.vocab_entries:
            return None
        try:
            from ondevice.onnx.boosting import Vocabulary

            vocab = Vocabulary.parse(self.vocab_entries, alpha=self.vocab_alpha or None)
            log.info("custom vocabulary: %d words (alpha %.2f)", len(vocab.words), vocab.alpha)
            return vocab
        except Exception:
            log.exception("custom vocabulary is invalid; continuing without it")
            return None

    def new_session(self) -> AsrSession:
        if self._tr is None:
            raise RuntimeError("engine not loaded")
        return _StreamSession(
            self._tr.make_stream_session(mode=self.mode, vocabulary=self._vocab)
        )

    def transcribe(self, audio: np.ndarray) -> str:
        """One-shot (offline) recognition. Serialized: the recording thread and the speed check
        may call it at the same time."""
        if self._tr is None:
            raise RuntimeError("engine not loaded")
        x = np.asarray(audio, dtype=np.float32)
        if x.size < self.MIN_OFFLINE_SAMPLES:
            return ""
        with self._offline_lock:
            text = self._tr.transcribe(x, mode=self.mode, vocabulary=self._vocab)
            self._offline_ready = True
        return text

    @property
    def offline_ready(self) -> bool:
        return self._offline_ready

    def prepare_offline(self) -> None:
        """Load the offline encoder ahead of time. Idempotent; never raises."""
        if self._offline_ready or self._tr is None:
            return
        try:
            t0 = time.perf_counter()
            self.transcribe(np.zeros(8000, dtype=np.float32))
            log.info("offline recognizer ready in %.2fs", time.perf_counter() - t0)
        except Exception:
            log.exception("could not prepare the offline recognizer")

    def warmup(self) -> None:
        t0 = time.perf_counter()
        s = self.new_session()
        s.push(np.zeros(16000, dtype=np.float32))
        s.process()
        s.flush()
        log.info("warmup done in %.2fs", time.perf_counter() - t0)
