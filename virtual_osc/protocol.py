"""Hantek 6022BE protocol constants, reverse engineered from OpenHantek6022.

Sources: openhantek/src/hantekdso/models/modelDSO6022.cpp, hantekprotocol/*, usb/*,
hantekdso/hantekdsocontrol.{h,cpp}. Everything here is pure data / pure functions.
"""
from dataclasses import dataclass
import numpy as np

# USB ids: (vid, pid) before firmware upload -> after (custom OpenHantek firmware re-enumerates)
IDS_NO_FW = [(0x04B4, 0x6022), (0x04B4, 0x2020)]  # 6022BE, Voltcraft DSO-2020 (same HW)
IDS_FW = [(0x04B5, 0x6022)]
FW_VERSION = 0x0210

EP_IN = 0x86
REQ_OUT, REQ_IN = 0x40, 0xC0  # vendor | device, host->dev / dev->host
TIMEOUT_MS = 500

# control codes (hantekprotocol/controlcode.h)
CTRL_INTERNAL = 0xA0  # FX2 RAM / CPUCS access (firmware upload)
CTRL_EEPROM = 0xA2
SET_GAIN_CH1 = 0xE0
SET_GAIN_CH2 = 0xE1
SET_SAMPLERATE = 0xE2
START_SAMPLING = 0xE3
SET_NUM_CHANNELS = 0xE4
SET_COUPLING = 0xE5  # needs AC/DC hardware mod on the 6022BE
SET_CALFREQ = 0xE6

# (V/div, hardware gain) — index is the "gain id" sent to the firmware
GAINS = [(0.02, 10), (0.05, 10), (0.1, 10), (0.2, 5), (0.5, 2), (1.0, 1), (2.0, 1), (5.0, 1)]
# ADC counts per volt for each gain id (front-end error already compensated by OpenHantek)
VOLTAGE_SCALE = [250, 250, 250, 126.25, 49.50, 24.75, 24.75, 24.75]
DIVS_X, DIVS_Y = 10, 8
# selectable V/div (scopesettings.h gainSteps): 10 V/div reuses the 5 V hardware range
GAIN_STEPS = [0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0]
MATH_GAIN_STEPS = [2e-2, 5e-2, 1e-1, 2e-1, 5e-1, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]
PROBES = [1, 2, 5, 10, 20, 50, 100, 1000]


def hw_gain_id(step):
    """Index into GAINS (hardware range) for a GAIN_STEPS index."""
    return min(step, len(GAINS) - 1)


@dataclass(frozen=True)
class SampleRate:
    rate: float      # effective rate after oversampling (S/s)
    hw_id: int       # id sent with SET_SAMPLERATE
    oversample: int  # raw samples averaged per output sample

    @property
    def raw_rate(self):
        return self.rate * self.oversample


# fixedSampleRates from modelDSO6022.cpp. 48 MS/s dropped: unusable (USB overrun).
SAMPLE_RATES = [SampleRate(*r) for r in [
    (100, 102, 200), (200, 104, 200), (500, 110, 200), (1e3, 120, 200), (2e3, 140, 200),
    (5e3, 1, 200), (10e3, 1, 100), (20e3, 2, 100), (50e3, 5, 100), (100e3, 10, 100),
    (200e3, 10, 50), (500e3, 10, 20), (1e6, 10, 10), (2e6, 10, 5), (5e6, 10, 2),
    (10e6, 10, 1), (12e6, 12, 1), (15e6, 15, 1), (24e6, 24, 1), (30e6, 30, 1),
]]
MAX_RATE_2CH = 15e6  # 24M/30M only work with a single channel

SAMPLESIZE = 20000   # samples per frame: two screens wide (pre + post trigger)
SAMPLESIZE_ROLL = 40 * 256  # samples per block in roll mode
ROLL_TIMEBASE = 0.2  # s/div from which acquisition always rolls (a triggered frame would take > 4 s)
SETTLE_BYTES = 4096  # unstable start of the stream, dropped

CALFREQ_STEPS = [32, 40, 50, 60, 80, 100, 120, 160, 200, 250, 300, 400, 440, 500, 600, 660, 800,
                 1000, 1200, 1600, 2000, 2500, 3000, 4000, 5000, 6000, 8000, 10e3, 12e3, 16e3,
                 20e3, 25e3, 30e3, 40e3, 50e3, 60e3, 80e3, 100e3]

TIMEBASES = [t * 10.0 ** e for e in range(-8, 1) for t in (1, 2, 5)] + [10.0]  # 10 ns .. 10 s/div


def calfreq_code(freq):
    """HantekDsoControl::setCalFreq encoding of the calibration output frequency."""
    if freq < 1000:
        return 100 + round(freq / 10)
    if freq <= 5500 and int(freq) % 1000:
        return 200 + round(freq / 100)
    return round(freq / 1000)


def pick_samplerate(timebase, two_channels, screen_samples=SAMPLESIZE // 2):
    """Fastest rate whose screen still fits in `screen_samples` (half of a triggered frame)."""
    limit = MAX_RATE_2CH if two_channels else SAMPLE_RATES[-1].rate
    ideal = screen_samples / (timebase * DIVS_X)
    ok = [r for r in SAMPLE_RATES if r.rate <= min(ideal, limit)]
    return ok[-1] if ok else SAMPLE_RATES[0]


def gross_sample_count(net, channels):
    """Samples per channel to request so the settle transient can be dropped (hantekdsocontrol.h)."""
    gross = ((net + 1024) // 1024 + 2) * 1024
    settle = (SETTLE_BYTES + channels - 1) // channels
    if gross < net + settle:
        gross = ((net + settle + 1023) // 1024) * 1024
    return gross


# --- EEPROM calibration (struct CalibrationValues, 80 bytes at EEPROM offset 8) ---
CALIB_LEN = 80


@dataclass
class Calibration:
    off_ls: np.ndarray   # [gain_id, channel] raw offset, low speed (< 30 MS/s)
    off_hs: np.ndarray   # high speed (30 MS/s)
    gain: np.ndarray
    fine_ls: np.ndarray
    fine_hs: np.ndarray

    @classmethod
    def parse(cls, data):
        a = np.frombuffer(bytes(data[:CALIB_LEN]).ljust(CALIB_LEN, b"\xff"), np.uint8).reshape(5, 8, 2)
        return cls(*a)

    @classmethod
    def empty(cls):
        return cls.parse(b"")

    def offset(self, gain_id, ch, high_speed=False):
        raw = (self.off_hs if high_speed else self.off_ls)[gain_id, ch]
        fine = (self.fine_hs if high_speed else self.fine_ls)[gain_id, ch]
        if raw in (0, 255) or fine in (0, 255):
            return 128.0  # binary offset ADC: 0x80 == 0 V
        return raw + (int(fine) - 0x80) / 250.0

    def gain_factor(self, gain_id, ch):
        g = self.gain[gain_id, ch]
        return 1.0 if g in (0, 255) else 1.0 + (int(g) - 0x80) / 500.0
