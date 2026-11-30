"""Shared soft shadow for opaque frames inside translucent popup margins."""
from PySide6 import QtCore, QtGui, QtWidgets


class OverlayShadow(QtWidgets.QGraphicsDropShadowEffect):
    def __init__(self, frame: QtWidgets.QWidget) -> None:
        super().__init__(frame)
        self._frame = frame
        self.setBlurRadius(18)
        self.setOffset(0, 2)
        frame.setGraphicsEffect(self)
        frame.installEventFilter(self)
        self._update_color()

    def _update_color(self) -> None:
        dark = self._frame.palette().color(QtGui.QPalette.ColorRole.Window).lightness() < 128
        self.setColor(QtGui.QColor(0, 0, 0, 130 if dark else 75))

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QtCore.QEvent.Type.PaletteChange:
            self._update_color()
        return super().eventFilter(watched, event)
