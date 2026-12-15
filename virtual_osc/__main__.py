"""python -m virtual_osc [--demo] [--probe] [--selftest PNG]"""
import argparse
import sys


def probe():
    """No UI: firmware, EEPROM calibration and one frame from the real scope."""
    from . import dsp, protocol as P
    from .device import Hantek6022, ScopeError
    dev = Hantek6022()
    try:
        dev.open()
        print("dispositivo abierto, calibración EEPROM offsets CH1:", dev.calibration.off_ls[:, 0].tolist())
        rate = P.pick_samplerate(1e-3, True)
        dev.configure((5, 5), rate, 2, 1000)
        raw = dev.capture()
        for ch in range(2):
            v, clip = dsp.to_volts(raw, ch, 2, 5, dev.calibration, rate.oversample)
            m = dsp.measure(v, rate.rate)
            print(f"CH{ch + 1}: Vpp={m['Vpp']:.3f} V  DC={m['DC']:.3f} V  f={m['Freq']:.1f} Hz  clip={clip}")
    except ScopeError as e:
        print("ERROR:", e)
        return 1
    finally:
        dev.close()
    return 0


def selftest(app, w, base):
    """Scripted walk through every feature: one screenshot per step, fps and UI-latency per step."""
    import time
    from PySide6.QtCore import QTimer
    t = w.top_toggles
    steps = [
        ("base", lambda: None),
        ("fft", lambda: t["fft"].setChecked(True)),
        ("math", lambda: w.set(math_on=True, math_mode=1, fft_on=[True, True, True])),
        ("ch2_off", lambda: w.set_item("ch_on", 1, False)),
        ("ch2_on_xy", lambda: (w.set_item("ch_on", 1, True), t["xy"].setChecked(True))),
        ("cursor_zoom_hist", lambda: (t["xy"].setChecked(False), t["cursor"].setChecked(True),
                                      t["zoom"].setChecked(True), t["hist"].setChecked(True))),
        ("phosphor_sinc", lambda: w.set(phosphor=True, interp=3, timebase=2e-6, zoom=False, histogram=False)),
        ("roll", lambda: w.set(phosphor=False, interp=1, timebase=0.2, fft_on=[False] * 3, math_on=False)),
        ("math_tab_expr", lambda: (w.set(timebase=1e-3, trig_mode="Auto", cursors=False, math_on=True,
                                         math_custom=True, math_expr="ch1 - ch2\nlowpass(x, 3e3)\nenv(x)"),
                                   w.tabs.set(2), w.stack.setCurrentIndex(2))),
        ("math_error", lambda: w.set(math_expr="ch1 +")),
        ("avg_hires", lambda: (w.set(avg=16, math_custom=False, math_on=False), w.tabs.set(1),
                               w.stack.setCurrentIndex(1))),
        ("analysis", lambda: (w.set(fft_on=[True, False, False]), w.tabs.set(3), w.stack.setCurrentIndex(3))),
    ]
    stats, state = [], {"i": -1, "frames": 0, "lag": 0.0, "t": 0.0}

    def tick():  # event-loop latency probe: a 10 ms timer that should fire every ~10 ms
        now = time.perf_counter()
        if state["t"]:
            state["lag"] = max(state["lag"], now - state["t"] - 0.010)
        state["t"] = now

    probe = QTimer()
    probe.timeout.connect(tick)
    probe.start(10)

    def step():
        i = state["i"]
        if i >= 0:
            n = w.frames - state["frames"]
            stats.append((steps[i][0], n / 1.8, state["lag"] * 1000))
            w.grab().save(f"{base}_{i}_{steps[i][0]}.png")
        if i + 1 == len(steps):
            for name, fps, lag in stats:
                print(f"{name:18s} {fps:6.1f} fps   max UI lag {lag:6.1f} ms")
            app.exit(0 if all(fps > 0 for _, fps, _ in stats) else 1)
            return
        state["i"] = i + 1
        steps[i + 1][1]()
        state["frames"], state["lag"], state["t"] = w.frames, 0.0, 0.0
        QTimer.singleShot(1800, step)

    w._selftest_timer = probe
    QTimer.singleShot(1500, step)


def main():
    ap = argparse.ArgumentParser(prog="virtual_osc")
    ap.add_argument("--demo", action="store_true", help="generador de señales sin hardware")
    ap.add_argument("--probe", action="store_true", help="prueba el hardware sin interfaz")
    ap.add_argument("--selftest", metavar="PNG", help="abre, captura frames, guarda captura y sale")
    a = ap.parse_args()
    if a.probe:
        return probe()

    import pyqtgraph as pg
    from PySide6.QtWidgets import QApplication
    from .device import DemoDevice, Hantek6022
    from .ui import MainWindow, stylesheet

    pg.setConfigOptions(antialias=True)
    app = QApplication(sys.argv)
    app.setStyleSheet(stylesheet())
    w = MainWindow(DemoDevice() if a.demo else Hantek6022())
    w.resize(1280, 800)
    w.show()
    app.aboutToQuit.connect(w.close)  # closeEvent stops the capture thread and saves settings
    if a.selftest:
        w.persist = False  # don't overwrite the user's saved settings
        selftest(app, w, a.selftest)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
