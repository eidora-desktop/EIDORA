"""Paint small gradient previews into Designer frames, with editable stop handles."""
from PySide6 import QtCore, QtGui, QtWidgets

from shared.color_gradients import sample_gradient


def gradient_image(gradient, width=256):
    colors = sample_gradient(gradient, [i / (width - 1) for i in range(width)])
    pixels = bytes(round(channel * 255) for rgb in colors for channel in rgb)
    # Copy the byte buffer into Qt-owned storage; avoid hundreds of transient
    # QColor wrappers every time a stop moves or a saved appearance is restored.
    return QtGui.QImage(pixels, width, 1, width * 3, QtGui.QImage.Format.Format_RGB888).copy()


class GradientPreview(QtCore.QObject):
    """Direct manipulation of color stops in a Designer-owned frame."""

    stop_selected = QtCore.Signal(int)
    stop_moved = QtCore.Signal(float)
    stop_added = QtCore.Signal(float)
    color_requested = QtCore.Signal(int)
    menu_requested = QtCore.Signal(int, QtCore.QPoint)
    remove_requested = QtCore.Signal()
    editing_finished = QtCore.Signal()

    def __init__(self, frame: QtWidgets.QFrame):
        super().__init__(frame)
        self.frame = frame
        self.gradient = None
        self.selected = 0
        self.dragging = False
        self.image = QtGui.QImage()
        frame.installEventFilter(self)

    def set_gradient(self, gradient, selected=0):
        self.gradient = gradient
        self.selected = selected
        self.image = gradient_image(gradient)
        self.frame.update()

    def gradient_rect(self):
        return QtCore.QRectF(1, 1, max(1, self.frame.width() - 2), self.frame.height() - 25)

    def _marker_polygon(self, index):
        rect = self.gradient_rect()
        position = self.gradient['stops'][index][0]
        # Keep even the selected handle's two-pixel outline inside the ramp edges.
        left, right = rect.left() + 1, rect.right() - 1
        x = max(left, min(right, rect.left() + position * rect.width()))
        y = rect.bottom() + 2
        if index == 0:
            base_left, base_right = x, min(right, x + 14)
        elif index == len(self.gradient['stops']) - 1:
            base_left, base_right = max(left, x - 14), x
        else:
            base_left, base_right = max(left, x - 7), min(right, x + 7)
        return QtGui.QPolygonF([QtCore.QPointF(x, y), QtCore.QPointF(base_left, y + 15),
                               QtCore.QPointF(base_right, y + 15)])

    def _position_at(self, x):
        rect = self.gradient_rect()
        return min(1., max(0., (x - rect.left()) / rect.width()))

    def _marker_at(self, point):
        rect = self.gradient_rect()
        if not rect.bottom() <= point.y() <= rect.bottom() + 21:
            return None
        hits = [i for i in range(len(self.gradient['stops']))
                if self._marker_polygon(i).boundingRect().adjusted(-2, -2, 2, 2).contains(point)]
        if not hits:
            return None
        # Prefer the selected marker when neighboring handles overlap.
        return self.selected if self.selected in hits else min(
            hits, key=lambda i: abs(point.x() - (rect.left() + self.gradient['stops'][i][0] * rect.width())))

    def _paint(self):
        painter = QtGui.QPainter(self.frame)
        rect = self.gradient_rect()
        painter.drawImage(rect, self.image)
        painter.setPen(self.frame.palette().color(QtGui.QPalette.ColorRole.Mid))
        painter.drawRect(rect)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        for i, (_, color) in enumerate(self.gradient['stops']):
            painter.setPen(QtGui.QPen(self.frame.palette().color(QtGui.QPalette.ColorRole.Text),
                                     2 if i == self.selected else 1))
            painter.setBrush(QtGui.QColor(color))
            painter.drawPolygon(self._marker_polygon(i))
        painter.end()

    def eventFilter(self, watched, event):
        if self.gradient is None or self.frame is None:
            return False
        kind = event.type()
        if kind == QtCore.QEvent.Type.Paint:
            self._paint()
            return True
        if kind in (QtCore.QEvent.Type.MouseButtonPress, QtCore.QEvent.Type.MouseButtonDblClick):
            self.frame.setFocus(QtCore.Qt.FocusReason.MouseFocusReason)
            point = event.position()
            index = self._marker_at(point)
            if index is not None:
                self.selected = index
                self.stop_selected.emit(index)
                if event.button() == QtCore.Qt.MouseButton.RightButton:
                    self.dragging = False
                    self.menu_requested.emit(index, self.frame.mapToGlobal(point.toPoint()))
                elif event.button() == QtCore.Qt.MouseButton.LeftButton:
                    self.dragging = kind != QtCore.QEvent.Type.MouseButtonDblClick
                    if not self.dragging:
                        self.color_requested.emit(index)
                return True
            if (kind == QtCore.QEvent.Type.MouseButtonPress
                    and event.button() == QtCore.Qt.MouseButton.LeftButton
                    and self.gradient_rect().contains(point)):
                self.stop_added.emit(self._position_at(point.x()))
                return True
        if kind == QtCore.QEvent.Type.MouseMove and self.dragging:
            self.stop_moved.emit(self._position_at(event.position().x()))
            return True
        if kind == QtCore.QEvent.Type.MouseButtonRelease and self.dragging:
            self.dragging = False
            self.editing_finished.emit()
        if kind == QtCore.QEvent.Type.KeyPress:
            if event.key() in (QtCore.Qt.Key.Key_Delete, QtCore.Qt.Key.Key_Backspace):
                self.remove_requested.emit()
                return True
            if event.key() in (QtCore.Qt.Key.Key_Left, QtCore.Qt.Key.Key_Right):
                direction = -1 if event.key() == QtCore.Qt.Key.Key_Left else 1
                self.stop_moved.emit(self.gradient['stops'][self.selected][0] + direction * .01)
                return True
        return False

    def dispose(self):
        if self.frame is not None:
            self.frame.removeEventFilter(self)
            self.frame = None
