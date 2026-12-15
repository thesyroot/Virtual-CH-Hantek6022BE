"""Signal processing, pure numpy. Ports of HantekDsoControl::convertRawDataToSamples, Triggering,
MathChannel, SpectrumGenerator and GraphGenerator (sinc) from OpenHantek6022. No Qt here."""
import re
from functools import lru_cache

import numpy as np

from . import protocol as P


# ---------------------------------------------------------------- conversion
def channel_counts(raw, ch, channels, oversample, net=P.SAMPLESIZE):
    """Raw ADC counts of one channel: settle transient dropped, newest net*oversample samples."""
    x = raw[ch::channels]
    keep = min((len(x) // oversample) * oversample, net * oversample)
    return x[len(x) - keep:]


def to_volts(raw, ch, channels, gain_id, calib, oversample, high_speed=False, probe=1.0, invert=False,
             offset_corr=0.0, gain_corr=1.0, net=P.SAMPLESIZE):
    """Raw interleaved ADC bytes -> volts for one channel. Averages `oversample` raw samples per
    output sample. offset_corr / gain_corr: live calibration (ADC counts / factor). Returns (volts, clipped)."""
    x = channel_counts(raw, ch, channels, oversample, net)
    clipped = bool(np.any((x == 0) | (x == 255)))
    avg = x.reshape(-1, oversample).mean(axis=1) if oversample > 1 else x.astype(np.float64)
    scale = calib.gain_factor(gain_id, ch) * gain_corr * probe * (-1 if invert else 1) / P.VOLTAGE_SCALE[gain_id]
    return (avg - calib.offset(gain_id, ch, high_speed) - offset_corr) * scale, clipped


# ---------------------------------------------------------------- trigger
SMOOTH = [1, 20, 400]  # trigger.smooth 0/1/2 -> samples averaged before/after the edge


def edges(v, level, slope, smooth=1, begin=0, end=None):
    """Indices i where v crosses `level` (slope +1 rising / -1 falling) and the mean of the `smooth`
    samples before stays on the old side and after on the new side (Triggering::searchTriggerPoint)."""
    n = len(v)
    end = n if end is None else end
    k = max(1, smooth)
    s = slope * v
    lvl = slope * level
    i = np.flatnonzero((s[1:] >= lvl) & (s[:-1] < lvl)) + 1
    i = i[(i >= max(begin, k)) & (i < min(end, n - k - 1))]
    if not len(i):
        return i
    cs = np.concatenate(([0.0], np.cumsum(s)))
    before = (cs[i] - cs[i - k]) / k
    after = (cs[i + 1 + k] - cs[i + 1]) / k
    return i[(before < lvl) & (after > lvl)]


def find_trigger(v, level, slope, pre, post, smooth=1):
    """First qualifying edge leaving `pre` samples before and `post` after. None if absent."""
    e = edges(v, level, slope, smooth, pre, len(v) - post + 1)
    return int(e[0]) if len(e) else None


def pulse_widths(v, level, slope, start, rate):
    """Widths of the pulse after the trigger and of the following gap (OpenHantek pulseWidth1/2).
    Schmitt hysteresis (5 % of Vpp) so a noisy edge that wiggles across the level counts once;
    each edge is then placed at its last crossing of the level itself."""
    s = slope * v[start:]
    h = max(0.05 * float(s.max() - s.min()), 1e-12)
    lvl = slope * level
    _, rise, fall = schmitt(s, lvl - h, lvl + h)

    def at_level(j, above):  # last sample before j still on the old side of the level, +1
        k = np.flatnonzero(s[:j] >= lvl) if above else np.flatnonzero(s[:j] < lvl)
        return int(k[-1]) + 1 if len(k) else j

    if not len(fall):
        return 0.0, 0.0
    e2 = at_level(int(fall[0]), True)
    nxt = rise[rise > fall[0]]
    e3 = at_level(int(nxt[0]), False) if len(nxt) else None
    return e2 / rate, ((e3 - e2) / rate if e3 is not None else 0.0)


# ---------------------------------------------------------------- math channel
def _lowpass(x, screen, tau):
    """Zero-phase bidirectional one-pole IIR (MathChannel LP10/LP100, Smith ch. 19)."""
    b1 = np.exp(-len(x) / 2 / max(screen, 1) / tau)
    a0, avg = 1 - b1, float(x.mean())

    def run(seq):  # shortcut: python loop (~5 ms / 20k samples); scipy.signal.lfilter if it ever matters
        out, y = [], avg
        for s in seq:
            out.append(y)
            y = a0 * s + b1 * y
        return np.asarray(out)

    xs = x.tolist()
    return (run(xs) + run(xs[::-1])[::-1]) / 2


def _bin(f):
    return lambda a, b, lv, sc: f(a >= lv[0], b >= lv[1]).astype(np.float64)


# name -> (function(ch1, ch2, trigger_levels, screen_samples), unit, signed)
MATH_MODES = {
    "CH1 + CH2": (lambda a, b, lv, sc: a + b, "V", True),
    "CH1 − CH2": (lambda a, b, lv, sc: a - b, "V", True),
    "CH2 − CH1": (lambda a, b, lv, sc: b - a, "V", True),
    "CH1 × CH2": (lambda a, b, lv, sc: a * b, "V²", True),
    "CH1 & CH2": (_bin(lambda x, y: x & y), "", False),
    "/CH1 & /CH2": (_bin(lambda x, y: ~x & ~y), "", False),
    "/CH1 & CH2": (_bin(lambda x, y: ~x & y), "", False),
    "CH1 & /CH2": (_bin(lambda x, y: x & ~y), "", False),
    "CH1 ^ CH2": (_bin(lambda x, y: x ^ y), "", False),
    "CH1 ≡ CH2": (_bin(lambda x, y: x == y), "", False),
    "CH1 > CH2": (lambda a, b, lv, sc: (a > b).astype(np.float64), "", False),
    "CH1 < CH2": (lambda a, b, lv, sc: (b > a).astype(np.float64), "", False),
    "CH1 LP10": (lambda a, b, lv, sc: _lowpass(a, sc, 10), "V", True),
    "CH2 LP10": (lambda a, b, lv, sc: _lowpass(b, sc, 10), "V", True),
    "CH1 LP100": (lambda a, b, lv, sc: _lowpass(a, sc, 100), "V", True),
    "CH2 LP100": (lambda a, b, lv, sc: _lowpass(b, sc, 100), "V", True),
    "CH1²": (lambda a, b, lv, sc: a * a, "V²", True),
    "CH2²": (lambda a, b, lv, sc: b * b, "V²", True),
    "CH1 AC": (lambda a, b, lv, sc: a - a.mean(), "V", True),
    "CH2 AC": (lambda a, b, lv, sc: b - b.mean(), "V", True),
    "CH1 DC": (lambda a, b, lv, sc: np.full_like(a, a.mean()), "V", True),
    "CH2 DC": (lambda a, b, lv, sc: np.full_like(b, b.mean()), "V", True),
    "|CH1|": (lambda a, b, lv, sc: np.abs(a), "V", True),
    "|CH2|": (lambda a, b, lv, sc: np.abs(b), "V", True),
    "sign CH1": (lambda a, b, lv, sc: np.where(a < 0, -1.0, 1.0), "", True),
    "sign CH2": (lambda a, b, lv, sc: np.where(b < 0, -1.0, 1.0), "", True),
    "sign AC CH1": (lambda a, b, lv, sc: np.where(a < a.mean(), -1.0, 1.0), "", True),
    "sign AC CH2": (lambda a, b, lv, sc: np.where(b < b.mean(), -1.0, 1.0), "", True),
    "CH1 trig": (lambda a, b, lv, sc: (a >= lv[0]).astype(np.float64), "", False),
    "CH2 trig": (lambda a, b, lv, sc: (b >= lv[1]).astype(np.float64), "", False),
}
MATH_NAMES = list(MATH_MODES)


def math_channel(mode, a, b, levels, screen, invert=False):
    fn, unit, signed = MATH_MODES[MATH_NAMES[mode]]
    v = fn(a, b, levels, screen)
    return (-v if invert and signed else v), unit


# ---------------------------------------------------------------- measurements
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
DB_REF = {"dBV": 1.0, "dBu": 0.7746, "dBm": 0.2236}  # dBm = 1 mW @ 50 Ω


def note(freq):
    """Musical note of an audio frequency, e.g. 'A4 +3' (cents)."""
    if not 10 < freq < 24000:
        return ""
    semis = 12 * np.log2(freq / 440.0) + 57  # semitones above C0
    n = int(round(semis))
    cents = int(round(100 * (semis - n)))
    return f"{NOTES[n % 12]}{n // 12}" + (f" {cents:+d}" if cents else "")


def schmitt(v, lo, hi):
    """Schmitt-trigger state (1 high, 0 low, -1 unknown) plus rising/falling edge indices. Vectorized."""
    n = len(v)
    s = np.full(n, -1, np.int8)
    s[v >= hi] = 1
    s[v <= lo] = 0
    idx = np.where(s >= 0, np.arange(n), 0)
    np.maximum.accumulate(idx, out=idx)
    state = s[idx]
    prev, cur = state[:-1], state[1:]
    return state, np.flatnonzero((prev == 0) & (cur == 1)) + 1, np.flatnonzero((prev == 1) & (cur == 0)) + 1


def frequency(v, rate):
    """Fundamental frequency by autocorrelation (robust for any periodic shape, unlike level
    crossings). Refined on the furthest period multiple that fits + parabolic peak. 0 if aperiodic."""
    x = v - v.mean()
    n = len(x)
    if n < 16 or not x.any():
        return 0.0
    spec = np.fft.rfft(x, 2 * n)
    r = np.fft.irfft(spec.real ** 2 + spec.imag ** 2)[:n]
    r /= r[0]
    neg = np.flatnonzero(r < 0)
    hi = n * 3 // 4
    if not len(neg) or neg[0] >= hi:
        return 0.0
    k = int(neg[0] + np.argmax(r[neg[0]:hi]))
    if r[k] < 0.2:  # weak correlation: noise, not a periodic signal
        return 0.0
    def peak(c, half):  # parabolic-refined maximum of r near lag c
        lo_, hi_ = max(int(c - half), 1), min(int(c + half) + 1, n - 1)
        j = int(lo_ + np.argmax(r[lo_:hi_]))
        den = r[j - 1] - 2 * r[j] + r[j + 1]
        return j + (0.5 * (r[j - 1] - r[j + 1]) / den if den else 0.0)

    period, m = peak(k, 1), 1
    while 2 * m * period < hi:  # double the multiple each step: error shrinks, never jumps a period
        m *= 2
        period = peak(m * period, max(period / 4, 1)) / m
    return float(rate / period)


def measure(v, rate, db_unit="dBV", load=0.0):
    """Scope measurements for one trace. load > 0 adds the power dissipated in that resistance."""
    if len(v) < 2:
        return {}
    vmax, vmin, dc = float(v.max()), float(v.min()), float(v.mean())
    ac = float(v.std())
    rms = float(np.sqrt(dc * dc + ac * ac))
    m = {"Vpp": vmax - vmin, "Max": vmax, "Min": vmin, "DC": dc, "AC": ac, "RMS": rms,
         "dB": 20 * np.log10(rms / DB_REF[db_unit]) if rms > 1e-9 else -np.inf}
    freq = duty = 0.0
    if m["Vpp"] > 0.02:  # ~ a few ADC counts: below that it is noise
        freq = frequency(v, rate)
        h = 0.1 * m["Vpp"]
        mid = (vmax + vmin) / 2
        state, r, _ = schmitt(v, mid - h, mid + h)
        if freq and len(r) >= 2:
            duty = float(np.mean(state[r[0]:r[-1]] == 1))
    m["Freq"], m["Period"], m["Duty"] = freq, (1 / freq if freq else 0.0), duty
    if load > 0:
        m["Power"] = rms * rms / load
    return m


# ---------------------------------------------------------------- spectrum
def _cos_sum(n, *a):
    k = 2 * np.pi * np.arange(n) / (n - 1)
    return sum(c * (-1) ** i * np.cos(i * k) for i, c in enumerate(a))


def _lin(n):
    return np.arange(n) - (n - 1) / 2


WINDOWS = {  # post/analysissettings.h WindowFunction, same order
    "Rectangular": np.ones,
    "Hann": lambda n: _cos_sum(n, 0.5, 0.5),
    "Hamming": lambda n: _cos_sum(n, 0.54, 0.46),
    "Cosine": lambda n: np.sin(np.pi * np.arange(n) / (n - 1)),
    "Lanczos": lambda n: np.sinc(2 * np.arange(n) / (n - 1) - 1),
    "Triangular": lambda n: 1 - np.abs(_lin(n) / (n / 2)),
    "Bartlett": lambda n: 1 - np.abs(_lin(n) / ((n - 1) / 2)),
    "Bartlett-Hann": lambda n: (0.62 - 0.48 * np.abs(np.arange(n) / (n - 1) - 0.5)
                                - 0.38 * np.cos(2 * np.pi * np.arange(n) / (n - 1))),
    "Gauss": lambda n: np.exp(-0.5 * (_lin(n) / (0.3 * (n - 1) / 2)) ** 2),
    "Kaiser": lambda n: np.kaiser(n, 3.0 * np.pi),
    "Blackman": lambda n: _cos_sum(n, 0.42, 0.5, 0.08),
    "Nuttall": lambda n: _cos_sum(n, 0.355768, 0.487396, 0.144232, 0.012604),
    "Blackman-Harris": lambda n: _cos_sum(n, 0.35875, 0.48829, 0.14128, 0.01168),
    "Blackman-Nuttall": lambda n: _cos_sum(n, 0.3635819, 0.4891775, 0.1365995, 0.0106411),
    "Flat top": lambda n: _cos_sum(n, 0.21557895, 0.41663158, 0.277263158, 0.083578947, 0.006947368),
}


@lru_cache(maxsize=16)
def _window(name, n):
    w = WINDOWS[name](n)
    return w, 2.0 / w.sum()


def spectrum(v, rate, window="Hann"):
    """Returns (freqs Hz, magnitude dBV rms, amplitude V peak)."""
    w, scale = _window(window, len(v))
    amp = np.abs(np.fft.rfft(v * w)) * scale
    amp[0] /= 2
    db = 20 * np.log10(amp / np.sqrt(2) + 1e-12)
    return np.fft.rfftfreq(len(v), 1 / rate), db, amp


def thd(amp, harmonics=10):
    """Total harmonic distortion from a peak-amplitude spectrum (fundamental = biggest non-DC bin)."""
    if len(amp) < 8:
        return 0.0
    f0 = int(np.argmax(amp[3:])) + 3
    fund = amp[max(f0 - 2, 0):f0 + 3].max()
    power = 0.0
    for k in range(2, harmonics + 1):
        b = k * f0
        if b + 2 >= len(amp):
            break
        power += amp[b - 2:b + 3].max() ** 2
    return float(np.sqrt(power) / fund) if fund > 0 else 0.0


# ---------------------------------------------------------------- display helpers
def max_bins(x, y, edges_x):
    """Max of y inside each [edges_x[i], edges_x[i+1]) bin; empty bins dropped. For spectra."""
    idx = np.searchsorted(x, edges_x)
    idx = np.unique(idx[idx < len(x)])
    if len(idx) < 2:
        return x, y
    return x[idx], np.maximum.reduceat(y, idx)


def decimate_spectrum(f, db, log, points=1200):
    """Max-hold the spectrum down to ~`points` (bins never hide a peak). Drops DC on log axes."""
    if log:
        f, db = f[1:], db[1:]
        grid = np.geomspace(f[0], f[-1], points)
    else:
        grid = np.linspace(f[0], f[-1], points)
    return max_bins(f, db, grid) if len(f) > points else (f, db)


def peak_decimate(x, y, points=2400):  # ~2 points per pixel column of a full-HD plot
    """Min/max envelope per segment (keeps glitches visible) for monotonic x."""
    n = len(y)
    if n <= points:
        return x, y
    seg = points // 2
    idx = np.linspace(0, n, seg + 1).astype(int)[:-1]
    lo, hi = np.minimum.reduceat(y, idx), np.maximum.reduceat(y, idx)
    return np.repeat(x[idx], 2), np.column_stack((lo, hi)).ravel()


def sinc_upsample(v, factor):
    """Band-limited interpolation (FFT zero padding) — GraphGenerator's sinc mode."""
    n = len(v)
    spec = np.fft.rfft(v)
    out = np.zeros(n * factor // 2 + 1, complex)
    out[:len(spec)] = spec
    return np.fft.irfft(out, n * factor) * factor


def mean_decimate(x, y, points=2400):
    """Hi-Res: average each bin (noise drops by sqrt(samples per bin)); NaN-safe for the roll buffer."""
    n = len(y)
    if n <= points:
        return x, y
    k = -(-n // points)
    m = n // k * k
    return x[:m:k] + (x[k - 1] - x[0]) / 2, y[:m].reshape(-1, k).mean(axis=1)


# ---- custom math pipeline (MATH tab): one numpy expression per line, `x` = previous line's result ----
def _filt(x, fs, h):
    """Zero-phase filter in the frequency domain; mirrored padding avoids wrap-around at the edges."""
    n = len(x)
    z = np.r_[x[::-1], x, x[::-1]]
    f = np.fft.rfftfreq(3 * n, 1 / fs)
    return np.fft.irfft(np.fft.rfft(z) * h(np.maximum(f, 1e-12)), 3 * n)[n:2 * n]


def _namespace(a, b, fs):
    def lowpass(x, fc, order=4):
        return _filt(x, fs, lambda f: 1 / np.sqrt(1 + (f / fc) ** (2 * order)))

    def highpass(x, fc, order=4):
        return _filt(x, fs, lambda f: 1 / np.sqrt(1 + (fc / f) ** (2 * order)))

    def window_view(x, n):
        n = max(1, int(n))
        return np.lib.stride_tricks.sliding_window_view(np.pad(x, (n // 2, (n - 1) // 2), mode="edge"), n)

    def rms(x, n=None):
        if n is None:
            return float(np.sqrt(np.mean(np.square(x))))
        return np.sqrt(np.convolve(np.square(x), np.ones(int(n)) / int(n), mode="same"))

    def env(x):  # magnitude of the analytic signal (Hilbert)
        n = len(x)
        h = np.zeros(n)
        h[0] = 1
        h[1:(n + 1) // 2] = 2
        if n % 2 == 0:
            h[n // 2] = 1
        return np.abs(np.fft.ifft(np.fft.fft(x) * h))

    ns = {
        "__builtins__": {}, "np": np, "ch1": a, "ch2": b, "x": a, "fs": fs, "t": np.arange(len(a)) / fs,
        "pi": np.pi, "abs": np.abs, "sqrt": np.sqrt, "exp": np.exp, "log10": np.log10, "log": np.log,
        "sin": np.sin, "cos": np.cos, "sign": np.sign, "clip": np.clip, "where": np.where, "mean": np.mean,
        "maximum": np.maximum, "minimum": np.minimum, "min": np.min, "max": np.max,
        "lowpass": lowpass, "highpass": highpass, "rms": rms, "env": env,
        "bandpass": lambda x, f1, f2: highpass(lowpass(x, f2), f1),
        "notch": lambda x, f0, bw=None: _filt(x, fs, lambda f: 1 - np.exp(-((f - f0) / (bw or f0 / 10)) ** 2)),
        "smooth": lambda x, n: window_view(x, n).mean(axis=1),
        "median": lambda x, n: np.median(window_view(x, n), axis=1),
        "deriv": lambda x: np.gradient(x) * fs,
        "integ": lambda x: np.cumsum(x) / fs,
        "delay": lambda x, s: np.roll(x, int(round(s * fs))),
    }
    return ns


_ASSIGN = re.compile(r"^([A-Za-z_]\w*)\s*=(?!=)(.+)$")


@lru_cache(maxsize=32)
def compile_pipeline(text):
    steps = []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = _ASSIGN.match(line)
        name, expr = (m.group(1), m.group(2).strip()) if m else (None, line)
        try:
            steps.append((i, name, compile(expr, f"línea {i}", "eval")))
        except SyntaxError as e:
            raise ValueError(f"línea {i}: sintaxis ({e.msg})") from None
    if not steps:
        raise ValueError("expresión vacía")
    return tuple(steps)


def eval_pipeline(text, a, b, fs):
    """Run the user's pipeline on CH1/CH2 (volts). Raises ValueError('línea n: …') on any problem.
    Builtins are removed; this evaluates text the local user typed into their own app."""
    ns = _namespace(a, b, fs)
    for i, name, code in compile_pipeline(text):
        try:
            with np.errstate(all="ignore"):
                r = eval(code, ns)
        except Exception as e:  # anything the user's expression raises is reported, never crashes the thread
            raise ValueError(f"línea {i}: {type(e).__name__}: {e}") from None
        if np.ndim(r) == 0 and name:
            ns[name] = float(r)  # named constant: x is left untouched
            continue
        if np.iscomplexobj(r):
            r = np.abs(r)  # complex results (e.g. an FFT) are shown as magnitude
        try:
            r = np.broadcast_to(np.asarray(r, float), a.shape).copy()
        except (ValueError, TypeError):
            raise ValueError(f"línea {i}: el resultado tiene forma {np.shape(r)}, se esperaban {len(a)} muestras") from None
        ns["x"] = r
        if name:
            ns[name] = r
    return np.nan_to_num(ns["x"], nan=0.0, posinf=0.0, neginf=0.0)
