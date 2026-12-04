"""Aspect-preserving thumbnails in consistently sized square slots."""
from PySide6 import QtCore, QtGui


def square_thumbnail(pixmap: QtGui.QPixmap, size: int) -> QtGui.QPixmap:
    size = max(1, int(size))
    result = QtGui.QPixmap(size, size)
    # Translucent neutral padding remains visible on light and dark row colors.
    result.fill(QtGui.QColor(128, 128, 128, 128))
    fitted = pixmap.scaled(
        size, size,
        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
        QtCore.Qt.TransformationMode.SmoothTransformation,
    )
    painter = QtGui.QPainter(result)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Source)
    painter.drawPixmap((size - fitted.width()) // 2, (size - fitted.height()) // 2, fitted)
    painter.end()
    return result
