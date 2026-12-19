"""Step 0 benchmark: Haas-ja-v1.5 ONNX INT8 streaming on this Mac (CPU).

Uses only the streaming encoder, like the app (the offline encoder is never loaded).
Feeds audio in 100 ms pieces like a live mic and times every encoder step.
Uses only numpy + onnxruntime (wav via the stdlib `wave`, memory via `ps`).

    .venv/bin/python bench/bench.py [--threads N] [wav ...]
"""

from __future__ import annotations

import argparse
import os
import resource
import subprocess
import sys
import time
import wave
from pathlib import Path

BASE = Path.home() / "AI_Work" / "Haas-onLinK-mac"
HAAS_ROOT = BASE / "Haas-ja-v1.5-ONNX-test"
MODEL_DIR = HAAS_ROOT / "models" / "Haas-ja-v1.5-int8"
AUDIO_DIR = BASE / "Haas-onLinK" / "bench" / "audio"
VOCAB = [  # same entries as the Windows config.toml
    "IME=アイエムイー",
    "Haas-onLinK=ハースオンリンク",
    "ゴウ=ごう,号",
    "誤動作=ごどうさ",
    "たち悪い=たちわるい",
    "Windowsアップデート=ウィンドウズアップデート",
]
sys.path.insert(0, str(HAAS_ROOT / "Haas-ASR"))

import numpy as np  # noqa: E402


def rss_mb() -> float:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True)
    return int(out.stdout.strip()) / 1024


def peak_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024  # bytes on macOS


def load(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == 16000, f"{path}: {w.getframerate()} Hz"
        assert w.getsampwidth() == 2, f"{path}: {w.getsampwidth() * 8}-bit"
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
        if w.getnchannels() > 1:
            data = data.reshape(-1, w.getnchannels()).mean(axis=1)
    return data


def run_stream(tr, audio: np.ndarray, vocabulary=None) -> tuple[str, list[float], float, float, object]:
    t0 = time.perf_counter()
    sess = tr.make_stream_session(mode="intended", vocabulary=vocabulary)
    t_sess = time.perf_counter() - t0
    steps: list[float] = []
    piece = 1600
    for i in range(0, len(audio), piece):
        sess.push(audio[i : i + piece])
        while sess.ready():
            s0 = time.perf_counter()
            sess.step()
            steps.append(time.perf_counter() - s0)
    f0 = time.perf_counter()
    text = sess.flush()
    return text, steps, t_sess, time.perf_counter() - f0, sess


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", type=int, default=None, help="ORT intra-op threads (default: Haas default)")
    ap.add_argument("wavs", nargs="*")
    args = ap.parse_args()
    wavs = [Path(p) for p in args.wavs] or sorted(AUDIO_DIR.glob("*.wav"))

    print(f"cpu_count {os.cpu_count()}, threads {args.threads or 'default'}, rss at start {rss_mb():.0f} MB")
    t0 = time.perf_counter()
    from ondevice.onnx.boosting import Vocabulary
    from ondevice.onnx.run import OnnxTranscriber

    t_import = time.perf_counter() - t0
    t0 = time.perf_counter()
    tr = OnnxTranscriber(MODEL_DIR, threads=args.threads)
    t_init = time.perf_counter() - t0
    print(f"import {t_import:.2f}s, init {t_init:.2f}s, providers {tr.providers}, rss {rss_mb():.0f} MB")

    t0 = time.perf_counter()
    vocab = Vocabulary.parse(VOCAB)
    print(f"vocabulary parse {time.perf_counter() - t0:.2f}s ({len(vocab.words)} words)")

    t0 = time.perf_counter()
    run_stream(tr, np.zeros(16000, dtype=np.float32))
    print(f"warmup (stream encoder load + 1s silence) {time.perf_counter() - t0:.2f}s, rss {rss_mb():.0f} MB")

    for wav in wavs:
        audio = load(wav)
        dur = len(audio) / 16000
        print(f"\n== {wav.name} ({dur:.1f}s)")
        for label, voc in (("plain", None), ("vocab", vocab)):
            text, steps, t_sess, t_flush, sess = run_stream(tr, audio, voc)
            st = np.array(steps) if steps else np.zeros(1)
            chunk_ms = sess.chunk_samples / 16000 * 1000
            print(
                f"stream {label}: session {t_sess * 1000:.0f} ms, {len(steps)} steps "
                f"(chunk {chunk_ms:.0f} ms, latency {sess.latency_seconds:.2f}s), "
                f"step mean {st.mean() * 1000:.0f} / p95 {np.percentile(st, 95) * 1000:.0f} / "
                f"max {st.max() * 1000:.0f} ms, load {st.mean() * 1000 / chunk_ms:.2f}x realtime, "
                f"total RTFx {dur / (st.sum() + t_flush):.1f}, flush {t_flush * 1000:.0f} ms"
            )
            print(f"  text: {text}")

    print(f"\nrss at end {rss_mb():.0f} MB, peak {peak_mb():.0f} MB")


if __name__ == "__main__":
    main()
