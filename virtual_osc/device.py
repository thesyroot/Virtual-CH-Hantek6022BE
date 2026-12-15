"""Scope back-ends: the real Hantek 6022BE over USB and a demo signal generator.

Both expose the same API: open(), close(), calibration, serial, fw_version, configure(...),
capture(net) -> raw bytes, stream(net, chunk) -> raw byte chunks, command(code, data).
Raw bytes are unsigned 8-bit ADC values, CH1/CH2 interleaved when two channels are active.
"""
import time
from importlib import resources

import numpy as np

from . import ezusb
from . import protocol as P


class ScopeError(RuntimeError):
    pass


class _Base:
    name = "?"
    serial = ""
    fw_version = 0

    def __init__(self):
        self.calibration = P.Calibration.empty()
        self._sent = {}

    def configure(self, gains, rate, channels, calfreq, dc=(True, True)):
        """gains: hardware gain ids. Sends only the settings that changed (avoids USB round trips)."""
        want = {
            P.SET_GAIN_CH1: bytes([P.GAINS[gains[0]][1], gains[0]]),
            P.SET_GAIN_CH2: bytes([P.GAINS[gains[1]][1], gains[1]]),
            P.SET_SAMPLERATE: bytes([rate.hw_id, P.SAMPLE_RATES.index(rate)]),
            P.SET_NUM_CHANNELS: bytes([channels]),
            P.SET_COUPLING: bytes([(0x01 if dc[0] else 0) | (0x10 if dc[1] else 0)]),
            P.SET_CALFREQ: bytes([P.calfreq_code(calfreq)]),
        }
        for code, data in want.items():
            if self._sent.get(code) != data:
                self._write(code, data)
                self._sent[code] = data
        self.gains, self.rate, self.channels, self.calfreq, self.dc = gains, rate, channels, calfreq, dc

    def command(self, code, data):
        """Low level vendor request (OpenHantek 'CC XX XX' command line). Forces a full resend later."""
        self._write(code, bytes(data))
        self._sent.clear()

    def raw_count(self, net=P.SAMPLESIZE):
        return P.gross_sample_count(net * self.rate.oversample, self.channels) * self.channels

    def capture(self, net=P.SAMPLESIZE):
        return np.concatenate(list(self.stream(net, self.raw_count(net))))


class Hantek6022(_Base):
    name = "DSO-6022BE"

    def __init__(self):
        super().__init__()
        self.dev = None

    @staticmethod
    def _usb():
        try:
            import usb.core
            import libusb_package
        except ImportError as e:
            raise ScopeError(f"falta la dependencia {e.name}") from e
        return usb.core, libusb_package.get_libusb1_backend()

    def _find(self, ids):
        core, backend = self._usb()
        for vid, pid in ids:
            dev = core.find(idVendor=vid, idProduct=pid, backend=backend)
            if dev is not None:
                return dev
        return None

    def open(self):
        self._sent.clear()
        dev = self._find(P.IDS_FW)
        if dev is None:
            raw = self._find(P.IDS_NO_FW)
            if raw is None:
                raise ScopeError("Hantek 6022BE no encontrado (¿conectado? ¿driver WinUSB instalado?)")
            hex_text = resources.files(__package__).joinpath("firmware/dso6022be-firmware.hex").read_text()
            try:
                ezusb.upload(raw, hex_text)
            except Exception as e:
                raise ScopeError(f"carga de firmware falló: {e}") from e
            for _ in range(60):  # re-enumeration takes ~1-3 s
                time.sleep(0.1)
                dev = self._find(P.IDS_FW)
                if dev is not None:
                    break
            else:
                raise ScopeError("el osciloscopio no reapareció tras cargar el firmware")
        try:
            try:
                dev.set_configuration()
            except Exception:
                pass  # already configured (WinUSB) — claiming happens on first transfer
            data = dev.ctrl_transfer(P.REQ_IN, P.CTRL_EEPROM, 8, 0, P.CALIB_LEN, P.TIMEOUT_MS)
            self.calibration = P.Calibration.parse(bytes(data))
            self.fw_version = dev.bcdDevice
            try:
                import usb.util
                self.serial = usb.util.get_string(dev, dev.iSerialNumber) or ""
            except Exception:
                self.serial = ""  # some clones have no serial string; calibration file name falls back
        except Exception as e:
            raise ScopeError(f"no se pudo abrir el dispositivo: {e}") from e
        self.dev = dev
        return self

    def close(self):
        if self.dev is not None:
            try:
                import usb.util
                usb.util.dispose_resources(self.dev)
            except Exception:
                pass  # device already gone
            self.dev = None

    def _write(self, code, data):
        try:
            self.dev.ctrl_transfer(P.REQ_OUT, code, 0, 0, data, P.TIMEOUT_MS)
        except Exception as e:
            raise ScopeError(f"comando USB 0x{code:02X} falló: {e}") from e

    def stream(self, net, chunk):
        """Start one acquisition and yield it in chunks (multiples of 512 bytes)."""
        size = self.raw_count(net)
        per_s = self.rate.raw_rate * self.channels
        self._write(P.START_SAMPLING, b"\x01")
        done = 0
        while done < size:
            n = min(chunk, size - done)
            try:
                data = self.dev.read(P.EP_IN, n, int(1000 + 2000 * n / per_s))
            except Exception as e:
                raise ScopeError(f"lectura USB falló: {e}") from e
            done += len(data)
            yield np.frombuffer(bytes(data), np.uint8)


class DemoDevice(_Base):
    """Synthetic signals: CH1 = 1 kHz sine 3 Vpp + 3rd harmonic, CH2 = calibration square 0..2 V."""
    name = "DEMO"
    serial = "DEMO"

    def __init__(self):
        super().__init__()
        self._rng = np.random.default_rng()
        self._t0 = 0

    def open(self):
        return self

    def close(self):
        pass

    def _write(self, code, data):
        pass

    def _synth(self, n):
        t = (np.arange(n) + self._t0) / self.rate.raw_rate
        self._t0 += n  # continuous signal across captures (roll mode needs it)
        ch1 = 1.5 * np.sin(2 * np.pi * 1e3 * t) + 0.2 * np.sin(2 * np.pi * 3e3 * t)
        ch2 = np.where((t * self.calfreq) % 1 < 0.5, 2.0, 0.0)
        out = []
        for ch, v in enumerate((ch1, ch2)[: self.channels]):
            if not self.dc[ch]:
                v = v - v.mean()
            counts = 128 + v * P.VOLTAGE_SCALE[self.gains[ch]] + self._rng.normal(0, 0.6, n)
            out.append(np.clip(np.round(counts), 0, 255).astype(np.uint8))
        return np.column_stack(out).ravel()

    def stream(self, net, chunk):
        data = self._synth(self.raw_count(net) // self.channels)
        per_s = self.rate.raw_rate * self.channels
        for i in range(0, len(data), chunk):
            part = data[i:i + chunk]
            time.sleep(min(len(part) / per_s, 2.0))  # behave like the real acquisition time
            yield part
