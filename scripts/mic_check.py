"""Step 1: microphone -> streaming recognition -> console (no key hooks, no text insertion).

Recording runs only between two presses of Enter. It never restarts on its own.

    .venv/bin/python scripts/mic_check.py           # Enter: start / Enter: stop / q + Enter: quit
    .venv/bin/python scripts/mic_check.py --list    # list input devices
    .venv/bin/python scripts/mic_check.py --wav F   # feed a 16 kHz wav instead of the mic (real-time pace)
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from haas_onlink.asr import HaasStreamEngine  # noqa: E402
from haas_onlink.audio import Recorder  # noqa: E402
from haas_onlink.config import load_config  # noqa: E402
from haas_onlink.logging_setup import LOG_DIR, setup_logging  # noqa: E402

log = logging.getLogger("haas_onlink.mic_check")
SILENCE_WARN_SECONDS = 1.5  # macOS gives all-zero audio when microphone access is denied


def show(line: str) -> None:
    sys.stdout.write("\r\033[K" + line)
    sys.stdout.flush()


def tail(text: str, n: int = 40) -> str:
    return text if len(text) <= n else "…" + text[-n:]


def list_devices() -> None:
    import sounddevice as sd

    default_in = sd.default.device[0]
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            mark = "*" if i == default_in else " "
            print(f"{mark} {i}: {d['name']} ({d['max_input_channels']}ch, {d['default_samplerate']:.0f} Hz)")
    print("* = システムの既定の入力")


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        if w.getframerate() != 16000 or w.getsampwidth() != 2:
            raise ValueError(f"{path}: 16 kHz / 16-bit の wav が必要です")
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
        if w.getnchannels() > 1:
            data = data.reshape(-1, w.getnchannels()).mean(axis=1)
    return data


class Run:
    """One recording: audio source -> stream session, until stop is set."""

    def __init__(self, engine: HaasStreamEngine, max_seconds: int):
        self.engine = engine
        self.max_seconds = max_seconds
        self.stop = threading.Event()
        self.audio_seconds = 0.0
        self.peak = 0.0
        self.busy = 0.0  # seconds spent in recognition
        self.error: BaseException | None = None
        self.max_hit = False

    def feed(self, session, chunk: np.ndarray) -> None:
        self.audio_seconds += len(chunk) / 16000
        if len(chunk):
            self.peak = max(self.peak, float(np.abs(chunk).max()))
        t0 = time.perf_counter()
        session.push(chunk)
        session.process()
        self.busy += time.perf_counter() - t0

    def status(self, label: str, session) -> str:
        return f"● {label} {self.audio_seconds:4.1f}s | {tail(session.text)}"

    def from_mic(self, recorder: Recorder, session) -> None:
        warned = False
        while not self.stop.is_set():
            chunk = recorder.read(timeout=0.05)
            if chunk is None:
                continue
            self.feed(session, chunk)
            if not warned and self.audio_seconds >= SILENCE_WARN_SECONDS and self.peak == 0.0:
                warned = True
                log.warning("microphone gives only silence (access denied?)")
                show("")
                print(
                    "⚠ マイクの音が全部無音です。macOS の「プライバシーとセキュリティ」→「マイク」で、"
                    "このターミナルのアプリが許可されているか確認してください。"
                )
            show(self.status("録音中(Enter で停止)", session))
            if self.audio_seconds >= self.max_seconds:
                self.max_hit = True
                self.stop.set()

    def from_wav(self, audio: np.ndarray, session) -> None:
        piece = 1600  # 100 ms, like the microphone blocks
        t_start = time.perf_counter()
        for i in range(0, len(audio), piece):
            if self.stop.is_set():
                break
            self.feed(session, audio[i : i + piece])
            show(self.status("wav 再生中", session))
            wait = t_start + (i + piece) / 16000 - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
        self.stop.set()


def finish(run: Run, session) -> str:
    t0 = time.perf_counter()
    text = session.flush()
    t_flush = time.perf_counter() - t0
    show("")
    print(f"✓ 確定({len(text)}文字): {text}")
    load = run.busy / run.audio_seconds if run.audio_seconds else 0.0
    print(
        f"  音声 {run.audio_seconds:.1f}s / 認識の負荷 {load:.2f}x(1未満なら追いつく) / "
        f"確定処理 {t_flush * 1000:.0f} ms / 最大音量 {run.peak:.2f}"
    )
    log.info(
        "recording done: audio %.1fs, load %.2fx, flush %d ms, peak %.2f, %d chars",
        run.audio_seconds, load, t_flush * 1000, run.peak, len(text),
    )
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description="マイク → ストリーミング認識の疎通確認")
    ap.add_argument("--list", action="store_true", help="入力デバイスの一覧を出す")
    ap.add_argument("--wav", type=Path, help="マイクの代わりに 16 kHz wav を流す")
    ap.add_argument("--config", type=Path, help="config.toml の場所")
    args = ap.parse_args()

    if args.list:
        list_devices()
        return 0

    setup_logging()
    cfg = load_config(args.config)
    log.info("mic_check start (mode %s, threads %s)", cfg.mode, cfg.threads)
    print("モデルを読み込み中…")
    engine = HaasStreamEngine(
        cfg.haas_root, cfg.model_dir, cfg.mode, cfg.vocabulary, cfg.vocab_alpha, cfg.threads
    )
    try:
        t0 = time.perf_counter()
        engine.load()
        engine.warmup()
        print(f"準備完了({time.perf_counter() - t0:.1f}秒)")
    except Exception as e:
        log.exception("engine load failed")
        print(f"⚠ モデルを読み込めませんでした: {e}\n  ログ: {LOG_DIR}")
        return 1

    if args.wav:
        run = Run(engine, cfg.max_record_seconds)
        session = engine.new_session()
        try:
            run.from_wav(read_wav(args.wav), session)
            finish(run, session)
        except Exception as e:
            log.exception("wav run failed")
            print(f"\n⚠ {e}")
            return 1
        return 0

    recorder = Recorder(device=cfg.input_device)
    try:
        print(f"マイク: {recorder.device_name()}")
    except Exception as e:
        log.exception("microphone lookup failed")
        print(f"⚠ マイクが見つかりません: {e}\n  一覧: .venv/bin/python scripts/mic_check.py --list")
        return 1

    while True:
        try:
            cmd = input("\nEnter で録音開始 / q + Enter で終了 > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if cmd == "q":
            return 0

        run = Run(engine, cfg.max_record_seconds)
        session = engine.new_session()
        t0 = time.perf_counter()
        try:
            recorder.start()
        except Exception as e:
            log.exception("microphone open failed")
            print(f"⚠ マイクを開けませんでした: {e}")
            continue
        log.info("mic ready in %d ms", (time.perf_counter() - t0) * 1000)
        print(f"(マイクが開くまで {(time.perf_counter() - t0) * 1000:.0f} ms)")

        worker = threading.Thread(target=lambda: _guard(run, run.from_mic, recorder, session), daemon=True)
        worker.start()
        quit_after = False
        try:
            waiter = threading.Thread(target=lambda: (input(), run.stop.set()), daemon=True)
            waiter.start()
            while not run.stop.is_set():
                run.stop.wait(0.1)
        except KeyboardInterrupt:
            run.stop.set()
            quit_after = True  # the Enter waiter is still reading stdin, so do not prompt again
        worker.join()
        recorder.stop()  # always close the microphone
        if run.max_hit and not quit_after:
            print(f"\n(最大録音時間 {cfg.max_record_seconds} 秒に達したので停止しました。Enter を押してください)")
            waiter.join()
        if run.error is not None:
            show("")
            print(f"⚠ 認識中にエラー: {run.error}\n  ログ: {LOG_DIR}")
            if quit_after:
                return 1
            continue
        try:
            finish(run, session)
        except Exception as e:
            log.exception("flush failed")
            print(f"⚠ 確定処理でエラー: {e}")
        if quit_after:
            return 0


def _guard(run: Run, fn, *a) -> None:
    try:
        fn(*a)
    except BaseException as e:  # reported by the main thread; never die silently
        log.exception("recording worker failed")
        run.error = e
        run.stop.set()


if __name__ == "__main__":
    sys.exit(main())
