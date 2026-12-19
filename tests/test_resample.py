import numpy as np

from haas_onlink.resample import StreamResampler, resample


def sine(freq, sr, secs=1.0):
    t = np.arange(int(sr * secs)) / sr
    return np.sin(2 * np.pi * freq * t).astype(np.float32)


def dominant(x, sr):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / sr)[spec.argmax()]


def test_48k_to_16k():
    y = resample(sine(440, 48000), 48000)
    assert abs(len(y) - 16000) <= 20
    assert abs(dominant(y, 16000) - 440) < 5
    assert abs(np.abs(y[200:-200]).max() - 1.0) < 0.05


def test_44k1_to_16k():
    y = resample(sine(1000, 44100), 44100)
    assert abs(len(y) - 16000) <= 5
    assert abs(dominant(y, 16000) - 1000) < 5


def test_aliasing_suppressed():
    y = resample(sine(12000, 48000), 48000)  # above the 8 kHz Nyquist of the target
    assert np.abs(y[200:-200]).max() < 0.05


def test_chunked_matches_oneshot_length():
    x = sine(300, 48000, 2.0)
    r = StreamResampler(48000)
    out = np.concatenate([r.process(x[i : i + 4800]) for i in range(0, len(x), 4800)])
    one = resample(x, 48000)
    assert abs(len(out) - len(one)) <= 1
    n = min(len(out), len(one))
    assert np.allclose(out[:n], one[:n], atol=1e-4)


def test_passthrough():
    x = sine(300, 16000, 0.1)
    assert np.array_equal(resample(x, 16000), x)
