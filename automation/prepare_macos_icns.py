"""Render explicit small/full SVG artwork and compile with Apple's iconutil.

Run on macOS outside a filesystem sandbox, then synchronize runtime resources.
Release builds stage the reviewed ICNS; they do not regenerate artwork.
"""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "packaging/icons/macos"


def render(size: int, destination: Path, icon_dir: Path = ICON_DIR) -> None:
    from PySide6 import QtCore, QtGui, QtSvg

    source = icon_dir / ("eidora_icon-small.svg" if size <= 64 else "eidora_icon.svg")
    artwork = source.read_text()
    if size <= 64:
        # Compensate for the system's small-icon material treatment, preserving
        # the established optical horizontal anchor and vertical center.
        scale = 1.28 if size <= 16 else 1.10 if size <= 32 else 1.21
        artwork = re.sub(r"scale\([^)]+\)", f"scale({scale})", artwork, count=1)
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(artwork.encode()))
    if not renderer.isValid():
        raise ValueError(f"Invalid icon SVG: {source}")
    bitmap = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    bitmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(bitmap)
    renderer.render(painter)
    painter.end()
    if not bitmap.save(str(destination), "PNG"):
        raise RuntimeError(f"Could not render {source} at {size}px")


def prepare(icon_dir: Path = ICON_DIR) -> None:
    with tempfile.TemporaryDirectory(prefix="eidora-mac-icons-") as temporary:
        work = Path(temporary)
        iconset = work / "EIDORA.iconset"
        iconset.mkdir()
        for logical in (16, 32, 128, 256, 512):
            for density in (1, 2):
                suffix = "@2x" if density == 2 else ""
                render(logical * density, iconset / f"icon_{logical}x{logical}{suffix}.png", icon_dir)
        compiled = work / "EIDORA.icns"
        subprocess.run(["iconutil", "-c", "icns", "-o", str(compiled), str(iconset)], check=True)
        # Retain this export separately because Pillow cannot decode Apple's
        # ic04 slot. Do not patch the compiler's native ICNS representation table.
        (icon_dir / "eidora_icon-16.png").write_bytes((iconset / "icon_16x16.png").read_bytes())
        (icon_dir / "eidora_icon.icns").write_bytes(compiled.read_bytes())


if __name__ == "__main__":
    prepare()
