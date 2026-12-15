"""Acquisition thread (HantekDsoControl::stateMachine + CapturingThread + PostProcessing).

Everything heavy happens here: conversion, trigger, math, measurements, FFT and the decimation of
what gets drawn. The UI only calls setData on arrays that are already screen-sized.
Back-pressure: a new frame is emitted only after the UI has drawn the previous one, so the Qt
event queue can never pile up (that pile-up is what froze the UI with FFT on)."""
import copy
import threading
import time
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QThread, Signal

from . import calibration, dsp
from . import protocol as P
from .device import Hantek6022, ScopeError

MODES = ["Auto", "Normal", "Single", "Roll"]
MATH = 2  # index of the math channel in per-channel lists


def _l(*v):
    return field(default_factory=lambda: list(v))


@dataclass
class Settings:
    # vertical: CH1, CH2 (+ math fields)
    ch_on: list = _l(True, True)
    gain: list = _l(5, 5)              # index into P.GAIN_STEPS
    pos: list = _l(1.0, -2.0, 0.0)     # vertical position in divs: CH1, CH2, MATH
    probe: list = _l(1, 1)
    invert: list = _l(False, False, False)
    dc: list = _l(True, True)          # coupling DC (True) / AC
    math_on: bool = False
    math_mode: int = 1                 # index into dsp.MATH_NAMES
    math_gain: int = 5                 # index into P.MATH_GAIN_STEPS
    math_custom: bool = False          # True: math_expr pipeline instead of the math_mode preset
    math_expr: str = "ch1 - ch2\nlowpass(x, 5e3)"
    math_unit: str = "V"
    fft_on: list = _l(False, False, False)
    # horizontal / trigger
    timebase: float = 1e-3
    xy: bool = False
    calfreq: float = 1000
    trig_mode: str = "Auto"
    trig_src: int = 0                  # 0 CH1, 1 CH2, 2 MATH
    trig_slope: int = 0                # 0 rising, 1 falling, 2 both (alternating)
    trig_level: list = _l(0.0, 0.0, 0.0)
    trig_pos: float = 0.5
    trig_smooth: int = 0               # index into dsp.SMOOTH
    # spectrum / analysis
    window: str = "Hann"
    spec_log: bool = True
    freqbase: float = 1e3              # Hz/div on the linear frequency axis
    db_div: float = 20.0
    db_ref: float = 20.0               # dB at the top of the spectrum screen
    spec_limit: float = -120.0         # minimum magnitude drawn
    db_unit: str = "dBV"
    calc_power: bool = False
    load: float = 50.0
    calc_thd: bool = True
    show_note: bool = False
    # display
    interp: int = 1                    # 0 dots, 1 linear, 2 step, 3 sinc
    phosphor: bool = False
    phosphor_depth: int = 8
    antialias: bool = True
    histogram: bool = False
    cursors: bool = False
    markers: list = _l(2.0, 8.0)       # divs
    zoom: bool = False
    zoom_height: int = 2
    avg: int = 1                       # frames averaged (trigger-aligned) to lower the noise
    envelope: bool = False             # decimation: False = Hi-Res (bin mean), True = min/max envelope
    # system
    interval: float = 0.025            # minimal time between frames (acquireInterval)
    ac_mod: bool = False               # board has the AC/DC hardware modification
    running: bool = True

    def vdiv(self, ch):
        if ch == MATH:
            return P.MATH_GAIN_STEPS[self.math_gain]
        return P.GAIN_STEPS[self.gain[ch]] * self.probe[ch]

    def visible(self, ch):
        return self.math_on if ch == MATH else self.ch_on[ch]

    def two_channels(self):
        return self.ch_on[1] or self.fft_on[1] or self.math_on or self.trig_src == 1

    def rolling(self):
        return self.trig_mode == "Roll" or self.timebase >= P.ROLL_TIMEBASE

    def math_unit_name(self):
        return self.math_unit if self.math_custom else dsp.MATH_MODES[dsp.MATH_NAMES[self.math_mode]][1]

    def signal_key(self):
        """Changes whenever the averaged traces / smoothed readouts would mix incompatible data."""
        return (tuple(self.gain), tuple(self.probe), tuple(self.dc), tuple(self.invert), tuple(self.ch_on),
                self.timebase, self.math_on, self.math_mode, self.math_custom, self.math_expr, self.xy,
                self.calfreq, self.trig_src, self.trig_pos, self.avg, self.ac_mod, self.running)


class Acquisition(QThread):
    frame = Signal(object)
    error = Signal(str)
    state = Signal(str)        # Trig'd / Auto / Esperando / Roll / Stop / Sin conexión
    opened = Signal(object)    # device info dict
    stopped = Signal()         # single shot finished
    cal_msg = Signal(str)

    def __init__(self, device, settings):
        super().__init__()
        self.device, self.settings = device, settings
        self.lock = threading.Lock()
        self._quit = False
        self._ready = threading.Event()
        self._ready.set()
        self._slope = 1
        self._roll_key = None
        self._state = ""
        self.off_corr, self.gain_corr = np.zeros((8, 2)), np.ones((8, 2))
        self.live_cal = False
        self._pending_cmds = []
        self._key = None
        self._avg, self._meas = [None] * 3, [{}, {}, {}]
        self.math_err = ""

    # ---- called from the UI thread ----
    def update(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self.settings, k, v)

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self.settings)

    def consumed(self):
        self._ready.set()

    def send_command(self, code, data):
        with self.lock:
            self._pending_cmds.append((code, bytes(data)))

    def stop(self):
        self._quit = True
        self._ready.set()
        self.wait(5000)

    def save_calibration(self):
        return calibration.save(self.device.name, self.device.serial or "unknown", self.off_corr, self.gain_corr)

    # ---- thread ----
    def _set_state(self, st):
        if st != self._state:
            self._state = st
            self.state.emit(st)

    def _open(self):
        self.device.open()
        info = {"name": self.device.name, "serial": self.device.serial, "fw": self.device.fw_version, "cal": "EEPROM"}
        if isinstance(self.device, Hantek6022):
            off, gain, replace, path = calibration.load(self.device.name, self.device.serial or "unknown")
            self.off_corr, self.gain_corr = off, gain
            if replace:
                self.device.calibration = P.Calibration.empty()
            info["cal"] = path
        self.opened.emit(info)

    def run(self):
        is_open = False
        while not self._quit:
            try:
                if not is_open:
                    self._open()
                    is_open = True
                with self.lock:
                    cmds, self._pending_cmds = self._pending_cmds, []
                for code, data in cmds:
                    self.device.command(code, data)
                s = self.snapshot()
                if not s.running:
                    self._set_state("Stop")
                    time.sleep(0.03)
                    continue
                if s.rolling():
                    self._roll(s)
                    continue
                t0 = time.monotonic()
                f = self.acquire(s)
                if f is None:
                    self._set_state("Esperando")
                    continue
                self._set_state("Trig'd" if f["triggered"] else "Auto")
                self._emit(f)
                if s.trig_mode == "Single" and f["triggered"]:
                    self.update(running=False)
                    self.stopped.emit()
                time.sleep(max(0.0, s.interval - (time.monotonic() - t0)))
            except ScopeError as e:
                self.error.emit(str(e))
                self._set_state("Sin conexión")
                self.device.close()
                is_open = False
                for _ in range(20):  # reconnection supervisor: retry every second
                    if self._quit:
                        break
                    time.sleep(0.05)
        self.device.close()

    def _emit(self, f, block=True):
        if block:
            while not self._ready.wait(0.05):
                if self._quit:
                    return
        elif not self._ready.is_set():
            return  # roll mode keeps streaming; this frame is simply not drawn
        self._ready.clear()
        self.frame.emit(f)

    def _configure(self, s, rate, channels):
        hw = tuple(P.hw_gain_id(g) for g in s.gain)
        dc = tuple(d or not s.ac_mod for d in s.dc)  # without the HW mod AC coupling is done in software
        self.device.configure(hw, rate, channels, s.calfreq, dc)
        return hw

    def _volts(self, s, raw, channels, rate, hw, net=P.SAMPLESIZE):
        out, clipped = [], []
        hs = rate.rate >= 30e6
        for ch in range(channels):
            g = hw[ch]
            if self.live_cal:
                self._calibrate(raw, ch, channels, g, rate.oversample, hs, net)
            v, c = dsp.to_volts(raw, ch, channels, g, self.device.calibration, rate.oversample, hs,
                                s.probe[ch], s.invert[ch], self.off_corr[g, ch], self.gain_corr[g, ch], net)
            if not s.dc[ch] and not s.ac_mod:
                v = v - v.mean()
            out.append(v)
            clipped.append(c)
        if channels == 1:
            out.append(np.zeros_like(out[0]))
            clipped.append(False)
        return out, clipped

    def _calibrate(self, raw, ch, channels, g, oversample, hs, net):
        """Live offset calibration, inputs shorted (convertRawDataToSamples liveCalibrationActive)."""
        x = dsp.channel_counts(raw, ch, channels, oversample, net)
        live = float(x.mean()) - self.device.calibration.offset(g, ch, hs)
        if int(x.max()) - int(x.min()) > 10 or abs(live) > 20:
            self.live_cal = False
            self.cal_msg.emit("Calibración cancelada: demasiado ruido u offset. ¿Entradas en corto?")
        else:
            self.off_corr[g, ch] = live

    def _math(self, s, volts, screen, rate):
        self.math_err = ""
        if not s.math_on:
            return None, ""
        if not s.math_custom:
            return dsp.math_channel(s.math_mode, volts[0], volts[1], s.trig_level, screen, s.invert[MATH])
        try:
            v = dsp.eval_pipeline(s.math_expr, volts[0], volts[1], rate)
        except ValueError as e:
            self.math_err = str(e)
            return None, s.math_unit
        return (-v if s.invert[MATH] else v), s.math_unit

    def acquire(self, s):
        """One triggered/auto frame, or None (Normal/Single waiting for a trigger)."""
        two = s.two_channels()
        channels = 2 if two else 1
        rate = P.pick_samplerate(s.timebase, two)
        hw = self._configure(s, rate, channels)
        raw = self.device.capture()
        volts, clipped = self._volts(s, raw, channels, rate, hw)
        n = len(volts[0])
        screen = max(2, min(int(round(s.timebase * P.DIVS_X * rate.rate)), n // 2))
        mathv, unit = self._math(s, volts, screen, rate.rate)
        volts.append(mathv)
        clipped.append(clipped[0] or clipped[1])
        pre = int(s.trig_pos * screen)
        tsrc = s.trig_src if volts[s.trig_src] is not None else 0  # MATH source with math off -> CH1
        src, level = volts[tsrc], s.trig_level[tsrc]
        slope = (1, -1, self._slope)[s.trig_slope]
        k = dsp.SMOOTH[s.trig_smooth]
        idx = dsp.find_trigger(src, level, slope, pre, screen - pre, k)
        if idx is None and s.trig_mode != "Auto":
            return None
        pulses = (0.0, 0.0)
        if idx is not None:
            pulses = dsp.pulse_widths(src, level, slope, idx, rate.rate)
            if s.trig_slope == 2:
                self._slope = -self._slope
        start = n - screen if idx is None else idx - pre  # untriggered: newest samples
        return self.build(s, volts, clipped, unit, rate.rate, start, screen, pre, idx is not None, pulses)

    def _roll(self, s):
        """Free running: stream blocks and shift the new samples in from the right."""
        two = s.two_channels()
        channels = 2 if two else 1
        net = P.SAMPLESIZE_ROLL
        rate = P.pick_samplerate(s.timebase, two, net)
        screen = max(2, min(int(round(s.timebase * P.DIVS_X * rate.rate)), net))
        key = (rate, channels, screen)
        if key != self._roll_key:
            self._roll_key, self._buf = key, np.full((2, screen), np.nan)
        hw = self._configure(s, rate, channels)
        os_ = rate.oversample
        skip = self.device.raw_count(net) - net * os_ * channels  # unstable start of every block
        per_s = rate.raw_rate * channels
        chunk = max(512, int(per_s / 20) // 512 * 512)  # ~20 screen updates per second
        pending = np.empty(0, np.uint8)
        self._set_state("Roll")
        for part in self.device.stream(net, chunk):
            if skip:
                d = min(skip, len(part))
                part, skip = part[d:], skip - d
            pending = np.concatenate((pending, part))
            usable = len(pending) // (channels * os_) * (channels * os_)
            if usable:
                block, pending = pending[:usable], pending[usable:]
                new, clipped = self._volts(s, block, channels, rate, hw, net=10 ** 9)
                m = min(len(new[0]), screen)
                self._buf = np.roll(self._buf, -m, axis=1)
                self._buf[0, -m:], self._buf[1, -m:] = new[0][-m:], new[1][-m:]
                filled = np.flatnonzero(np.isfinite(self._buf[0]))
                if len(filled) > 1:
                    first = int(filled[0])
                    volts = [self._buf[0, first:], self._buf[1, first:]]
                    mathv, unit = self._math(s, volts, screen, rate.rate)
                    volts.append(mathv)
                    clipped.append(clipped[0] or clipped[1])
                    f = self.build(s, volts, clipped, unit, rate.rate, 0, len(volts[0]), 0, False, (0.0, 0.0),
                                   x0=first)
                    self._emit(f, block=False)
            if self._quit or self.snapshot() != s:
                break

    def build(self, s, volts, clipped, unit, rate, start, screen, pre, triggered, pulses, x0=None):
        """Everything the UI needs, already decimated. x0 != None: roll mode (x from sample index)."""
        seg = [None if v is None else v[start:start + screen] for v in volts]
        if s.signal_key() != self._key:
            self._key, self._avg, self._meas = s.signal_key(), [None] * 3, [{}, {}, {}]
        averaged = s.avg > 1 and triggered and x0 is None
        if averaged:
            seg = [self._average(ch, v, s.avg) for ch, v in enumerate(seg)]
        if x0 is None:
            x = (np.arange(screen) - pre) / rate / s.timebase + s.trig_pos * P.DIVS_X
        else:
            x = (np.arange(screen) + x0) / rate / s.timebase
        f = {"rate": rate, "screen": screen, "pre": pre, "triggered": triggered, "roll": x0 is not None,
             "x": x, "seg": seg, "clipped": clipped, "unit": unit, "pulses": pulses,
             "disp": [None] * 3, "hist": [None] * 3, "meas": [{}] * 3, "spectra": [None] * 3, "xy": None,
             "math_err": self.math_err}
        for ch in range(3):
            v = seg[ch]
            if v is None or not s.visible(ch):
                continue
            y = v / s.vdiv(ch) + s.pos[ch]
            f["disp"][ch] = self._trace(s, x, y)
            if s.histogram:
                counts, edges = np.histogram(y, bins=128, range=(-4, 4))
                f["hist"][ch] = (counts / max(counts.max(), 1), (edges[:-1] + edges[1:]) / 2)
        if s.xy and seg[1] is not None:
            step = max(1, screen // 5000)  # plain stride: XY points are not ordered in x
            f["xy"] = (seg[0][::step] / s.vdiv(0) + s.pos[0] + 5, seg[1][::step] / s.vdiv(1) + s.pos[1])
        load = s.load if s.calc_power else 0.0
        for ch in range(3):
            v = seg[ch] if averaged else volts[ch]  # averaged frames are only aligned on the screen part
            if v is None or not (s.visible(ch) or s.fft_on[ch]):
                continue
            m = dsp.measure(v, rate, s.db_unit, load)
            if s.show_note:
                m["Note"] = dsp.note(m["Freq"])
            if ch == s.trig_src and pulses[0]:
                m["PW+"], m["PW-"] = float(pulses[0]), float(pulses[1])
            if (s.fft_on[ch] or s.calc_thd) and len(v) >= 16:
                fr, db, amp = dsp.spectrum(v, rate, s.window)
                if s.calc_thd:
                    m["THD"] = dsp.thd(amp)
                if s.fft_on[ch]:
                    if not s.spec_log:  # decimate only what the linear axis shows
                        keep = int(np.searchsorted(fr, P.DIVS_X * s.freqbase)) + 2
                        fr, db = fr[:keep], db[:keep]
                    fd, dd = dsp.decimate_spectrum(fr, db, s.spec_log)
                    f["spectra"][ch] = (np.log10(fd) if s.spec_log else fd, np.maximum(dd, s.spec_limit))
            f["meas"][ch] = self._smooth(ch, m)
        return f

    def _average(self, ch, v, n):
        """Running mean of the last ~n trigger-aligned frames (exponential once n frames are in)."""
        if v is None:
            return None
        acc = self._avg[ch]
        if acc is None or len(acc[0]) != len(v):
            acc = self._avg[ch] = [v.astype(float), 1]
        else:
            acc[1] = min(acc[1] + 1, n)
            acc[0] += (v - acc[0]) / acc[1]
        return acc[0].copy()

    def _smooth(self, ch, m):
        """Readouts: exponential smoothing so the digits stop dancing; reset when settings change."""
        prev = self._meas[ch]
        out = dict(m)
        for k, v in m.items():
            p = prev.get(k)
            if isinstance(v, float) and isinstance(p, float) and not (k == "Freq" and (v == 0 or p == 0)):
                out[k] = p + 0.25 * (v - p)
        if out.get("Freq"):
            out["Period"] = 1 / out["Freq"]
        self._meas[ch] = out
        return out

    @staticmethod
    def _trace(s, x, y):
        if s.interp == 3 and 2 < len(y) < 1000:  # sinc: only useful with few samples on screen
            k = int(np.ceil(2000 / len(y)))
            y = dsp.sinc_upsample(y, k)
            x = x[0] + np.arange(len(y)) * (x[1] - x[0]) / k
        elif s.interp == 2 and len(y) <= 2400:
            x, y = np.repeat(x, 2)[1:], np.repeat(y, 2)[:-1]
        if s.interp != 0:
            x, y = (dsp.peak_decimate if s.envelope else dsp.mean_decimate)(x, y)
        elif len(y) > 2400:
            step = len(y) // 2400 + 1
            x, y = x[::step], y[::step]
        return x, y
