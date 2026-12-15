"""Persistent offset/gain corrections, file-compatible with OpenHantek6022:
%APPDATA%/OpenHantek/DSO-6022BE_<serial>_calibration.ini  (keys offset/ch0/20mV, gain/ch1/5000mV, ...)."""
import numpy as np
from PySide6.QtCore import QSettings

from . import protocol as P

_KEYS = [f"{int(round(v * 1000))}mV" for v, _ in P.GAINS]


def _settings(model, serial):
    return QSettings(QSettings.IniFormat, QSettings.UserScope, "OpenHantek", f"{model}_{serial}_calibration")


def load(model, serial):
    """-> (offset_corr[8,2] in ADC counts, gain_corr[8,2], replace_eeprom, path)"""
    off, gain = np.zeros((8, 2)), np.ones((8, 2))
    q = _settings(model, serial)
    for ch in range(2):
        for i, k in enumerate(_KEYS):
            off[i, ch] = float(q.value(f"offset/ch{ch}/{k}", 0.0))
            gain[i, ch] = float(q.value(f"gain/ch{ch}/{k}", 1.0))
    replace = str(q.value("eeprom/replace_eeprom", "false")).lower() == "true"
    return off, gain, replace, q.fileName()


def save(model, serial, off, gain):
    q = _settings(model, serial)
    for ch in range(2):
        for i, k in enumerate(_KEYS):
            q.setValue(f"offset/ch{ch}/{k}", float(off[i, ch]))
            q.setValue(f"gain/ch{ch}/{k}", float(gain[i, ch]))
    q.sync()
    return q.fileName()
