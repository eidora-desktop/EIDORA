"""Regenerate simplified Windows/Linux renditions without touching larger artwork."""
from __future__ import annotations

from pathlib import Path
import struct
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def render_small_svg(source: Path, size: int) -> bytes:
    """Keep the optical anchor; give 30–32px marks one more pixel of breathing room."""
    from PySide6 import QtCore, QtGui, QtSvg

    document = ET.parse(source)
    if 24 < size <= 32:
        mark = next((node for node in document.iter() if node.get("id") == "icon-e"), None)
        if mark is not None:
            mark.set("transform", "translate(496 512) scale(0.9) translate(-496 -512) " + mark.get("transform", ""))
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(ET.tostring(document.getroot())))
    if not renderer.isValid():
        raise ValueError(f"Invalid icon SVG: {source}")
    bitmap = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    bitmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(bitmap)
    renderer.render(painter)
    painter.end()
    data = QtCore.QByteArray()
    buffer = QtCore.QBuffer(data)
    buffer.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    if not bitmap.save(buffer, "PNG"):
        raise RuntimeError(f"Could not render {source} at {size}px")
    return bytes(data)


def prepare() -> None:
    icons = ROOT / "packaging/icons"
    linux = icons / "linux/hicolor"
    for logical in (16, 20, 22, 24, 32, 48, 64):
        for density in (1, 2):
            directory = f"{logical}x{logical}" + ("@2" if density == 2 else "")
            (linux / directory / "apps/eidora_icon.png").write_bytes(render_small_svg(
                linux / "scalable/apps/eidora_icon-small.svg", logical * density))
    path = icons / "windows/eidora_icon.ico"
    original = path.read_bytes()
    count = struct.unpack_from("<H", original, 4)[0]
    header = bytearray(original[:6 + count * 16])
    offset, payloads = len(header), []
    for index in range(count):
        entry = 6 + index * 16
        size = header[entry] or 256
        length, start = struct.unpack_from("<II", original, entry + 8)
        data = (render_small_svg(icons / "windows/eidora_icon-small.svg", size)
                if size <= 64 else original[start:start + length])
        struct.pack_into("<II", header, entry + 8, len(data), offset)
        offset += len(data)
        payloads.append(data)
    path.write_bytes(header + b"".join(payloads))


if __name__ == "__main__":
    prepare()
