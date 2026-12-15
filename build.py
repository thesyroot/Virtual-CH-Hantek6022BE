"""Build everything into dist/:
  VirtualOsc/                 folder build (source of the installer)
  VirtualOsc-Portable.exe     single-file portable exe (settings in VirtualOsc.ini beside it)
  VirtualOsc-<ver>.msi        installer (needs WiX 5: dotnet tool install --global wix --version 5.0.2)
"""
import io
import os
import shutil
import subprocess

import PyInstaller.__main__
from PIL import Image

from virtual_osc import __version__

ROOT = os.path.dirname(os.path.abspath(__file__))
ICO = os.path.join(ROOT, "build", "app.ico")


def make_icon():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer
    from PySide6.QtGui import QGuiApplication
    from virtual_osc.icons import app_pixmap
    _app = QGuiApplication.instance() or QGuiApplication([])
    imgs = []
    for n in (16, 24, 32, 48, 64, 128, 256):  # each size rendered on its own grid, not downscaled
        buf = QBuffer()
        buf.open(QBuffer.ReadWrite)
        app_pixmap(n).save(buf, "PNG")
        imgs.append(Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA"))
    os.makedirs(os.path.dirname(ICO), exist_ok=True)
    imgs[-1].save(ICO, sizes=[i.size for i in imgs], append_images=imgs[:-1])


def pyinstaller(name, *extra):
    PyInstaller.__main__.run([
        "run.py", "--name", name, "--noconfirm", "--windowed", "--icon", ICO, *extra,
        "--add-data", f"{ROOT}/virtual_osc/firmware{os.pathsep}virtual_osc/firmware",
        "--collect-binaries", "libusb_package",
        "--paths", ".",
        "--hidden-import", "PySide6.QtOpenGL", "--hidden-import", "PySide6.QtOpenGLWidgets",  # pyqtgraph imports these dynamically
        # pyqtgraph can import any Qt binding; ship only PySide6
        *[a for m in ("PyQt5", "PyQt6", "PySide2") for a in ("--exclude-module", m)],
    ])


def msi():
    if not shutil.which("wix"):
        print("WiX no encontrado: se omite el .msi (dotnet tool install --global wix --version 5.0.2)")
        return
    out = os.path.join(ROOT, "dist", f"VirtualOsc-{__version__}.msi")
    subprocess.run(["wix", "build", os.path.join(ROOT, "installer", "VirtualOsc.wxs"), "-arch", "x64",
                    "-d", f"Version={__version__}", "-d", f"Dist={ROOT}\\dist\\VirtualOsc", "-d", f"Icon={ICO}",
                    "-pdbtype", "none", "-o", out], check=True)
    print("MSI:", out)


if __name__ == "__main__":
    os.chdir(ROOT)
    make_icon()
    pyinstaller("VirtualOsc")
    pyinstaller("VirtualOsc-Portable", "--onefile")
    msi()
