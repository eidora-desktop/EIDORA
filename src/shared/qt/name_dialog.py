"""Compact naming popover; callers supply names from the relevant scope."""
from __future__ import annotations

from collections.abc import Callable, Iterable

from PySide6 import QtCore, QtGui, QtWidgets

from shared.naming import name_error, name_key
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import require_child


class NameDialogController(QtCore.QObject):
    def __init__(
        self,
        title: str,
        *,
        text: str = "",
        accept_text: str = "Save",
        existing_names: Iterable[str] | Callable[[], Iterable[str]] = (),
        overwrite_existing: bool = False,
        normalize: Callable[[str], str] = name_key,
        anchor: QtCore.QPoint | None = None,
        validate: Callable[[str], str] | None = None,
        on_accept: Callable[[str], str | None] | None = None,
        options: QtWidgets.QWidget | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__()
        # Only persistent, modeless prompts supply a QWidget parent.
        self.dialog = load_ui("shared.qt", "ui/name_dialog.ui", parent)
        self.dialog.setWindowTitle(title)
        self.dialog.setWindowFlags(
            QtCore.Qt.WindowType.Popup | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.NoDropShadowWindowHint
        )
        # Only the outer margin is translucent; the Designer frame and input
        # retain their opaque themed backgrounds.
        self.dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self._box = require_child(self.dialog, QtWidgets.QFrame, "frame_name_box")
        self._shadow = QtWidgets.QGraphicsDropShadowEffect(self._box)
        self._shadow.setBlurRadius(18)
        self._shadow.setOffset(0, 2)
        self._box.setGraphicsEffect(self._shadow)
        self._update_shadow_color()
        self._box.installEventFilter(self)
        self.dialog.setAccessibleName(title)
        self._requested_anchor = anchor
        self._anchor = QtCore.QPoint()
        self._window_bounds = QtCore.QRect()
        self.dialog.installEventFilter(self)
        self.edit = require_child(self.dialog, QtWidgets.QLineEdit, "edit_name")
        self.warning = require_child(self.dialog, QtWidgets.QLabel, "label_name_error")
        self.buttons = require_child(self.dialog, QtWidgets.QDialogButtonBox, "button_box_name")
        self.accept_button = self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self.accept_button.setText(accept_text)
        self._accept_text = accept_text
        self._overwrite_existing = overwrite_existing
        self.accept_button.setDefault(True)
        name_label = require_child(self.dialog, QtWidgets.QLabel, "label_name")
        name_label.setBuddy(self.edit)
        panel = require_child(self.dialog, QtWidgets.QWidget, "panel_options")
        if options is not None:
            panel.layout().addWidget(options)
        panel.setVisible(options is not None)
        # Keep an empty second row when there are no feature options or warnings.
        warning_policy = self.warning.sizePolicy()
        warning_policy.setRetainSizeWhenHidden(options is None)
        self.warning.setSizePolicy(warning_policy)
        self._validator = validate
        self._on_accept = on_accept
        self._existing_names = existing_names if callable(existing_names) else tuple(existing_names)
        self._normalize = normalize
        self.edit.setText(text)
        self.edit.textChanged.connect(self.validate)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.dialog.reject)
        self.validate()

    def validate(self) -> bool:
        name = self.edit.text().strip()
        names = self._existing_names() if callable(self._existing_names) else self._existing_names
        names = tuple(names)
        overwrite = self._overwrite_existing and any(self._normalize(name) == self._normalize(existing)
                                                     for existing in names)
        error = name_error(name, () if self._overwrite_existing else names, normalize=self._normalize)
        if name and not error and self._validator is not None:
            error = self._validator(name)
        message = error or ('Overwrite this preset or rename' if overwrite else '')
        self.warning.setText(message)
        self.warning.setVisible(bool(name) and bool(message))
        self.accept_button.setText('Overwrite' if overwrite and not error else self._accept_text)
        self.accept_button.setEnabled(not error)
        return not error

    def _accept(self) -> None:
        # Recheck against current feature state, even if no text changed.
        if not self.validate():
            return
        if self._on_accept is not None:
            error = self._on_accept(self.edit.text().strip())
            if error:
                self.warning.setText(error)
                self.warning.show()
                return
        self.dialog.accept()

    def show(self) -> None:
        self._prepare_to_show()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        self.edit.setFocus()
        self.edit.selectAll()

    def exec(self) -> tuple[str, bool]:
        self._prepare_to_show()
        try:
            accepted = self.dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
            return (self.edit.text().strip(), True) if accepted else ("", False)
        finally:
            self.dispose()

    def dispose(self) -> None:
        self.dialog.removeEventFilter(self)
        self._box.removeEventFilter(self)
        self.edit.textChanged.disconnect(self.validate)
        self.buttons.accepted.disconnect(self._accept)
        self.buttons.rejected.disconnect(self.dialog.reject)
        self._validator = self._on_accept = None
        self._existing_names = ()
        self.dialog.close()

    def _prepare_to_show(self) -> None:
        self._anchor = (
            QtCore.QPoint(self._requested_anchor)
            if self._requested_anchor is not None else QtGui.QCursor.pos()
        )
        # Capture geometry, not ownership: short-lived prompts remain unparented.
        source = self.dialog.parentWidget() or QtWidgets.QApplication.activeWindow()
        self._window_bounds = QtCore.QRect()
        if source is not None and source.window() is not self.dialog:
            window = source.window()
            self._window_bounds = QtCore.QRect(window.mapToGlobal(QtCore.QPoint()), window.size())
        self.validate()
        self.dialog.adjustSize()
        self._position()
        self.edit.setFocus()
        self.edit.selectAll()

    def _position(self, *, center_on_click: bool = True) -> None:
        screen = QtGui.QGuiApplication.screenAt(self._anchor) or self.dialog.screen()
        available = screen.availableGeometry()
        width, height = self.dialog.width(), self.dialog.height()
        bounds = available.intersected(self._window_bounds)
        # A very small or partly off-screen window must not clip the controls.
        horizontal = bounds if bounds.width() >= width else available
        vertical = bounds if bounds.height() >= height else available
        # Center only when opening. Feedback/button changes may resize the box;
        # keep its top-left corner unless growth would cross a window/screen edge.
        if center_on_click:
            x, y = self._anchor.x() - width // 2, self._anchor.y() - height // 2
        else:
            x, y = self.dialog.x(), self.dialog.y()
        x = max(horizontal.left(), min(x, horizontal.right() - width + 1))
        y = max(vertical.top(), min(y, vertical.bottom() - height + 1))
        self.dialog.move(x, y)

    def _update_shadow_color(self) -> None:
        dark = self._box.palette().color(QtGui.QPalette.ColorRole.Window).lightness() < 128
        self._shadow.setColor(QtGui.QColor(0, 0, 0, 130 if dark else 75))

    def eventFilter(self, watched, event) -> bool:
        if watched is self._box and event.type() == QtCore.QEvent.Type.PaletteChange:
            self._update_shadow_color()
        if watched is self.dialog:
            if event.type() == QtCore.QEvent.Type.Show:
                self._position()
            elif event.type() == QtCore.QEvent.Type.Resize and self.dialog.isVisible():
                self._position(center_on_click=False)
            elif event.type() == QtCore.QEvent.Type.MouseButtonPress:
                if not self._box.geometry().contains(event.position().toPoint()):
                    self.dialog.reject()
                    return True
        return super().eventFilter(watched, event)


def prompt_name(
    title: str,
    *,
    text: str = "",
    accept_text: str = "Save",
    existing_names: Iterable[str] | Callable[[], Iterable[str]] = (),
    normalize: Callable[[str], str] = name_key,
    anchor: QtCore.QPoint | None = None,
    validate: Callable[[str], str] | None = None,
) -> tuple[str, bool]:
    """Ask at the click for a unique name; omit the renamed item from names."""
    return NameDialogController(
        title, text=text, accept_text=accept_text, validate=validate,
        existing_names=existing_names, normalize=normalize, anchor=anchor,
    ).exec()
