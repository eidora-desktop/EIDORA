"""Expose an existing grouped preview combo through a compact swatch button."""
from PySide6 import QtCore


class ColorPresetPopup(QtCore.QObject):
    def __init__(self, button, combo, prepare):
        super().__init__(button)
        self.button = button
        self.combo = combo
        self._prepare = prepare
        combo.hide()
        button.clicked.connect(self.open)
        combo.currentIndexChanged.connect(self.refresh_tooltip)
        self.refresh_tooltip()

    def refresh_tooltip(self):
        name = self.combo.currentText() or self.combo.placeholderText()
        self.button.setToolTip(f"Choose colors… ({name})")

    def open(self):
        self._prepare()
        # Keep Qt's grouped model, preview delegate, tooltips, scrolling and
        # keyboard selection. Only its collapsed name is replaced by a button.
        self.combo.move(self.button.mapTo(self.combo.parentWidget(), QtCore.QPoint()))
        self.combo.resize(self.button.size())
        view = self.combo.view()
        view.setMinimumWidth(max(200, view.sizeHintForColumn(0) + 24))
        self.combo.showPopup()

    def dispose(self):
        self.combo.hidePopup()
        self.button.clicked.disconnect(self.open)
        self.combo.currentIndexChanged.disconnect(self.refresh_tooltip)
        self._prepare = None
