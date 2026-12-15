from importlib import resources

import numpy as np
import pytest

from virtual_osc import dsp, ezusb
from virtual_osc import protocol as P
from virtual_osc.capture import Acquisition, Settings
from virtual_osc.device import DemoDevice

FW = resources.files("virtual_osc").joinpath("firmware/dso6022be-firmware.hex").read_text()


# ---------- protocol ----------
@pytest.mark.parametrize("f,code", [(50, 105), (100, 110), (500, 150), (1000, 1), (1200, 212),
                                    (2500, 225), (10e3, 10), (100e3, 100)])
def test_calfreq_code_matches_openhantek(f, code):
    assert P.calfreq_code(f) == code


def test_gross_count_drops_settle_bytes():
    for net in (20000, 200000, 2000000):
        for ch in (1, 2):
            g = P.gross_sample_count(net, ch)
            assert g % 1024 == 0 and g - net >= P.SETTLE_BYTES // ch


def test_pick_samplerate_respects_screen_and_channel_limits():
    assert P.pick_samplerate(1e-3, True).rate == 1e6        # 10 ms screen, 10000 samples
    assert P.pick_samplerate(1e-7, True).rate == 15e6       # 2ch max
    assert P.pick_samplerate(1e-7, False).rate == 30e6      # 1ch max
    assert P.pick_samplerate(10, True).rate == 100          # slowest available


def test_calibration_parse_and_defaults():
    c = P.Calibration.empty()
    assert c.offset(0, 0) == 128.0 and c.gain_factor(0, 0) == 1.0
    raw = bytearray([0xFF] * 80)
    raw[0:2] = [120, 130]          # off_ls gain0 ch0/ch1
    raw[32:34] = [0x80 + 50, 0x80]  # gain gain0
    raw[48:50] = [0x80 + 25, 0x80]  # fine_ls gain0
    c = P.Calibration.parse(raw)
    assert c.offset(0, 0) == pytest.approx(120.1)
    assert c.offset(0, 1) == pytest.approx(130.0)
    assert c.gain_factor(0, 0) == pytest.approx(1.1)


# ---------- firmware ----------
def test_parse_real_firmware():
    recs = ezusb.parse_hex(FW)
    assert recs[0][0] == 0 and sum(len(d) for _, d in recs) > 3000


def test_parse_hex_rejects_bad_checksum():
    with pytest.raises(ValueError):
        ezusb.parse_hex(":0100000000FE\n")


def test_upload_halts_writes_and_runs():
    class Fake:
        calls = []

        def ctrl_transfer(self, t, req, val, idx, data, timeout):
            self.calls.append((req, val, bytes(data)))

    dev = Fake()
    ezusb.upload(dev, FW)
    assert dev.calls[0] == (0xA0, 0xE600, b"\x01") and dev.calls[-1] == (0xA0, 0xE600, b"\x00")
    assert all(len(d) <= 64 for _, _, d in dev.calls)


# ---------- dsp ----------
def test_to_volts_applies_scale_offset_and_oversampling():
    raw = np.full(4000 * 2, 128, np.uint8)
    raw[0::2] = 128 + 25  # CH1 at gain id 5 (24.75 counts/V) ~ +1.01 V
    v, clip = dsp.to_volts(raw, 0, 2, 5, P.Calibration.empty(), oversample=4)
    assert len(v) == 1000 and not clip
    assert v.mean() == pytest.approx(25 / 24.75)
    v2, _ = dsp.to_volts(raw, 1, 2, 5, P.Calibration.empty(), 4, probe=10, invert=True)
    assert np.allclose(v2, 0)


def test_trigger_finds_rising_and_falling_edges():
    v = np.r_[np.zeros(100), np.ones(100), np.zeros(100)]
    assert dsp.find_trigger(v, 0.5, 1, 10, 10) == 100
    assert dsp.find_trigger(v, 0.5, -1, 10, 10) == 200
    assert dsp.find_trigger(v, 0.5, 1, 150, 10) is None  # not enough pre-trigger room
    assert dsp.find_trigger(np.zeros(50), 0.5, 1, 0, 0) is None


def test_trigger_smoothing_rejects_glitches():
    v = np.zeros(1000)
    v[300:303] = 1.0          # 3-sample glitch
    v[600:] = 1.0             # real edge
    assert dsp.find_trigger(v, 0.5, 1, 0, 0, smooth=1) == 300
    assert dsp.find_trigger(v, 0.5, 1, 0, 0, smooth=20) == 600


def test_pulse_widths_after_trigger():
    rate = 1e6
    v = np.tile(np.r_[np.zeros(70), np.ones(30)], 5)
    i = dsp.find_trigger(v, 0.5, 1, 0, 0)
    assert dsp.pulse_widths(v, 0.5, 1, i, rate) == pytest.approx((30e-6, 70e-6))


def test_measure_square_and_sine():
    rate = 1e6
    t = np.arange(20000) / rate
    sq = np.where((t * 1000) % 1 < 0.25, 2.0, 0.0)
    m = dsp.measure(sq, rate)
    assert m["Freq"] == pytest.approx(1000, rel=1e-3)
    assert m["Duty"] == pytest.approx(0.25, abs=0.01)
    assert m["Vpp"] == 2.0
    s = dsp.measure(np.sin(2 * np.pi * 1234 * t), rate)
    assert s["Freq"] == pytest.approx(1234, rel=1e-3)
    assert s["RMS"] == pytest.approx(1 / np.sqrt(2), rel=1e-2)
    assert dsp.measure(np.zeros(100), rate)["Freq"] == 0
    assert dsp.measure(np.ones(10), rate, "dBu")["dB"] == pytest.approx(20 * np.log10(1 / 0.7746))
    assert dsp.measure(np.full(10, 5.0), rate, load=50)["Power"] == pytest.approx(0.5)


def test_frequency_of_complex_waveforms():
    rate = 1e6
    t = np.arange(20000) / rate
    sine = 1.5 * np.sin(2 * np.pi * 1e3 * t)
    square = np.where((t * 1e3) % 1 < 0.5, 2.0, 0.0)
    assert dsp.measure(sine - square, rate)["Freq"] == pytest.approx(1000, rel=1e-3)  # crosses mid 3x/period
    assert dsp.frequency(np.sin(2 * np.pi * 123.4e3 * t), rate) == pytest.approx(123.4e3, rel=1e-3)
    assert dsp.frequency(np.random.default_rng(0).normal(0, 1, 20000), rate) == 0.0


def test_note_names():
    assert dsp.note(440) == "A4"
    assert dsp.note(261.63) == "C4"
    assert dsp.note(446) == "A4 +23"
    assert dsp.note(5) == ""


def test_spectrum_peak_and_thd():
    rate, n = 1e6, 20000
    t = np.arange(n) / rate
    pure = np.sin(2 * np.pi * 10e3 * t)
    f, db, amp = dsp.spectrum(pure, rate, "Flat top")
    assert f[np.argmax(db)] == pytest.approx(10e3, abs=rate / n)
    assert amp.max() == pytest.approx(1.0, rel=0.01)
    assert dsp.thd(dsp.spectrum(pure, rate, "Hann")[2]) < 0.01
    dist = pure + 0.1 * np.sin(2 * np.pi * 30e3 * t)
    assert dsp.thd(dsp.spectrum(dist, rate, "Hann")[2]) == pytest.approx(0.1, rel=0.05)


def test_all_windows_and_math_modes_run():
    v = np.linspace(-1, 1, 256)
    assert len(dsp.WINDOWS) == 15  # every OpenHantek window function
    for name in dsp.WINDOWS:
        w = dsp.WINDOWS[name](256)
        assert w.shape == (256,) and w.max() <= 1.0 + 1e-9 and w.sum() > 0, name
    assert len(dsp.MATH_NAMES) == 30  # every OpenHantek math mode
    for i in range(len(dsp.MATH_NAMES)):
        out, unit = dsp.math_channel(i, v, -v, [0.0, 0.0, 0.0], 128)
        assert out.shape == v.shape and np.isfinite(out).all(), dsp.MATH_NAMES[i]


def test_math_logic_lowpass_and_invert():
    a = np.array([-1.0, 1.0, 1.0, -1.0])
    b = np.array([-1.0, -1.0, 1.0, 1.0])
    idx = dsp.MATH_NAMES.index
    assert dsp.math_channel(idx("CH1 & CH2"), a, b, [0, 0, 0], 4)[0].tolist() == [0, 0, 1, 0]
    assert dsp.math_channel(idx("CH1 ^ CH2"), a, b, [0, 0, 0], 4)[0].tolist() == [0, 1, 0, 1]
    assert dsp.math_channel(idx("CH1 + CH2"), a, b, [0, 0, 0], 4, invert=True)[0].tolist() == [2, 0, -2, 0]
    noisy = np.sin(np.linspace(0, 20, 4000)) + np.random.default_rng(0).normal(0, 0.3, 4000)
    lp, _ = dsp.math_channel(idx("CH1 LP100"), noisy, noisy, [0, 0, 0], 2000)
    assert lp.std() < noisy.std() and np.diff(lp).std() < np.diff(noisy).std() / 10


def test_display_decimation_keeps_peaks():
    x = np.arange(100000.0)
    y = np.zeros(100000)
    y[54321] = 5.0
    xs, ys = dsp.peak_decimate(x, y, 4000)
    assert len(ys) <= 4000 and ys.max() == 5.0
    f = np.linspace(0, 5e5, 10001)
    db = np.full(10001, -100.0)
    db[1234] = -3.0
    fd, dd = dsp.decimate_spectrum(f, db, log=True)
    assert len(fd) <= 1200 and dd.max() == -3.0


def test_sinc_upsample_is_band_limited_interpolation():
    n = 64
    v = np.sin(2 * np.pi * 3 * np.arange(n) / n)
    up = dsp.sinc_upsample(v, 8)
    assert len(up) == n * 8
    assert np.allclose(up, np.sin(2 * np.pi * 3 * np.arange(n * 8) / (n * 8)), atol=1e-9)


# ---------- acquisition with the demo device ----------
def _acq(**kw):
    s = Settings(**kw)
    return s, Acquisition(DemoDevice().open(), s)


def test_acquire_demo_frame_is_triggered_and_measured():
    s, acq = _acq(fft_on=[True, True, True], math_on=True, math_mode=1)
    f = acq.acquire(s)
    assert f["triggered"] and f["screen"] == 10000
    assert abs(f["seg"][0][f["pre"]] - s.trig_level[0]) < 0.2   # trace crosses the level at the trigger point
    assert f["meas"][0]["Freq"] == pytest.approx(1000, rel=0.01)
    assert f["meas"][1]["Freq"] == pytest.approx(1000, rel=0.01)  # calibration square
    assert all(sp is not None for sp in f["spectra"]) and "THD" in f["meas"][0]
    assert all(len(d[0]) <= 2400 for d in f["disp"])             # UI never gets more than it can draw
    assert f["pulses"][0] == pytest.approx(0.5e-3, rel=0.05)


def test_normal_mode_without_trigger_returns_none():
    s, acq = _acq(trig_mode="Normal", trig_level=[10.0, 0.0, 0.0])
    assert acq.acquire(s) is None


def test_both_slopes_alternate():
    s, acq = _acq(trig_slope=2)
    acq.acquire(s)
    first = acq._slope
    acq.acquire(s)
    assert acq._slope == -first


def test_xy_and_software_ac_coupling():
    s, acq = _acq(xy=True, dc=[True, False])
    f = acq.acquire(s)
    assert f["xy"] is not None and len(f["xy"][0]) == len(f["xy"][1])
    assert abs(f["meas"][1]["DC"]) < 0.05  # 0..2 V square, AC coupled -> no DC


def test_roll_mode_streams_frames():
    s, acq = _acq(trig_mode="Roll", timebase=0.01)
    got = []
    acq._emit = lambda f, block=True: got.append(f)
    acq.snapshot = lambda: s
    acq._roll(s)
    assert len(got) >= 2 and got[-1]["roll"]  # one block arrives in several chunks
    assert len(got[-1]["seg"][0]) >= len(got[0]["seg"][0])  # buffer fills up


def test_live_calibration_learns_offset():
    s, acq = _acq()
    acq.live_cal = True
    acq.device._synth = lambda n: np.full(n * acq.device.channels, 131, np.uint8)  # shorted input, +3 counts
    acq.acquire(s)
    assert acq.off_corr[5, 0] == pytest.approx(3.0)
    f = acq.acquire(s)
    assert abs(f["meas"][0]["DC"]) < 1e-9  # corrected to zero


def test_calibration_ini_roundtrip(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from virtual_osc import calibration
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path))
    off = np.arange(16, dtype=float).reshape(8, 2)
    path = calibration.save("DSO-6022BE", "TEST", off, np.ones((8, 2)) * 1.01)
    assert path.endswith("DSO-6022BE_TEST_calibration.ini")
    o, g, replace, _ = calibration.load("DSO-6022BE", "TEST")
    assert np.allclose(o, off) and np.allclose(g, 1.01) and not replace


def test_hires_decimation_lowers_noise_and_keeps_shape():
    rng = np.random.default_rng(1)
    x = np.arange(20000.0)
    clean = np.sin(2 * np.pi * x / 2000)
    xd, yd = dsp.mean_decimate(x, clean + rng.normal(0, 0.1, x.size))
    assert len(yd) <= 2400
    assert np.std(yd - np.sin(2 * np.pi * xd / 2000)) < 0.05   # ~0.1/sqrt(9)


def test_math_pipeline_chains_lines_and_reports_errors():
    fs = 1e6
    t = np.arange(20000) / fs
    a, b = np.sin(2 * np.pi * 1e3 * t) + 0.3 * np.sin(2 * np.pi * 1e5 * t), np.zeros(20000)
    y = dsp.eval_pipeline("ch1 - ch2\nlowpass(x, 5e3)", a, b, fs)
    # 100 kHz removed, 1 kHz intact; residual is FFT leakage, below 1 LSB of the 8-bit ADC (0.4 %)
    assert np.abs(y - np.sin(2 * np.pi * 1e3 * t))[200:-200].max() < 4e-3
    assert dsp.eval_pipeline("k = 3  # constant\nch1 * k\nx / k", a, b, fs) == pytest.approx(a)
    assert dsp.eval_pipeline("np.mean(ch1)", a, b, fs).shape == a.shape      # scalars broadcast
    for bad, msg in (("ch1 +", "sintaxis"), ("foo(x)", "NameError"), ("ch1[:10]", "forma"),
                     ("__import__('os')", "NameError"), ("", "vacía")):
        with pytest.raises(ValueError, match=msg):
            dsp.eval_pipeline(bad, a, b, fs)


def test_custom_math_and_error_reach_the_frame():
    s, acq = _acq(math_on=True, math_custom=True, math_expr="ch1 + ch2")
    f = acq.acquire(s)
    assert f["math_err"] == "" and np.allclose(f["seg"][2], f["seg"][0] + f["seg"][1])
    s, acq = _acq(math_on=True, math_custom=True, math_expr="ch1 +")
    f = acq.acquire(s)
    assert f["seg"][2] is None and "línea 1" in f["math_err"]


def test_frame_averaging_and_readout_smoothing_reduce_noise():
    s, acq = _acq(ch_on=[False, True], trig_src=1, trig_level=[0.0, 1.0, 0.0])
    single = [acq.acquire(s)["seg"][1] for _ in range(2)]
    s2, acq2 = _acq(ch_on=[False, True], trig_src=1, trig_level=[0.0, 1.0, 0.0], avg=16)
    for _ in range(16):
        f = acq2.acquire(s2)
    flat = slice(100, 400)  # a flat top of the calibration square right after the trigger
    assert np.std(f["seg"][1][f["pre"]:][flat]) < 0.5 * np.std(single[0][f["pre"]:][flat])
    vpp = [acq2.acquire(s2)["meas"][1]["Vpp"] for _ in range(5)]
    assert np.ptp(vpp) < 0.02


# ---------- packaging ----------
def test_portable_exe_keeps_settings_beside_itself(tmp_path, monkeypatch):
    import sys
    from virtual_osc import ui
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "VirtualOsc-Portable.exe"))
    st = ui.store()
    st.setValue("settings", "{}")
    st.sync()
    assert (tmp_path / "VirtualOsc.ini").exists()
