"""Thin solid icons: 24px grid, 1.5px strokes, solid fills only where a shape needs weight."""
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_S = 'fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"'
SVG = {
    "play": '<path d="M8 5.5v13l10-6.5z" fill="currentColor"/>',
    "pause": '<rect x="7" y="5.5" width="3" height="13" rx="1" fill="currentColor"/>'
             '<rect x="14" y="5.5" width="3" height="13" rx="1" fill="currentColor"/>',
    "single": f'<path d="M6 5.5v13" {_S}/><path d="M10 5.5v13l9-6.5z" fill="currentColor"/>',
    "fft": f'<path d="M4 20h16M6 17v-3M10 17V6M14 17v-7M18 17v-2" {_S}/>',
    "xy": f'<ellipse cx="12" cy="12" rx="8.5" ry="4" transform="rotate(-40 12 12)" {_S}/>'
          f'<path d="M4 20h16M4 20V4" {_S}/>',
    "camera": f'<path d="M4 8h3l1.5-2h7L17 8h3v11H4z" {_S}/><circle cx="12" cy="13" r="3.2" {_S}/>',
    "export": f'<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19h14" {_S}/>',
    "rise": f'<path d="M3 18h6l6-12h6" {_S}/>',
    "fall": f'<path d="M3 6h6l6 12h6" {_S}/>',
    "plus": f'<path d="M12 6v12M6 12h12" {_S}/>',
    "minus": f'<path d="M6 12h12" {_S}/>',
    "invert": f'<path d="M4 12c2-6 4-6 6 0s4 6 6 0M18 6v12" {_S}/>',
    "both": f'<path d="M2 18h4l4-12h4l4 12h4" {_S}/>',
    "cursor": f'<path d="M8 4v16M16 4v16M8 12h8" {_S}/><path d="M10.5 10 8 12l2.5 2M13.5 10l2.5 2-2.5 2" {_S}/>',
    "zoom": f'<circle cx="10.5" cy="10.5" r="6" {_S}/><path d="M15 15l5 5M8 10.5h5M10.5 8v5" {_S}/>',
    "hist": f'<path d="M4 4v16M4 7h5M4 10h10M4 13h14M4 16h8M4 19h3" {_S}/>',
    "printer": f'<path d="M7 9V4h10v5M7 17H4v-8h16v8h-3M7 14h10v6H7z" {_S}/>',
    "send": f'<path d="M4 12h14M13 7l5 5-5 5" {_S}/>',
    "chevron": f'<path d="M8 10l4 4 4-4" {_S}/>',
    "wave":f'<path d="M2 12c2.5-7 5-7 7.5 0s5 7 7.5 0 3.5-4 5-4" {_S} stroke-width="2"/>',
}


# App icon (64 grid): black screen, gray graticule, CH1 trace in red, orange trigger marker.
APP = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
       '<rect x="2" y="2" width="60" height="60" rx="13" fill="#000000" stroke="#333333" stroke-width="2.5"/>'
       '<path d="M22 6v52M42 6v52M6 22h52M6 42h52" stroke="#333333" stroke-width="1.5"/>'
       '<path d="M9 32C15 8 20 8 25 32S35 56 41 32 50 13 55 22" fill="none" stroke="#CC0022" '
       'stroke-width="4.5" stroke-linecap="round"/>'
       '<path d="M60 26v12l-7-6z" fill="#FF4500"/></svg>')


def app_pixmap(size):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(APP.encode())).render(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def app_icon():
    ic = QIcon()
    for n in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(app_pixmap(n))
    return ic


def pixmap(name, color, size=18):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{SVG[name]}</svg>'
    svg = svg.replace("currentColor", color)
    pm = QPixmap(size * 2, size * 2)  # 2x for crisp HiDPI rendering
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size * 2, size * 2))
    p.end()
    pm.setDevicePixelRatio(2)
    return pm


def icon(name, color, active=None):
    """Icon with an optional different color when the button is checked."""
    ic = QIcon(pixmap(name, color))
    if active:
        ic.addPixmap(pixmap(name, active), QIcon.Normal, QIcon.On)
    return ic
