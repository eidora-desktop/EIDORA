"""Categorical palette choices with a separate section for custom palettes."""
from PySide6 import QtCore, QtGui, QtWidgets

from DiscoveryArea.palettes import PALETTES
from DiscoveryArea.controllers.color_preset_popup import ColorPresetPopup


class PalettePickerController(QtCore.QObject):
    def __init__(self, combo: QtWidgets.QComboBox, on_selected, *, palettes=None, on_open=lambda: None,
                 button=None):
        super().__init__(combo)
        self.palettes = palettes if palettes is not None else dict(PALETTES)
        self._on_open = on_open
        self.combo = combo
        self._on_selected = on_selected
        self._count = 0
        self._view = combo.view()
        self._viewport = self._view.viewport()
        combo.setIconSize(QtCore.QSize(100, 14))
        combo.installEventFilter(self)
        self._viewport.installEventFilter(self)
        for identifier, entry in self.palettes.items():
            if entry['category'] != 'Custom':
                combo.addItem(f"{entry['label']} ({len(entry['colors'])})", identifier)
        combo.insertSeparator(combo.count())
        combo.addItem('Custom')
        combo.model().item(combo.count() - 1).setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
        for identifier, entry in self.palettes.items():
            if entry['category'] == 'Custom':
                combo.addItem(f"{entry['label']} ({len(entry['colors'])})", identifier)
        combo.activated.connect(self._select)
        self._refresh_icons()
        self.refresh([])
        self.popup = ColorPresetPopup(button, combo, self._on_open) if button is not None else None

    def reload_custom(self):
        with QtCore.QSignalBlocker(self.combo):
            heading = next(i for i in range(self.combo.count()) if self.combo.itemText(i) == 'Custom')
            while self.combo.count() > heading + 1:
                self.combo.removeItem(self.combo.count() - 1)
            for identifier, entry in self.palettes.items():
                if entry['category'] == 'Custom':
                    self.combo.addItem(f"{entry['label']} ({len(entry['colors'])})", identifier)
        self._refresh_icons()

    def _refresh_icons(self):
        for index in range(self.combo.count()):
            entry = self.palettes.get(self.combo.itemData(index))
            if entry is None:
                continue
            colors = entry['colors']
            pixmap = QtGui.QPixmap(100, 14)
            pixmap.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(pixmap)
            for position, color in enumerate(colors[:5]):
                painter.fillRect(position * 14, 0, 14, 14, QtGui.QColor(color))
            if len(colors) > 5:
                painter.setFont(self.combo.font())
                painter.setPen(self.combo.palette().color(QtGui.QPalette.ColorRole.Text))
                painter.drawText(QtCore.QRect(73, 0, 19, 14), QtCore.Qt.AlignmentFlag.AlignCenter, '...')
            painter.end()
            icon = QtGui.QIcon(pixmap)
            icon.addPixmap(pixmap, QtGui.QIcon.Mode.Disabled)
            self.combo.setItemIcon(index, icon)

    def refresh(self, colors, preferred_id=None):
        self._count = len(colors)
        selected = -1
        for index in range(self.combo.count()):
            identifier = self.combo.itemData(index)
            entry = self.palettes.get(identifier)
            if entry is None:
                continue
            capacity = len(entry['colors'])
            item = self.combo.model().item(index)
            enabled = 0 < self._count <= capacity
            item.setEnabled(enabled)
            tooltip = ''
            if self._count > capacity:
                tooltip = f'This palette has {capacity} colors; {self._count} are needed'
            item.setToolTip(tooltip)
            if enabled and colors and (len(set(colors)) == len(colors) or (entry['category'] == 'Custom' and identifier == preferred_id)):
                matches = set(colors).issubset(entry['colors'])
                if matches and (identifier == preferred_id or (not preferred_id and selected < 0)):
                    selected = index
        with QtCore.QSignalBlocker(self.combo):
            self.combo.setCurrentIndex(selected)
        self.combo.setToolTip(self.combo.itemData(selected, QtCore.Qt.ItemDataRole.ToolTipRole)
                              if selected >= 0 else '')
        # Native combo popups otherwise use the narrow collapsed width.
        self._view.setMinimumWidth(max(self.combo.width(), self._view.sizeHintForColumn(0) + 24))
        if getattr(self, 'popup', None) is not None:
            self.popup.refresh_tooltip()

    def _select(self, index):
        identifier = self.combo.itemData(index)
        entry = self.palettes.get(identifier)
        if entry and self.combo.model().item(index).isEnabled() and 0 < self._count <= len(entry['colors']):
            self._on_selected(identifier)

    def eventFilter(self, watched, event):
        if watched is self.combo and event.type() in (QtCore.QEvent.Type.MouseButtonPress, QtCore.QEvent.Type.KeyPress):
            self._on_open()
        if watched is self.combo and event.type() == QtCore.QEvent.Type.Paint:
            # Match the gradient picker: preview icons belong to the popup;
            # the collapsed control uses the native name-only combo label.
            option = QtWidgets.QStyleOptionComboBox()
            self.combo.initStyleOption(option)
            option.currentIcon = QtGui.QIcon()
            entry = self.palettes.get(self.combo.currentData())
            if entry is not None:
                option.currentText = entry['label']
            if self.combo.currentIndex() < 0:
                option.currentText = self.combo.placeholderText()
                option.palette.setBrush(QtGui.QPalette.ColorRole.ButtonText,
                    option.palette.brush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.ButtonText))
            painter = QtWidgets.QStylePainter(self.combo)
            painter.drawComplexControl(QtWidgets.QStyle.ComplexControl.CC_ComboBox, option)
            painter.drawControl(QtWidgets.QStyle.ControlElement.CE_ComboBoxLabel, option)
            painter.end()
            return True
        if watched is self.combo and event.type() in (QtCore.QEvent.Type.PaletteChange, QtCore.QEvent.Type.FontChange):
            self._refresh_icons()
        # Compare retained QObject identities. Asking the view for its viewport
        # during native child teardown can access a partially destroyed view.
        if event.type() == QtCore.QEvent.Type.ToolTip and watched is self._viewport:
            index = self._view.indexAt(event.pos())
            text = index.data(QtCore.Qt.ItemDataRole.ToolTipRole)
            if text:
                QtWidgets.QToolTip.showText(event.globalPos(), text, self._view)
                return True
        return False

    def dispose(self):
        if self.popup is not None:
            self.popup.dispose()
        self.combo.activated.disconnect(self._select)
        self.combo.removeEventFilter(self)
        self._viewport.removeEventFilter(self)
