"""Main window: scope screen (+ zoom, histogram, spectrum), readouts and a tabbed control panel.
No scrollbars anywhere: every tab fits the panel height."""
import csv
import json
import os
import sys
import tempfile
import time
from dataclasses import asdict, fields

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence, QPageLayout, QPainter, QPdfWriter, QShortcut
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QMenu, QPlainTextEdit, QPushButton, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from . import dsp
from . import protocol as P
from .capture import MATH, MODES, Acquisition, Settings
from .device import DemoDevice, Hantek6022
from .icons import app_icon, icon, pixmap
from .widgets import (BLACK, CH_COLORS, CREAM, DIM, GRAY, MONO, ORANGE, RED, Knob, Segmented, Switch, knobs,
                      label, quiet, row, si, tool)


def store():
    """Settings storage. The portable exe (name ends in 'Portable') keeps an .ini beside itself, not the registry."""
    exe = sys.executable
    if getattr(sys, "frozen", False) and os.path.splitext(os.path.basename(exe))[0].lower().endswith("portable"):
        return QSettings(os.path.join(os.path.dirname(exe), "VirtualOsc.ini"), QSettings.IniFormat)
    return QSettings("VirtualOsc", "VirtualOsc")


NAMES = ["CH1", "CH2", "MATH"]
INTERP = ["Puntos", "Lineal", "Escalón", "Sinc"]
AVERAGES = [1, 2, 4, 8, 16, 32, 64, 128]
# MATH tab: each chip appends one pipeline step (x = result of the previous line)
CHIPS = [("ch1 − ch2", "ch1 - ch2"), ("ch1 × ch2", "ch1 * ch2"), ("ch1 + ch2", "ch1 + ch2"),
         ("pasa-bajos", "lowpass(x, 1e3)"), ("pasa-altos", "highpass(x, 100)"), ("pasa-banda", "bandpass(x, 100, 1e3)"),
         ("notch 50 Hz", "notch(x, 50)"), ("suavizar", "smooth(x, 9)"), ("mediana", "median(x, 5)"),
         ("derivada", "deriv(x)"), ("integral", "integ(x)"), ("envolvente", "env(x)"),
         ("RMS móvil", "rms(x, 100)"), ("|x|", "abs(x)"), ("x²", "x ** 2")]
MEAS_ORDER = ["Vpp", "RMS", "DC", "AC", "Frec", "Periodo", "Duty", "dB", "+Ancho", "−Ancho", "THD", "Potencia", "Nota"]


def qss(chevron):
    return f"""
    * {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 12px; color: {CREAM}; }}
    QMainWindow, QWidget {{ background: {BLACK}; }}
    QFrame#topbar {{ border: none; border-bottom: 1px solid {GRAY}; }}
    QFrame#panel {{ border: none; border-left: 1px solid {GRAY}; }}
    QFrame#readout {{ border: none; border-top: 1px solid {GRAY}; }}
    QLabel[role="section"] {{ color: {DIM}; font-size: 11px; padding-top: 10px; }}
    QLabel[role="key"] {{ color: {DIM}; }}
    QLabel[role="value"] {{ font-family: {MONO}; }}
    QLabel[role="knob"] {{ color: {DIM}; font-size: 11px; }}
    QLabel#mathmsg {{ color: {DIM}; font-family: {MONO}; font-size: 11px; }}
    QLabel#mathmsg[err="true"] {{ color: {RED}; }}
    QPlainTextEdit {{ background: transparent; border: 1px solid {GRAY}; border-radius: 6px; padding: 4px;
        font-family: {MONO}; font-size: 12px; selection-background-color: {GRAY}; }}
    QPlainTextEdit:focus {{ border-color: {ORANGE}; }}
    QPushButton#chip {{ border-radius: 11px; padding: 3px 6px; font-size: 11px; }}
    QPushButton#chip:hover {{ border-color: {ORANGE}; color: {ORANGE}; }}
    QLabel[role="info"] {{ color: {DIM}; font-family: {MONO}; font-size: 11px; }}
    QLabel#brand {{ font-size: 13px; font-weight: 600; }}
    QLabel#status {{ color: {DIM}; font-family: {MONO}; }}
    QLabel#note {{ color: {RED}; font-family: {MONO}; }}
    QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 5px; }}
    QToolButton:hover {{ background: {GRAY}; }}
    QToolButton:checked {{ color: {ORANGE}; }}
    QToolButton::menu-indicator {{ image: none; }}
    #seg {{ border: 1px solid {GRAY}; border-radius: 6px; }}
    #seg QToolButton {{ border-radius: 5px; padding: 3px 0; }}
    #seg QToolButton:checked {{ background: {GRAY}; color: {ORANGE}; }}
    QToolButton[chan="true"] {{ font-weight: 600; padding: 3px 6px; color: {DIM}; }}
    QPushButton {{ background: transparent; border: 1px solid {GRAY}; border-radius: 6px; padding: 5px 10px; }}
    QPushButton:hover {{ border-color: {DIM}; }}
    QPushButton:checked {{ border-color: {ORANGE}; color: {ORANGE}; }}
    QLineEdit {{ background: transparent; border: 1px solid {GRAY}; border-radius: 6px; padding: 4px 8px;
        font-family: {MONO}; selection-background-color: {GRAY}; }}
    QLineEdit:focus {{ border-color: {ORANGE}; }}
    QComboBox {{ background: transparent; border: 1px solid {GRAY}; border-radius: 6px; padding: 3px 8px; }}
    QComboBox:hover {{ border-color: {DIM}; }}
    QComboBox::drop-down {{ border: none; width: 18px; }}
    QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{ background: {BLACK}; border: 1px solid {GRAY}; outline: 0;
        selection-background-color: {GRAY}; selection-color: {ORANGE}; }}
    QMenu {{ background: {BLACK}; border: 1px solid {GRAY}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {GRAY}; color: {ORANGE}; }}
    QScrollBar {{ width: 0; height: 0; }}
    QToolTip {{ background: {BLACK}; color: {CREAM}; border: 1px solid {GRAY}; }}
    """


def stylesheet():
    path = os.path.join(tempfile.gettempdir(), "virtualosc_chevron.png")
    pixmap("chevron", CREAM, 12).save(path)
    return qss(path.replace("\\", "/"))


def _pen(color, alpha=1.0, width=1.0, style=Qt.SolidLine):
    # width > 1 with antialiasing makes Qt render ~30x slower (133 ms vs 4 ms per frame, measured)
    c = QColor(color)
    c.setAlphaF(alpha)
    return pg.mkPen(c, width=width, style=style)


def _plot():
    p = pg.PlotWidget(background=BLACK)
    p.setMenuEnabled(False)
    p.hideButtons()
    p.setMouseEnabled(False, False)
    p.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    p.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    p.setFrameShape(QFrame.NoFrame)
    return p


def _graticule(p):
    dots = pg.mkPen(GRAY, width=1, style=Qt.DotLine)
    xs, ys = [], []
    for i in range(11):
        xs += [i, i]; ys += [-4, 4]
    for j in range(-4, 5):
        xs += [0, 10]; ys += [j, j]
    p.addItem(pg.PlotDataItem(xs, ys, connect="pairs", pen=dots))
    t = np.arange(0, 10.01, 0.2)
    tt = np.arange(-4, 4.01, 0.2)
    p.addItem(pg.PlotDataItem(np.r_[np.repeat(t, 2), np.tile([4.93, 5.07], len(tt)), 0, 10, 5, 5],
                              np.r_[np.tile([-0.07, 0.07], len(t)), np.repeat(tt, 2), 0, 0, -4, 4],
                              connect="pairs", pen=pg.mkPen(GRAY)))


class MainWindow(QMainWindow):
    def __init__(self, device):
        super().__init__()
        self.setWindowTitle("Virtual Osc")
        self.setWindowIcon(app_icon())
        self.s = self._load()
        self.frames, self.last, self._sync, self.persist = 0, None, False, True
        self._t_readout, self._style, self.info = 0.0, None, {}
        self._sync_fns = []
        self.ph_items = [[], [], []]
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._topbar())
        h = QHBoxLayout()
        h.setSpacing(0)
        self.left = QVBoxLayout()
        self.left.setSpacing(0)
        scope_row = QHBoxLayout()
        scope_row.setSpacing(0)
        scope_row.addWidget(self._scope(), 1)
        scope_row.addWidget(self._histogram())
        self.left.addLayout(scope_row, 5)
        self.left.addWidget(self._zoom(), 2)
        self.left.addWidget(self._spectrum(), 3)
        self.left.addWidget(self._readout())
        h.addLayout(self.left, 1)
        h.addWidget(self._panel())
        v.addLayout(h, 1)
        self._shortcuts()
        self.setMinimumSize(1180, 760)
        self.acq = None
        self.start(device)

    # ================================================================ settings plumbing
    @staticmethod
    def _from_dict(d):
        names = {f.name for f in fields(Settings)}
        s = Settings(**{k: v for k, v in d.items() if k in names})
        for f in fields(Settings):  # list lengths changed between versions: fall back to defaults
            default = getattr(Settings(), f.name)
            if isinstance(default, list) and len(getattr(s, f.name)) != len(default):
                setattr(s, f.name, default)
        return s

    def _load(self):
        try:
            return self._from_dict(json.loads(store().value("settings", "{}")))
        except (TypeError, ValueError):
            return Settings()  # corrupt stored settings: start fresh

    def closeEvent(self, e):
        if self.acq:
            self.acq.stop()
            if self.acq.live_cal and isinstance(self.device, Hantek6022):
                self.acq.live_cal = False
                self.acq.save_calibration()
        self.s.running = True
        if self.persist:
            store().setValue("settings", json.dumps(asdict(self.s)))
        super().closeEvent(e)

    def set(self, **kw):
        self.acq.update(**kw)
        self.refresh()

    def set_item(self, name, i, value):
        vals = list(getattr(self.s, name))
        vals[i] = value
        self.set(**{name: vals})

    def bind(self, fn):
        self._sync_fns.append(fn)
        return fn

    def knob(self, title, step, text, frac=None, tip="", color=ORANGE):
        k = Knob(title, tip, color)
        k.stepped.connect(step)
        self.bind(lambda: k.set_text(text(), frac() if frac else None))
        return k

    @staticmethod
    def _frac(values, v):
        i = min(range(len(values)), key=lambda k: abs(values[k] - v))
        return i / (len(values) - 1)

    def switch(self, get, put, tip=""):
        sw = Switch(tip)
        sw.toggled.connect(put)
        self.bind(lambda: quiet(sw, sw.setChecked, bool(get())))
        return sw

    def seg(self, items, get, put, tip=""):
        sg = Segmented(items, tip)
        sg.changed.connect(put)
        self.bind(lambda: sg.set(get()))
        return sg

    def combo(self, items, get, put, tip=""):
        c = QComboBox()
        c.addItems(items)
        c.setToolTip(tip)
        c.setMaxVisibleItems(len(items))  # tall popup instead of a scrollbar
        c.currentIndexChanged.connect(put)
        self.bind(lambda: quiet(c, c.setCurrentIndex, get()))
        return c

    @staticmethod
    def _cycle(values, current, d):
        i = min(range(len(values)), key=lambda k: abs(values[k] - current))
        return values[int(np.clip(i + d, 0, len(values) - 1))]

    # ================================================================ acquisition
    def start(self, device):
        if self.acq:
            self.acq.stop()
        self.device = device
        self.state = ""
        self.acq = Acquisition(device, self.s)
        self.acq.frame.connect(self.on_frame)
        self.acq.error.connect(self.on_error)
        self.acq.state.connect(self._on_state)
        self.acq.opened.connect(self._on_opened)
        self.acq.stopped.connect(self.refresh)
        self.acq.cal_msg.connect(self._on_cal_msg)
        self.acq.start()
        self.refresh()

    def on_error(self, msg):
        if isinstance(self.device, Hantek6022) and self.frames == 0:
            self.note.setText(f"   {msg} — modo demo")
            self.start(DemoDevice())
        else:
            self.note.setText(f"   {msg} — reintentando…")

    def _on_state(self, st):
        self.state = st
        self._status()

    def _on_opened(self, info):
        self.info = info
        if info["name"] != "DEMO":
            self.note.setText("")
        fw = f"{info['fw'] >> 8:X}.{info['fw'] & 0xFF:02X}" if info["fw"] else "—"
        self.info_label.setText(f"Modelo    {info['name']}\nFirmware  {fw}\nSerie     {info['serial'] or '—'}\n"
                                f"Calibración  {info['cal']}")

    def _on_cal_msg(self, msg):
        self.note.setText("   " + msg)
        quiet(self.b_cal, self.b_cal.setChecked, False)

    # ================================================================ top bar
    def _topbar(self):
        bar = QFrame(objectName="topbar")
        bar.setFixedHeight(46)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 10, 0)
        logo = QLabel()
        logo.setPixmap(pixmap("wave", RED, 20))
        lay.addWidget(logo)
        lay.addWidget(QLabel("Virtual Osc", objectName="brand"))
        lay.addSpacing(18)
        self.dot = QLabel("●")
        lay.addWidget(self.dot)
        self.status = QLabel("", objectName="status")
        lay.addWidget(self.status)
        self.note = QLabel("", objectName="note")
        lay.addWidget(self.note, 1)

        self.b_run = tool("play", "Run / Stop  (Espacio)", True)
        self.b_run.toggled.connect(lambda on: self.set(running=on))
        self.b_single = tool("single", "Disparo único  (S)")
        self.b_single.clicked.connect(lambda: self.set(trig_mode="Single", running=True))
        lay.addWidget(self.b_run)
        lay.addWidget(self.b_single)
        lay.addSpacing(10)
        toggles = [
            ("fft", "Espectro de los canales visibles  (F)", lambda: any(self.s.fft_on), self._toggle_fft),
            ("xy", "Modo XY  (X)", lambda: self.s.xy, lambda on: self.set(xy=on)),
            ("cursor", "Cursores 1 y 2  (C)", lambda: self.s.cursors, lambda on: self.set(cursors=on)),
            ("zoom", "Zoom entre cursores  (Z)", lambda: self.s.zoom, lambda on: self.set(zoom=on)),
            ("hist", "Histograma  (H)", lambda: self.s.histogram, lambda on: self.set(histogram=on)),
        ]
        self.top_toggles = {}
        for name, tip, get, put in toggles:
            b = tool(name, tip, True)
            b.toggled.connect(put)
            self.bind(lambda b=b, get=get: quiet(b, b.setChecked, bool(get())))
            self.top_toggles[name] = b
            lay.addWidget(b)
        lay.addSpacing(10)
        b_shot = tool("camera", "Captura PNG  (Ctrl+P)")
        b_shot.clicked.connect(self.screenshot)
        lay.addWidget(b_shot)
        b_exp = tool("export", "Exportar")
        menu = QMenu(b_exp)
        for text, fn in (("CSV…", self.export_csv), ("JSON…", self.export_json),
                         ("PDF…", self.export_pdf), ("Imprimir…", self.print_screen)):
            a = QAction(text, menu)
            a.triggered.connect(fn)
            menu.addAction(a)
        b_exp.setMenu(menu)
        b_exp.setPopupMode(QToolButton.InstantPopup)
        lay.addWidget(b_exp)
        return bar

    def _toggle_fft(self, on):
        self.set(fft_on=[on and self.s.visible(c) for c in range(3)])

    # ================================================================ scope screen
    def _scope(self):
        p = self.plot = _plot()
        p.hideAxis("left")
        p.hideAxis("bottom")
        p.setRange(xRange=(0, 10), yRange=(-4, 4), padding=0.02)
        _graticule(p)
        self.curves = [p.plot(pen=_pen(c), connect="finite") for c in CH_COLORS]
        self.xy_curve = p.plot(pen=_pen(CREAM, 0.9), connect="finite")
        self.level_line = pg.InfiniteLine(angle=0, movable=False)
        p.addItem(self.level_line)
        self.markers = []
        for i in range(2):
            m = pg.InfiniteLine(angle=90, movable=True, bounds=(0, 10), label=str(i + 1),
                                labelOpts={"position": 0.97, "color": CREAM},
                                pen=_pen(CREAM, 0.6, 1, Qt.DashLine), hoverPen=_pen(ORANGE, 1, 2))
            m.sigPositionChanged.connect(lambda _=None, i=i: self._drag_marker(i))
            p.addItem(m)
            self.markers.append(m)
        # draggable arrows, like OpenHantek: channel positions (left), trigger level (right), trigger position (top)
        self.grounds = []
        for ch, name in enumerate(("1", "2", "M")):
            t = pg.TargetItem(pos=(0.12, 0), size=13, symbol="t2", pen=None, brush=CH_COLORS[ch],
                              hoverBrush=ORANGE, label=name,
                              labelOpts={"color": CH_COLORS[ch], "offset": (10, 0), "anchor": (0, 0.5)})
            t.sigPositionChanged.connect(lambda _=None, ch=ch: self._drag_ground(ch))
            p.addItem(t)
            self.grounds.append(t)
        self.level_arrow = pg.TargetItem(pos=(9.88, 0), size=13, symbol="t3", pen=None, hoverBrush=ORANGE)
        self.level_arrow.sigPositionChanged.connect(self._drag_level)
        self.tpos_arrow = pg.TargetItem(pos=(5, 3.9), size=13, symbol="t", pen=None, brush=CREAM, hoverBrush=ORANGE)
        self.tpos_arrow.sigPositionChanged.connect(self._drag_tpos)
        p.addItem(self.level_arrow)
        p.addItem(self.tpos_arrow)
        p.viewport().installEventFilter(self)
        p.setToolTip("Rueda: base de tiempo · Ctrl+rueda: V/div de la fuente de trigger · arrastra las flechas")
        return p

    def eventFilter(self, obj, e):
        if e.type() == e.Type.Wheel:
            d = 1 if e.angleDelta().y() > 0 else -1
            if e.modifiers() & Qt.ControlModifier:
                self._gain(self.s.trig_src, d)
            else:
                self._timebase(-d)
            return True
        return False

    def _histogram(self):
        p = self.hist = _plot()
        p.hideAxis("left")
        p.hideAxis("bottom")
        p.setFixedWidth(70)
        p.setRange(xRange=(0, 1), yRange=(-4, 4), padding=0.02)
        p.addItem(pg.PlotDataItem([0, 0], [-4, 4], pen=pg.mkPen(GRAY)))
        self.hist_curves = [p.plot(pen=_pen(c, 0.9)) for c in CH_COLORS]
        p.hide()
        return p

    def _zoom(self):
        p = self.zoomp = _plot()
        p.hideAxis("left")
        p.hideAxis("bottom")
        p.setYRange(-4, 4, padding=0.02)
        dots = pg.mkPen(GRAY, width=1, style=Qt.DotLine)
        for j in range(-4, 5):
            p.addItem(pg.InfiniteLine(pos=j, angle=0, pen=dots))
        self.zoom_curves = [p.plot(pen=_pen(c), connect="finite") for c in CH_COLORS]
        self.zoom_label = pg.TextItem("", color=CREAM, anchor=(0, 0))
        p.addItem(self.zoom_label)
        p.hide()
        return p

    def _spectrum(self):
        p = self.spec = _plot()
        for ax in ("left", "bottom"):
            a = p.getAxis(ax)
            a.setPen(pg.mkPen(GRAY))
            a.setTextPen(pg.mkPen(CREAM))
        p.showGrid(x=True, y=True, alpha=0.25)
        self.spec_curves = [p.plot(pen=_pen(c)) for c in CH_COLORS]
        p.hide()
        return p

    def _readout(self):
        w = QFrame(objectName="readout")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 8, 14, 10)
        lay.setSpacing(4)
        self.meas_label, self.cursor_label = QLabel(), QLabel()
        for l in (self.meas_label, self.cursor_label):
            l.setTextFormat(Qt.RichText)
            lay.addWidget(l)
        return w

    # ================================================================ panel
    def _panel(self):
        w = QFrame(objectName="panel")
        w.setFixedWidth(318)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(4)
        tabs = Segmented(["Vertical", "Horizontal", "Math", "Análisis", "Sistema"])
        stack = QStackedWidget()
        for page in (self._tab_vertical(), self._tab_horizontal(), self._tab_math(), self._tab_analysis(),
                     self._tab_system()):
            stack.addWidget(page)
        tabs.changed.connect(stack.setCurrentIndex)
        tabs.set(0)
        self.tabs, self.stack = tabs, stack
        lay.addWidget(tabs)
        lay.addWidget(stack, 1)
        return w

    @staticmethod
    def _page():
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        return w, lay

    def _chan_button(self, ch):
        b = QToolButton(text=f"●  {NAMES[ch]}")
        b.setProperty("chan", True)
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        if ch == MATH:
            b.toggled.connect(lambda on: self.set(math_on=on))
        else:
            b.toggled.connect(lambda on: self.set_item("ch_on", ch, on))

        def sync():
            on = self.s.visible(ch)
            quiet(b, b.setChecked, on)
            b.setStyleSheet(f"color:{CH_COLORS[ch] if on else DIM}")
        self.bind(sync)
        return b

    def _chan_head(self, ch):
        head = QHBoxLayout()
        head.setSpacing(2)
        head.addWidget(self._chan_button(ch))
        head.addStretch(1)
        fft = tool("fft", f"Espectro de {NAMES[ch]}", True)
        fft.toggled.connect(lambda on: self.set_item("fft_on", ch, on))
        self.bind(lambda: quiet(fft, fft.setChecked, self.s.fft_on[ch]))
        inv = tool("invert", "Invertir", True)
        inv.toggled.connect(lambda on: self.set_item("invert", ch, on))
        self.bind(lambda: quiet(inv, inv.setChecked, self.s.invert[ch]))
        head.addWidget(fft)
        head.addWidget(inv)
        if ch != MATH:
            cpl = self.seg(["DC", "AC"], lambda: 0 if self.s.dc[ch] else 1,
                           lambda i: self.set_item("dc", ch, i == 0), "Acoplamiento")
            cpl.setFixedWidth(74)
            head.addWidget(cpl)
        return head

    def _tab_vertical(self):
        w, lay = self._page()
        for ch in range(2):
            lay.addWidget(label(f"CANAL {ch + 1}", "section"))
            lay.addLayout(self._chan_head(ch))
            c = CH_COLORS[ch]
            lay.addWidget(knobs(
                self.knob("Volts/div", lambda d, ch=ch: self._gain(ch, d), lambda ch=ch: si(self.s.vdiv(ch), "V"),
                          lambda ch=ch: self.s.gain[ch] / (len(P.GAIN_STEPS) - 1), color=c),
                self.knob("Posición", lambda d, ch=ch: self._pos(ch, d), lambda ch=ch: f"{self.s.pos[ch]:+.1f} div",
                          lambda ch=ch: (self.s.pos[ch] + 4) / 8, "O arrastra la flecha izquierda", c),
                self.knob("Sonda", lambda d, ch=ch: self.set_item("probe", ch, self._cycle(P.PROBES, self.s.probe[ch], d)),
                          lambda ch=ch: f"×{self.s.probe[ch]}", lambda ch=ch: self._frac(P.PROBES, self.s.probe[ch]),
                          "Atenuación de la sonda", c)))
        lay.addStretch(1)
        return w

    def _tab_horizontal(self):
        w, lay = self._page()
        lay.addWidget(label("TIEMPO Y ADQUISICIÓN", "section"))
        lay.addWidget(knobs(
            self.knob("Tiempo/div", self._timebase, lambda: si(self.s.timebase, "s"),
                      lambda: self._frac(P.TIMEBASES, self.s.timebase), "Rueda sobre la pantalla o ← →"),
            self.knob("Pre-trigger", lambda d: self.set(trig_pos=float(np.clip(round(self.s.trig_pos + d * 0.05, 2), 0.05, 0.95))),
                      lambda: f"{self.s.trig_pos * 100:.0f} %", lambda: (self.s.trig_pos - 0.05) / 0.9,
                      "O arrastra la flecha superior"),
            self.knob("Promedio", lambda d: self.set(avg=self._cycle(AVERAGES, self.s.avg, d)),
                      lambda: "off" if self.s.avg == 1 else f"{self.s.avg} frames",
                      lambda: self._frac(AVERAGES, self.s.avg),
                      "Promedia frames disparados: el ruido baja √N. Solo con señales repetitivas")))
        lay.addWidget(row("Formato", self.seg(["YT", "XY"], lambda: int(self.s.xy), lambda i: self.set(xy=i == 1))))
        lay.addWidget(row("Trazo", self.seg(["Hi-Res", "Pico"], lambda: int(self.s.envelope),
                                            lambda i: self.set(envelope=i == 1),
                                            "Hi-Res promedia las muestras de cada píxel (menos ruido).\n"
                                            "Pico dibuja mín/máx (no pierde glitches)")))
        cal = self.combo([si(f, "Hz") for f in P.CALFREQ_STEPS],
                         lambda: P.CALFREQ_STEPS.index(self._cycle(P.CALFREQ_STEPS, self.s.calfreq, 0)),
                         lambda i: self.set(calfreq=P.CALFREQ_STEPS[i]), "Frecuencia de la salida de calibración")
        cal.setFixedWidth(110)
        lay.addWidget(row("Salida de calibración", cal))
        lay.addWidget(label("DISPARO", "section"))
        lay.addWidget(self.seg(MODES, lambda: MODES.index(self.s.trig_mode),
                               lambda i: self.set(trig_mode=MODES[i], running=True)))
        lay.addWidget(self.seg(NAMES, lambda: self.s.trig_src, lambda i: self.set(trig_src=i), "Fuente"))
        lay.addWidget(self.seg([("i", "rise", "Subida"), ("i", "fall", "Bajada"), ("i", "both", "Ambos (alterna)")],
                               lambda: self.s.trig_slope, lambda i: self.set(trig_slope=i), "Flanco"))

        def level_frac():
            src = self.s.trig_src
            return (self.s.trig_level[src] / self.s.vdiv(src) + self.s.pos[src] + 4) / 8
        lay.addWidget(knobs(self.knob("Nivel", lambda d: self.set_item(
            "trig_level", self.s.trig_src, round(self.s.trig_level[self.s.trig_src] + d * self.s.vdiv(self.s.trig_src) / 10, 6)),
            lambda: si(self.s.trig_level[self.s.trig_src], "V", 3), level_frac, "O arrastra la flecha derecha")))
        lay.addWidget(row("Filtro", self.seg(["Rápido", "Normal", "Lento"], lambda: self.s.trig_smooth,
                                             lambda i: self.set(trig_smooth=i),
                                             "Promedia 1 / 20 / 400 muestras antes y después del flanco")))
        lay.addStretch(1)
        return w

    def _tab_math(self):
        w, lay = self._page()
        lay.addWidget(label("CANAL MATEMÁTICO", "section"))
        lay.addLayout(self._chan_head(MATH))
        lay.addWidget(knobs(
            self.knob("Escala/div", lambda d: self._gain(MATH, d), lambda: si(self.s.vdiv(MATH), self.s.math_unit_name()),
                      lambda: self.s.math_gain / (len(P.MATH_GAIN_STEPS) - 1), color=CREAM),
            self.knob("Posición", lambda d: self._pos(MATH, d), lambda: f"{self.s.pos[MATH]:+.1f} div",
                      lambda: (self.s.pos[MATH] + 4) / 8, "O arrastra la flecha M", CREAM)))
        lay.addWidget(self.seg(["Operación", "Expresión"], lambda: int(self.s.math_custom),
                               lambda i: self.set(math_custom=i == 1, math_on=True)))
        modes = QStackedWidget()
        pw, pl = self._page()
        pl.addWidget(self.combo(dsp.MATH_NAMES, lambda: self.s.math_mode, lambda i: self.set(math_mode=i),
                                "Operación del canal matemático"))
        hint = label("Las 30 operaciones de OpenHantek. Los modos lógicos comparan cada canal con su nivel de disparo.",
                     "info")
        hint.setWordWrap(True)
        pl.addWidget(hint)
        pl.addStretch(1)
        modes.addWidget(pw)
        modes.addWidget(self._math_editor())
        self.bind(lambda: modes.setCurrentIndex(int(self.s.math_custom)))
        lay.addWidget(modes, 1)
        return w

    def _math_editor(self):
        w, lay = self._page()
        ed = self.expr = QPlainTextEdit()
        ed.setFixedHeight(112)
        ed.setTabChangesFocus(True)
        ed.setPlaceholderText("ch1 - ch2\nlowpass(x, 5e3)")
        ed.setToolTip("Una expresión numpy por línea; cada línea recibe la anterior como x.\n"
                      "Variables: ch1 ch2 x t fs np · nombre = expr guarda un resultado")
        apply = QTimer(self, singleShot=True, interval=350)  # debounce: apply when the typing pauses
        apply.timeout.connect(lambda: self.set(math_expr=ed.toPlainText()))
        ed.textChanged.connect(apply.start)
        self.bind(lambda: None if ed.hasFocus() or ed.toPlainText() == self.s.math_expr
                  else quiet(ed, ed.setPlainText, self.s.math_expr))
        lay.addWidget(ed)
        self.math_msg = QLabel("", objectName="mathmsg")
        self.math_msg.setWordWrap(True)
        self._math_err = None
        lay.addWidget(self.math_msg)
        grid = QGridLayout()
        grid.setSpacing(4)
        for i, (text, snippet) in enumerate(CHIPS):
            b = QPushButton(text, objectName="chip")
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(snippet)
            b.clicked.connect(lambda _=False, sn=snippet: self._add_step(sn))
            grid.addWidget(b, i // 3, i % 3)
        lay.addLayout(grid)
        unit = QLineEdit()
        unit.setFixedWidth(64)
        unit.editingFinished.connect(lambda: self.set(math_unit=unit.text().strip() or "V"))
        self.bind(lambda: None if unit.hasFocus() else quiet(unit, unit.setText, self.s.math_unit))
        clear = QPushButton("Limpiar")
        clear.clicked.connect(lambda: ed.setPlainText(""))
        lay.addWidget(row("Unidad", unit, clear))
        ref = label("ch1 ch2  señales en V · x  línea anterior\nt  tiempo [s] · fs  muestras/s · np  numpy", "info")
        lay.addWidget(ref)
        lay.addStretch(1)
        return w

    def _add_step(self, snippet):
        text = self.expr.toPlainText().rstrip()
        self.expr.setPlainText(f"{text}\n{snippet}" if text else snippet)
        self.expr.moveCursor(self.expr.textCursor().MoveOperation.End)
        self.expr.setFocus()

    def _tab_analysis(self):
        w, lay = self._page()
        lay.addWidget(label("ESPECTRO", "section"))
        lay.addWidget(row("Ventana", self.combo(list(dsp.WINDOWS), lambda: list(dsp.WINDOWS).index(self.s.window),
                                                lambda i: self.set(window=list(dsp.WINDOWS)[i]))))
        lay.addWidget(row("Eje de frecuencia", self.seg(["Log", "Lin"], lambda: 0 if self.s.spec_log else 1,
                                                        lambda i: self.set(spec_log=i == 0))))
        steps = [t * 10.0 ** e for e in range(0, 7) for t in (1, 2, 5)]
        dbs = [1, 2, 5, 10, 20]
        lay.addWidget(knobs(
            self.knob("Hz/div", lambda d: self.set(freqbase=self._cycle(steps, self.s.freqbase, d)),
                      lambda: si(self.s.freqbase, "Hz", 3), lambda: self._frac(steps, self.s.freqbase), "Escala del eje lineal"),
            self.knob("dB/div", lambda d: self.set(db_div=self._cycle(dbs, self.s.db_div, d)),
                      lambda: f"{self.s.db_div:g} dB", lambda: self._frac(dbs, self.s.db_div)),
            self.knob("Referencia", lambda d: self.set(db_ref=self.s.db_ref + 10 * d), lambda: f"{self.s.db_ref:+g} dB",
                      tip="Nivel en el borde superior"),
            self.knob("Mínimo", lambda d: self.set(spec_limit=float(np.clip(self.s.spec_limit + 10 * d, -160, 0))),
                      lambda: f"{self.s.spec_limit:g} dB", lambda: (self.s.spec_limit + 160) / 160,
                      "Magnitud mínima mostrada"), cols=4))
        lay.addWidget(label("MEDIDAS", "section"))
        lay.addWidget(row("Unidad", self.seg(list(dsp.DB_REF), lambda: list(dsp.DB_REF).index(self.s.db_unit),
                                             lambda i: self.set(db_unit=list(dsp.DB_REF)[i]))))
        lay.addWidget(row("THD", self.switch(lambda: self.s.calc_thd, lambda on: self.set(calc_thd=on))))
        lay.addWidget(row("Nota musical", self.switch(lambda: self.s.show_note, lambda on: self.set(show_note=on))))
        lay.addWidget(row("Potencia en carga", self.switch(lambda: self.s.calc_power, lambda on: self.set(calc_power=on))))
        loads = [4, 8, 16, 32, 50, 600, 1e3, 1e4]
        lay.addWidget(label("PANTALLA", "section"))
        lay.addWidget(self.seg(INTERP, lambda: self.s.interp, lambda i: self.set(interp=i), "Interpolación"))
        lay.addWidget(row("Fósforo digital", self.switch(lambda: self.s.phosphor, lambda on: self.set(phosphor=on))))
        lay.addWidget(knobs(
            self.knob("Carga", lambda d: self.set(load=self._cycle(loads, self.s.load, d)), lambda: si(self.s.load, "Ω", 3),
                      lambda: self._frac(loads, self.s.load), "Para la potencia en carga"),
            self.knob("Fósforo", lambda d: self.set(phosphor_depth=int(np.clip(self.s.phosphor_depth + d, 2, 16))),
                      lambda: f"{self.s.phosphor_depth} trazos", lambda: (self.s.phosphor_depth - 2) / 14),
            self.knob("Zoom", lambda d: self.set(zoom_height=int(np.clip(self.s.zoom_height + d, 1, 4))),
                      lambda: f"×{self.s.zoom_height}", lambda: (self.s.zoom_height - 1) / 3, "Altura del zoom")))
        lay.addStretch(1)
        return w

    def _tab_system(self):
        w, lay = self._page()
        lay.addWidget(label("DISPOSITIVO", "section"))
        self.info_label = label("—", "info")
        self.info_label.setWordWrap(True)
        lay.addWidget(self.info_label)
        lay.addWidget(label("ADQUISICIÓN", "section"))
        ivals = [0.001, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5]
        lay.addWidget(knobs(self.knob("Intervalo", lambda d: self.set(interval=self._cycle(ivals, self.s.interval, d)),
                                      lambda: si(self.s.interval, "s"), lambda: self._frac(ivals, self.s.interval),
                                      "Tiempo mínimo entre frames (más alto = menos CPU)")))
        lay.addWidget(row("Antialiasing", self.switch(lambda: self.s.antialias, lambda on: self.set(antialias=on))))
        lay.addWidget(row("Mod. AC por hardware", self.switch(lambda: self.s.ac_mod, lambda on: self.set(ac_mod=on),
                                                              "La placa tiene la modificación AC/DC")))
        lay.addWidget(label("CALIBRACIÓN DE OFFSET", "section"))
        hint = label("Pon ambas entradas en corto, activa y recorre todos los V/div. Se guarda al desactivar.", "info")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.b_cal = QPushButton("Calibrar offset")
        self.b_cal.setCheckable(True)
        self.b_cal.toggled.connect(self._calibrate)
        lay.addWidget(self.b_cal)
        lay.addWidget(label("COMANDO USB", "section"))
        cmd = QLineEdit()
        cmd.setPlaceholderText("E6 01   código datos…")
        send = tool("send", "Enviar")
        cmd.returnPressed.connect(lambda: self._send(cmd))
        send.clicked.connect(lambda: self._send(cmd))
        r = QHBoxLayout()
        r.addWidget(cmd, 1)
        r.addWidget(send)
        lay.addLayout(r)
        lay.addWidget(label("CONFIGURACIÓN", "section"))
        r = QHBoxLayout()
        for text, fn in (("Guardar", self.save_conf), ("Cargar", self.load_conf), ("Reset", self.reset_conf)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            r.addWidget(b)
        lay.addLayout(r)
        lay.addStretch(1)
        return w

    def _shortcuts(self):
        t = self.top_toggles
        for key, fn in (("Space", self.b_run.toggle), ("S", self.b_single.click), ("F", t["fft"].toggle),
                        ("X", t["xy"].toggle), ("C", t["cursor"].toggle), ("Z", t["zoom"].toggle),
                        ("H", t["hist"].toggle), ("Ctrl+P", self.screenshot), ("Ctrl+E", self.export_csv),
                        ("Right", lambda: self._timebase(-1)), ("Left", lambda: self._timebase(1)),
                        ("Up", lambda: self._gain(self.s.trig_src, 1)), ("Down", lambda: self._gain(self.s.trig_src, -1))):
            QShortcut(QKeySequence(key), self, fn)

    # ================================================================ actions
    def _gain(self, ch, d):
        if ch == MATH:
            self.set(math_gain=int(np.clip(self.s.math_gain + d, 0, len(P.MATH_GAIN_STEPS) - 1)))
        else:
            self.set_item("gain", ch, int(np.clip(self.s.gain[ch] + d, 0, len(P.GAIN_STEPS) - 1)))

    def _pos(self, ch, d):
        self.set_item("pos", ch, float(np.clip(round(self.s.pos[ch] + d * 0.2, 2), -4, 4)))

    def _timebase(self, d):
        self.set(timebase=self._cycle(P.TIMEBASES, self.s.timebase, d))

    def _drag_ground(self, ch):
        if not self._sync:
            self.set_item("pos", ch, round(float(np.clip(self.grounds[ch].pos().y(), -4, 4)), 2))

    def _drag_level(self):
        if self._sync:
            return
        src = self.s.trig_src
        y = float(np.clip(self.level_arrow.pos().y(), -4, 4))
        self.set_item("trig_level", src, round((y - self.s.pos[src]) * self.s.vdiv(src), 6))

    def _drag_tpos(self):
        if not self._sync:
            self.set(trig_pos=float(np.clip(round(self.tpos_arrow.pos().x() / 10, 3), 0.05, 0.95)))

    def _drag_marker(self, i):
        if not self._sync:
            self.set_item("markers", i, round(self.markers[i].value(), 3))

    def _calibrate(self, on):
        self.acq.live_cal = on
        if on:
            self.note.setText("   Calibrando… recorre todos los V/div con las entradas en corto")
        elif isinstance(self.device, Hantek6022):
            self.note.setText(f"   Calibración guardada: {self.acq.save_calibration()}")
        else:
            self.note.setText("   Calibración en modo demo: no se guarda")

    def _send(self, edit):
        try:
            b = [int(x, 16) for x in edit.text().split()]
            if not b or not all(0 <= x <= 255 for x in b):
                raise ValueError
        except ValueError:
            self.note.setText("   Comando inválido: bytes en hex, p. ej. 'E6 01'")
            return
        self.acq.send_command(b[0], b[1:])
        self.note.setText(f"   Enviado {edit.text().upper()}")

    def save_conf(self):
        path, _ = QFileDialog.getSaveFileName(self, "Guardar configuración", "virtualosc.conf", "Config (*.conf)")
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(asdict(self.s), fh, indent=1)

    def load_conf(self):
        path, _ = QFileDialog.getOpenFileName(self, "Cargar configuración", "", "Config (*.conf)")
        if path:
            try:
                with open(path, encoding="utf-8") as fh:
                    self.set(**asdict(self._from_dict(json.load(fh))))
            except (OSError, ValueError, TypeError) as e:
                self.note.setText(f"   No se pudo cargar: {e}")

    def reset_conf(self):
        self.set(**asdict(Settings()))

    # ================================================================ view sync (settings -> widgets)
    def refresh(self):
        s = self.s
        self._sync = True
        try:
            for fn in self._sync_fns:
                fn()
            quiet(self.b_run, self.b_run.setChecked, s.running)
            self.b_run.setIcon(icon("pause" if s.running else "play", ORANGE if s.running else CREAM))
            ty = not s.xy
            self.spec.setVisible(any(s.fft_on))
            self.hist.setVisible(s.histogram and ty)
            self.zoomp.setVisible(s.zoom and ty)
            self.left.setStretch(1, s.zoom_height)
            for ch in range(3):
                vis = s.visible(ch) and ty
                self.curves[ch].setVisible(vis and not s.phosphor)
                for it in self.ph_items[ch]:
                    it.setVisible(vis and s.phosphor)
                self.zoom_curves[ch].setVisible(vis)
                self.hist_curves[ch].setVisible(vis)
                self.spec_curves[ch].setVisible(s.fft_on[ch])
                self.grounds[ch].setVisible(vis)
                self.grounds[ch].setPos(0.12, s.pos[ch])
            self.xy_curve.setVisible(s.xy)
            src = s.trig_src
            lvl = float(np.clip(s.trig_level[src] / s.vdiv(src) + s.pos[src], -4, 4))
            self.level_arrow.setPos(9.88, lvl)
            self.level_arrow.setBrush(CH_COLORS[src])
            self.level_line.setPen(_pen(CH_COLORS[src], 0.35, 1, Qt.DashLine))
            self.level_line.setValue(lvl)
            self.tpos_arrow.setPos(s.trig_pos * 10, 3.9)
            for item in (self.level_arrow, self.level_line, self.tpos_arrow):
                item.setVisible(ty and not s.rolling())
            for i, m in enumerate(self.markers):
                m.setValue(s.markers[i])
                m.setVisible((s.cursors or s.zoom) and ty)
            a, b = sorted(s.markers)
            self.zoomp.setXRange(a, max(b, a + 1e-3), padding=0)
            self.zoom_label.setPos(a, 4)
            self._spectrum_axes()
            self._apply_style()
        finally:
            self._sync = False
        self._status()

    def _spectrum_axes(self):
        s = self.s
        ax = self.spec.getAxis("bottom")
        if s.spec_log:
            rate = self.last["rate"] if self.last else 1e6
            decades = [10.0 ** k for k in range(0, 10)]
            ax.setTicks([[(np.log10(d), si(d, "Hz", 3)) for d in decades],
                         [(np.log10(d * m), "") for d in decades for m in (2, 5)]])
            ax.setLabel("")
            self.spec.setXRange(np.log10(2 * rate / P.SAMPLESIZE), np.log10(rate / 2), padding=0)
        else:
            ax.setTicks(None)
            ax.setLabel(units="Hz")
            self.spec.setXRange(0, 10 * s.freqbase, padding=0)
        self.spec.setYRange(s.db_ref - 8 * s.db_div, s.db_ref, padding=0)
        self.spec.getAxis("left").setTickSpacing(s.db_div * 2, s.db_div)
        self.spec.setLabel("left", s.db_unit)

    def _apply_style(self):
        """Interpolation / antialias / phosphor depth: only touch the items when they changed."""
        s = self.s
        style = (s.interp, s.antialias, s.phosphor_depth)
        if style == self._style:
            return
        self._style = style
        for ch in range(3):
            while len(self.ph_items[ch]) < s.phosphor_depth:
                it = self.plot.plot(connect="finite")
                it.setZValue(-1)
                it.setVisible(False)
                self.ph_items[ch].append(it)
            while len(self.ph_items[ch]) > s.phosphor_depth:
                self.plot.removeItem(self.ph_items[ch].pop(0))
            for it in [self.curves[ch], self.zoom_curves[ch]] + self.ph_items[ch]:
                if s.interp == 0:
                    it.setPen(None)
                    it.setSymbol("o")
                    it.setSymbolSize(2.5)
                    it.setSymbolPen(None)
                    it.setSymbolBrush(QColor(CH_COLORS[ch]))
                else:
                    it.setSymbol(None)
                    it.setPen(_pen(CH_COLORS[ch]))
                it.opts["antialias"] = s.antialias
                it.curve.opts["antialias"] = s.antialias
                it.curve.update()

    def _status(self):
        s, f = self.s, self.last
        rate = si(f["rate"], "S/s", 3) if f else "—"
        state = "Stop" if not s.running else (self.state or "—")
        self.dot.setStyleSheet(f"color:{ORANGE if s.running else GRAY}")
        self.status.setText(f"{self.device.name}   ·   {rate}   ·   {si(s.timebase, 's')}/div   ·   {state}")

    # ================================================================ frames
    def on_frame(self, f):
        try:
            self._draw(f)
        finally:
            self.acq.consumed()  # back-pressure: the thread may now send the next frame

    def _draw(self, f):
        self.frames += 1
        new_rate = self.last is None or self.last["rate"] != f["rate"]
        self.last = f
        s = self.s
        ty = not s.xy
        for ch in range(3):
            d = f["disp"][ch]
            vis = d is not None and s.visible(ch) and ty
            if vis and s.phosphor:
                items = self.ph_items[ch]
                it = items.pop(0)  # recycle the oldest trace as the newest: one setData per frame
                it.setData(*d)
                items.append(it)
                for k, it in enumerate(items):
                    c = _pen(CH_COLORS[ch], (k + 1) / len(items))
                    it.setSymbolBrush(c.color()) if s.interp == 0 else it.setPen(c)
                    it.setVisible(True)
            elif vis:
                self.curves[ch].setData(*d)
            self.curves[ch].setVisible(vis and not s.phosphor)
            if vis and s.histogram and f["hist"][ch] is not None:
                self.hist_curves[ch].setData(*f["hist"][ch])
            spec = f["spectra"][ch]
            if spec is not None:
                self.spec_curves[ch].setData(*spec)
            self.spec_curves[ch].setVisible(spec is not None and s.fft_on[ch])
        if s.xy and f["xy"] is not None:
            self.xy_curve.setData(*f["xy"])
        if s.zoom and ty:
            self._draw_zoom(f)
        if new_rate:
            self._spectrum_axes()
        now = time.monotonic()
        if f["math_err"] != self._math_err:
            self._math_err = f["math_err"]
            self.math_msg.setText(self._math_err or "✓  cada línea recibe la anterior como x")
            self.math_msg.setProperty("err", bool(self._math_err))
            self.math_msg.style().polish(self.math_msg)
        if now - self._t_readout > 0.25:  # ~4 readout updates/s: fast enough to follow, slow enough to read
            self._t_readout = now
            self._readouts(f)
            self._status()

    def _draw_zoom(self, f):
        s = self.s
        a, b = sorted(s.markers)
        x = f["x"]
        i0, i1 = np.searchsorted(x, a), np.searchsorted(x, b) + 1
        for ch in range(3):
            v = f["seg"][ch]
            if v is None or not s.visible(ch) or i1 - i0 < 2:
                continue
            self.zoom_curves[ch].setData(*dsp.peak_decimate(x[i0:i1], v[i0:i1] / s.vdiv(ch) + s.pos[ch], 2400))
        self.zoom_label.setText(f"×{10 / max(b - a, 1e-6):.1f}")

    def _readouts(self, f):
        s = self.s
        rows = []
        for ch in range(3):
            m = f["meas"][ch]
            if not m or not s.visible(ch):
                continue
            u = f["unit"] if ch == MATH else "V"
            per = bool(m["Freq"])
            c = {"Vpp": si(m["Vpp"], u, 3), "RMS": si(m["RMS"], u, 3), "DC": si(m["DC"], u, 3), "AC": si(m["AC"], u, 3),
                 "Frec": si(m["Freq"], "Hz", 4) if per else "—", "Periodo": si(m["Period"], "s", 3) if per else "—",
                 "Duty": f"{m['Duty'] * 100:.1f} %" if per else "—", "dB": f"{m['dB']:.1f}".replace("-0.0", "0.0")}
            if "PW+" in m:
                c["+Ancho"], c["−Ancho"] = si(m["PW+"], "s", 3), si(m["PW-"], "s", 3)
            if "THD" in m:
                c["THD"] = f"{m['THD'] * 100:.2f} %"
            if "Power" in m:
                c["Potencia"] = si(m["Power"], "W", 3)
            if m.get("Note"):
                c["Nota"] = m["Note"]
            rows.append((ch, c))
        keys = [k for k in MEAS_ORDER if any(k in c for _, c in rows)]
        head = "".join(f'<td align="right" style="color:{DIM};font-size:11px">{s.db_unit if k == "dB" else k}</td>'
                       for k in keys)
        body = ""
        for ch, c in rows:
            sat = f' <span style="color:{RED};font-size:10px">SAT</span>' if f["clipped"][ch] else ""
            body += (f'<tr><td style="color:{CH_COLORS[ch]};font-weight:600">{NAMES[ch]}{sat}</td>' +
                     "".join(f'<td align="right" style="font-family:{MONO}">{c.get(k, "")}</td>' for k in keys) + "</tr>")
        self.meas_label.setText(f'<table cellspacing="0" cellpadding="1"><tr><td width="64"></td>{head}</tr>{body}</table>'
                                .replace("<td align", '<td width="86" align') if rows else "")
        self.cursor_label.setVisible(s.cursors and not s.xy)
        if s.cursors and not s.xy:
            self.cursor_label.setText(self._cursor_line(f))

    @staticmethod
    def _line(name, color, cells):
        return (f'<span style="color:{color};font-weight:600">{name}</span>&nbsp;&nbsp;&nbsp;' +
                "".join(f'<span style="color:{DIM}">{k}</span>&nbsp;<span style="font-family:{MONO}">{v}</span>'
                        "&nbsp;&nbsp;&nbsp;&nbsp;" for k, v in cells))

    def _cursor_line(self, f):
        s = self.s
        a, b = s.markers
        dt = (b - a) * s.timebase
        x = f["x"]
        cells = [("Δt", si(dt, "s")), ("1/Δt", si(1 / abs(dt), "Hz") if dt else "—")]
        for ch in range(3):
            v = f["seg"][ch]
            if v is None or not s.visible(ch):
                continue
            va, vb = (float(v[min(np.searchsorted(x, m), len(v) - 1)]) for m in (a, b))
            cells.append((f"{NAMES[ch]} ΔV", si(vb - va, f["unit"] if ch == MATH else "V")))
        return self._line("1 ↔ 2", CREAM, cells)

    # ================================================================ export
    def screenshot(self):
        path, _ = QFileDialog.getSaveFileName(self, "Guardar captura", "virtualosc.png", "PNG (*.png)")
        if path:
            self.grab().save(path)

    def _columns(self):
        f = self.last
        cols = [("t [s]", (f["x"] - self.s.trig_pos * P.DIVS_X) * self.s.timebase)]
        for ch in range(3):
            if f["seg"][ch] is not None and self.s.visible(ch):
                cols.append((f"{NAMES[ch]} [{f['unit'] if ch == MATH else 'V'}]", f["seg"][ch]))
        return cols

    def export_csv(self):
        if not self.last:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exportar CSV", "virtualosc.csv", "CSV (*.csv)")
        if path:
            cols = self._columns()
            with open(path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow([c[0] for c in cols])
                w.writerows(zip(*[np.round(c[1], 9) for c in cols]))

    def export_json(self):
        if not self.last:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exportar JSON", "virtualosc.json", "JSON (*.json)")
        if path:
            f = self.last
            out = {"device": self.device.name, "samplerate": f["rate"], "settings": asdict(self.s),
                   "measurements": {NAMES[c]: f["meas"][c] for c in range(3) if f["meas"][c]},
                   "data": {name: np.round(v, 9).tolist() for name, v in self._columns()}}
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(out, fh, default=float)

    def _paint_page(self, device):
        img = self.grab()
        p = QPainter(device)
        size = img.size().scaled(p.viewport().size(), Qt.KeepAspectRatio)
        p.drawPixmap(0, 0, size.width(), size.height(), img)
        p.end()

    def export_pdf(self):
        path, _ = QFileDialog.getSaveFileName(self, "Exportar PDF", "virtualosc.pdf", "PDF (*.pdf)")
        if path:
            pdf = QPdfWriter(path)
            pdf.setPageOrientation(QPageLayout.Landscape)
            pdf.setResolution(150)
            self._paint_page(pdf)

    def print_screen(self):
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageOrientation(QPageLayout.Landscape)
        if QPrintDialog(printer, self).exec():
            self._paint_page(printer)
