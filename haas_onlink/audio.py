"""Microphone recorder. The stream is opened only in start() and always closed in stop()."""

from __future__ import annotations

import logging
import queue

import numpy as np

from .resample import StreamResampler

log = logging.getLogger("haas_onlink.audio")

TARGET_RATE = 16000


class Recorder:
    def __init__(self, block_ms: int = 100, device: str = ""):
        self.block_ms = block_ms
        self.device = device  # name substring; "" = system default input
        self._stream = None
        self._q: "queue.Queue[np.ndarray]" = queue.Queue()
        self._resampler: StreamResampler | None = None
        self.overflows = 0

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def _callback(self, indata, frames, time_info, status) -> None:
        if status:
            self.overflows += 1
        mono = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
        self._q.put(mono)

    def _open(self, rate: int):
        import sounddevice as sd

        return sd.InputStream(
            device=self._device_index(),
            samplerate=rate,
            channels=1,
            dtype="float32",
            blocksize=int(rate * self.block_ms / 1000),
            callback=self._callback,
        )

    def _device_index(self) -> int | None:
        """Index of the first input device whose name contains self.device, else None (default)."""
        if not self.device:
            return None
        import sounddevice as sd

        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and self.device.lower() in d["name"].lower():
                return i
        raise RuntimeError(f"microphone not found: {self.device!r}")

    def device_name(self) -> str:
        import sounddevice as sd

        idx = self._device_index()
        return sd.query_devices(idx if idx is not None else sd.default.device[0])["name"]

    def start(self) -> None:
        if self._stream is not None:
            return
        self._q = queue.Queue()
        self._resampler = None
        self.overflows = 0
        stream = None
        try:
            try:
                stream = self._open(TARGET_RATE)
                stream.start()
            except Exception as e:
                log.info("16 kHz open failed (%s); falling back to device default rate", e)
                if stream is not None:
                    stream.close()
                import sounddevice as sd

                idx = self._device_index()
                info = sd.query_devices(idx) if idx is not None else sd.query_devices(kind="input")
                rate = int(info["default_samplerate"])
                stream = self._open(rate)
                stream.start()
                self._resampler = StreamResampler(rate, TARGET_RATE)
                log.info("recording at %d Hz with resample to 16 kHz", rate)
        except Exception:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            raise
        self._stream = stream

    def read(self, timeout: float = 0.05) -> np.ndarray | None:
        """Next audio chunk at 16 kHz, or None if none is available within timeout."""
        try:
            chunk = self._q.get(timeout=timeout) if timeout > 0 else self._q.get_nowait()
        except queue.Empty:
            return None
        if self._resampler is not None:
            chunk = self._resampler.process(chunk)
        return chunk

    def stop(self) -> None:
        s, self._stream = self._stream, None
        if s is None:
            return
        try:
            s.stop()
        except Exception:
            log.exception("error stopping input stream")
        finally:
            try:
                s.close()
            except Exception:
                log.exception("error closing input stream")
