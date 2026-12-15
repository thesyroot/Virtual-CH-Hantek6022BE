"""Small house widgets: palette, rotary knob, segmented control, switch."""
import math

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from .icons import icon

BLACK, RED, ORANGE, CREAM, GRAY = "#000000", "#CC0022", "#FF4500", "#F0E7D8", "#333333"
DIM = "rgba(240,231,216,0.5)"
CH_COLORS = [RED, ORANGE, CREAM]  # CH1, CH2, MATH
MONO = '"Cascadia Mono", "Consolas", monospace'


def si(v, unit, digits=4):
    """1234 -> '1.234 k<unit>'"""
    try:
        if v != v or v in (float("inf"), float("-inf")):
            return "—"
    except TypeError:
        return "—"
    v = float(f"{v:.{digits}g}")  # round first: 999.96 must become '1 k', not '1e+03'
    if v == 0:
        return f"0 {unit}"
    for f, p in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n")):
        if abs(v) >= f * 0.9999:
            return f"{v / f:.{digits}g} {p}{unit}"
    return f"{v / 1e-12:.{digits}g} p{unit}"


def label(text, role=None):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    return w


def tool(name, tip, checkable=False, color=CREAM):
    b = QToolButton()
    b.setIcon(icon(name, color, ORANGE if checkable else None))
    b.setIconSize(QSize(18, 18))
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setCursor(Qt.PointingHandCursor)
    return b


def quiet(widget, fn, *args):
    """Call a setter without firing the widget's signals (UI sync from settings)."""
    widget.blockSignals(True)
    try:
        fn(*args)
    finally:
        widget.blockSignals(False)


class Knob(QWidget):
    """Front-panel rotary encoder. Drag (up/right = +), wheel or arrow keys; emits +1/-1 per detent.
    With a known range (frac 0..1) a colored arc shows where the value sits; without one it is an
    endless encoder whose pointer turns 15 degrees per detent."""
    stepped = Signal(int)
    D = 42          # dial diameter
    PX = 9          # drag distance per detent

    def __init__(self, title, tip="", color=ORANGE):
        super().__init__()
        self.setToolTip(tip + ("\n" if tip else "") + "Arrastra, rueda o flechas")
        self.color, self.frac, self.turn = QColor(color), None, 0
        self._drag, self._acc, self._wheel = None, 0.0, 0
        self.setFocusPolicy(Qt.ClickFocus)
        self.setCursor(Qt.SizeVerCursor)
        self.setMinimumWidth(62)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(0)
        self.title = label(title, "knob")
        self.title.setAlignment(Qt.AlignCenter)
        self.value = label("", "value")
        self.value.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title)
        lay.addSpacing(self.D + 4)
        lay.addWidget(self.value)

    def set_text(self, text, frac=None):
        self.value.setText(text)
        if frac is not None:
            frac = min(max(float(frac), 0.0), 1.0)
        if frac != self.frac:
            self.frac = frac
            self.update()

    def _step(self, d):
        self.turn += d
        self.update()
        self.stepped.emit(d)

    def mousePressEvent(self, e):
        self._drag, self._acc = e.position(), 0.0
        self.update()

    def mouseMoveEvent(self, e):
        if self._drag is None:
            return
        p = e.position()
        self._acc += (p.x() - self._drag.x()) - (p.y() - self._drag.y())
        self._drag = p
        while abs(self._acc) >= self.PX:
            d = 1 if self._acc > 0 else -1
            self._acc -= d * self.PX
            self._step(d)

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.update()

    def wheelEvent(self, e):
        self._wheel += e.angleDelta().y()
        while abs(self._wheel) >= 120:  # hi-res wheels send small deltas: one detent per 120
            d = 1 if self._wheel > 0 else -1
            self._wheel -= 120 * d
            self._step(d)
        e.accept()

    _KEYS = {Qt.Key_Up: 1, Qt.Key_Right: 1, Qt.Key_Down: -1, Qt.Key_Left: -1}

    def event(self, e):
        if e.type() == QEvent.ShortcutOverride and e.key() in self._KEYS:
            e.accept()  # a focused knob owns the arrows (the window maps them to time/gain otherwise)
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() in self._KEYS:
            self._step(self._KEYS[e.key()])
        else:
            super().keyPressEvent(e)

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.title.geometry().bottom() + 3 + self.D / 2)
        r = self.D / 2 - 2
        hot = self.underMouse() or self.hasFocus() or self._drag is not None
        ring = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
        pen = QPen(QColor(GRAY), 2)
        pen.setCapStyle(Qt.RoundCap)
        if self.frac is None:  # endless encoder: detent ticks all around
            p.setPen(QPen(QColor(GRAY), 1.2))
            for k in range(24):
                a = math.radians(k * 15)
                u = QPointF(math.cos(a), -math.sin(a))
                p.drawLine(c + u * (r - 1.5), c + u * (r + 1))
            angle = 90 - 15 * self.turn
        else:  # 270-degree scale, gap at the bottom
            p.setPen(pen)
            p.drawArc(ring, 225 * 16, -270 * 16)
            pen.setColor(self.color)
            p.setPen(pen)
            p.drawArc(ring, 225 * 16, int(-270 * 16 * self.frac))
            angle = 225 - 270 * self.frac
        body = r - 6
        p.setPen(QPen(QColor(CREAM if hot else GRAY), 1))
        p.setBrush(QColor(BLACK))
        p.drawEllipse(c, body, body)
        a = math.radians(angle)
        u = QPointF(math.cos(a), -math.sin(a))
        pen = QPen(self.color if hot or self.frac is None else QColor(CREAM), 2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(c + u * (body * 0.35), c + u * (body - 2.5))


def knobs(*items, cols=3):
    """A row of knobs on a fixed column grid, so rows line up across the panel."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 2, 0, 2)
    lay.setSpacing(0)
    for k in items:
        lay.addWidget(k, 1)
    for _ in range(cols - len(items)):
        lay.addWidget(QWidget(), 1)
    return w


class Segmented(QFrame):
    """Exclusive button row. Items are text or ('icon', name, tooltip)."""
    changed = Signal(int)

    def __init__(self, items, tip=""):
        super().__init__()
        self.setObjectName("seg")
        self.setToolTip(tip)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(1)
        self.group = QButtonGroup(self)
        for i, it in enumerate(items):
            if isinstance(it, tuple):
                b = tool(it[1], it[2], checkable=True)
            else:
                b = QToolButton()
                b.setText(it)
                b.setCheckable(True)
                b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.group.addButton(b, i)
            lay.addWidget(b)
        self.group.idClicked.connect(self.changed.emit)

    def set(self, i):
        self.group.button(i).setChecked(True)


class Switch(QAbstractButton):
    """Thin pill switch: gray track, orange when on."""

    def __init__(self, tip=""):
        super().__init__()
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(30, 18)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(QColor(ORANGE if on else GRAY))
        p.setBrush(QColor(ORANGE) if on else Qt.NoBrush)
        p.drawRoundedRect(QRectF(0.5, 2.5, 29, 13), 6.5, 6.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BLACK if on else CREAM))
        p.drawEllipse(QRectF(17 if on else 3, 5, 8, 8))


def row(title, *widgets, tip=""):
    """'Title ........ [widgets]' line used across the panel."""
    w = QWidget()
    w.setToolTip(tip)
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    lay.addWidget(label(title, "key"), 1)
    for x in widgets:
        lay.addWidget(x)
    return w
