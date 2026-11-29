"""Small theme illustrations for the Settings appearance choices."""
from PySide6 import QtCore, QtGui

from shared.qt.icons import tinted_icon_pixmap


# Fixed illustration colors from the approved centered-e previews: canvas,
# title bar, window outline, and monochrome mark.
_COLORS = {
    'light': ('#f6f6f7', '#e4e5e7', '#b7b9bd', '#50565a'),
    'dark': ('#343538', '#48494d', '#74767c', '#e0e2e5'),
}


def appearance_preview(mode: str, size: QtCore.QSize) -> QtGui.QIcon:
    # These are illustrations of the two themes, so their colors stay fixed
    # when the surrounding dialog changes appearance.
    image = QtGui.QPixmap(size * 2)
    image.setDevicePixelRatio(2)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    try:
        for index, theme in enumerate(('light', 'dark') if mode == 'system' else (mode,)):
            canvas, bar, outline, ink = map(QtGui.QColor, _COLORS[theme])
            width, height = size.width(), size.height()
            painter.save()
            if mode == 'system':
                painter.setClipRect(QtCore.QRectF(index * width / 2, 0, width / 2, height))
            window = QtGui.QPainterPath()
            window.addRoundedRect(QtCore.QRectF(1.5, 1.5, width - 3, height - 3), 4, 4)
            painter.fillPath(window, canvas)
            painter.save()
            painter.setClipPath(window, QtCore.Qt.ClipOperation.IntersectClip)
            painter.fillRect(QtCore.QRectF(1, 1, width - 2, 9), bar)
            painter.setPen(QtGui.QPen(outline, 1))
            painter.drawLine(QtCore.QLineF(1, 10, width - 1, 10))
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            dots = QtGui.QColor(ink)
            dots.setAlphaF(.55)
            painter.setBrush(dots)
            for x in (7, 12, 17):
                painter.drawEllipse(QtCore.QPointF(x, 5.5), 1, 1)
            # The shared small e has its own optical padding. Supersample the
            # semantic asset so it stays sharp on both standard and Retina screens.
            extent = min(36, height - 12, width - 12)
            mark = tinted_icon_pixmap('eidora', QtCore.QSize(extent * 2, extent * 2), ink)
            painter.drawPixmap(QtCore.QRectF((width - extent) / 2, 10 + (height - 11 - extent) / 2,
                                            extent, extent), mark, QtCore.QRectF(mark.rect()))
            painter.restore()
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.setPen(QtGui.QPen(outline, 1))
            painter.drawPath(window)
            painter.restore()
    finally:
        painter.end()
    icon = QtGui.QIcon()
    for icon_mode in (QtGui.QIcon.Mode.Normal, QtGui.QIcon.Mode.Active, QtGui.QIcon.Mode.Selected):
        for state in (QtGui.QIcon.State.Off, QtGui.QIcon.State.On):
            icon.addPixmap(image, icon_mode, state)
    return icon
