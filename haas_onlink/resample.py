"""Pure resampling to 16 kHz: FIR decimation for integer ratios, linear interpolation otherwise."""

from __future__ import annotations

import numpy as np


def _fir_lowpass(ratio: int) -> np.ndarray:
    taps = 16 * ratio + 1
    n = np.arange(taps) - (taps - 1) / 2
    fc = 0.45 / ratio  # cycles/sample, a bit under the new Nyquist
    h = 2 * fc * np.sinc(2 * fc * n) * np.hamming(taps)
    return (h / h.sum()).astype(np.float32)


class StreamResampler:
    """Chunk-wise resampler that keeps state between calls."""

    def __init__(self, src: int, dst: int = 16000):
        self.src, self.dst = src, dst
        self._buf = np.zeros(0, dtype=np.float32)
        self._pos = 0.0
        if src == dst:
            self._mode = "pass"
        elif src > dst and src % dst == 0:
            self._mode = "fir"
            self._ratio = src // dst
            self._h = _fir_lowpass(self._ratio)
        else:
            self._mode = "linear"
            self._step = src / dst

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        if self._mode == "pass":
            return x
        self._buf = np.concatenate([self._buf, x])
        buf = self._buf
        if self._mode == "fir":
            taps = len(self._h)
            valid = len(buf) - taps + 1
            if valid <= 0:
                return np.zeros(0, dtype=np.float32)
            y = np.convolve(buf, self._h, mode="valid")
            n = -(-valid // self._ratio)
            out = y[:: self._ratio][:n].astype(np.float32)
            self._buf = buf[n * self._ratio :]
            return out
        # linear
        if len(buf) < 2:
            return np.zeros(0, dtype=np.float32)
        last = len(buf) - 1
        n = int((last - self._pos) / self._step) + 1
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        idx = self._pos + self._step * np.arange(n)
        out = np.interp(idx, np.arange(len(buf)), buf).astype(np.float32)
        newpos = self._pos + self._step * n
        drop = min(int(newpos), len(buf))
        self._buf = buf[drop:]
        self._pos = newpos - drop
        return out


def resample(x: np.ndarray, src: int, dst: int = 16000) -> np.ndarray:
    """One-shot resample (the FIR tail of a few ms is dropped)."""
    return StreamResampler(src, dst).process(x)
