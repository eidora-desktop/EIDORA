from __future__ import annotations

from copy import deepcopy

from PySide6 import QtCore, QtGui, QtWidgets

from application_settings.gradient_presets_service import GradientPresetsService
from DiscoveryArea.controllers.gradient_preview import GradientPreview, gradient_image
from DiscoveryArea.controllers.color_preset_popup import ColorPresetPopup
from shared.color_gradients import PRESET_GROUPS, custom_copy, preset_gradient, read_gradient, sample_gradient, gradient_value_ticks
from shared.qt.widgets import require_child


class GradientEditorController(QtCore.QObject):
    """Bind the same inline gradient editor to point and border controls."""

    def __init__(self, panel, target, gradient, on_change, *, presets_service=None,
                 presets_changed=lambda: None):
        super().__init__(panel)
        self.widget = panel
        self._change_callback = on_change
        self._presets_service = presets_service if presets_service is not None else GradientPresetsService()
        self._presets_changed = presets_changed
        self._custom_presets = {}
        self._drag_changed = False
        self._connections = []
        self._selected = 0
        self._value_range = None
        self._integer_values = False
        self.gradient = self._editable_gradient(gradient)
        self._source_preset_id = self.gradient.get('preset_id')
        self.presets = require_child(panel, QtWidgets.QComboBox, f"combo_{target}_gradient_presets")
        self.reverse = require_child(panel, QtWidgets.QToolButton, f"button_{target}_gradient_reverse")
        self.save = require_child(panel, QtWidgets.QToolButton, f"button_{target}_gradient_save")
        self.editor = GradientPreview(require_child(panel, QtWidgets.QFrame, f"frame_{target}_gradient_preview"))
        self._value_labels = [require_child(panel, QtWidgets.QLabel, f"label_{target}_gradient_{position}_value")
                              for position in ('start', 'middle', 'end')]
        self._stop_menu = QtWidgets.QMenu(panel)
        self._remove_action = self._stop_menu.addAction("Remove stop")
        self._icons_loaded = False
        self._preset_view = self.presets.view()
        self.presets.installEventFilter(self)
        self._preset_view.installEventFilter(self)
        self._populate_presets()
        self.refresh_custom_presets()
        self.popup = ColorPresetPopup(
            require_child(panel, QtWidgets.QToolButton, f"button_{target}_gradient_picker"),
            self.presets, self._prepare_popup)
        self._connect(self.presets.activated, self._select_preset)
        self._connect(self.reverse.clicked, self._reverse)
        self._connect(self.save.clicked, self._save_gradient)
        self._connect(self.editor.stop_selected, self._select_stop)
        self._connect(self.editor.stop_moved, self._move_stop)
        self._connect(self.editor.stop_added, self._add_stop)
        self._connect(self.editor.color_requested, self._request_color)
        self._connect(self.editor.menu_requested, self._show_stop_menu)
        self._connect(self.editor.remove_requested, self._remove_stop)
        self._connect(self._remove_action.triggered, self._remove_stop)
        self._connect(self.editor.editing_finished, self._finish_drag)
        self._refresh()

    def _prepare_popup(self):
        self.refresh_custom_presets()
        self._ensure_preset_icons()

    def set_value_range(self, value_range, *, integer_values=False):
        self._value_range = value_range
        self._integer_values = integer_values
        self._refresh_value_labels()

    def _refresh_value_labels(self):
        ticks = gradient_value_ticks(self.gradient, self._value_range)
        for label, value in zip(self._value_labels, ticks or (None, None, None)):
            if value is None:
                label.setText('—')
                label.setToolTip("No numeric range available for this projection")
            elif self._integer_values:
                # Only presentation is rounded; the gradient keeps its exact scale.
                text = str(round(value))
                label.setText(text)
                label.setToolTip(text)
            else:
                label.setText(f'{value:.6g}')
                label.setToolTip(f'{value:.15g}')

    def set_gradient(self, gradient):
        """Restore saved state without publishing a user edit."""
        self.editor.dragging = False
        self._drag_changed = False
        self.gradient = self._editable_gradient(gradient)
        self._source_preset_id = self.gradient.get('preset_id')
        self._selected = 0
        self._refresh()

    @staticmethod
    def _editable_gradient(gradient):
        gradient = read_gradient({'gradient': gradient})
        if gradient['kind'] == 'matplotlib':
            # Keep the exact lookup until the first stop edit. Nine sampled
            # handles make the preset immediately editable without a copy step.
            gradient['stops'] = custom_copy(gradient)['stops']
        elif gradient['reverse']:
            gradient['stops'] = [[round(1 - position, 8), color]
                                 for position, color in reversed(gradient['stops'])]
            gradient['reverse'] = False
        return gradient

    def _connect(self, signal, slot):
        signal.connect(slot)
        self._connections.append((signal, slot))

    def _populate_presets(self):
        self.presets.setIconSize(QtCore.QSize(72, 14))
        for category, names in PRESET_GROUPS.items():
            if self.presets.count():
                self.presets.insertSeparator(self.presets.count())
            self.presets.addItem(category.title())
            self.presets.model().item(self.presets.count() - 1).setEnabled(False)
            for name in names:
                self.presets.addItem(name, name)
        self._custom_start = self.presets.count()
        self._append_custom_presets()

    def _append_custom_presets(self):
        self.presets.insertSeparator(self.presets.count())
        self.presets.addItem('Custom')
        self.presets.model().item(self.presets.count() - 1).setEnabled(False)
        for identifier, (label, gradient) in self._custom_presets.items():
            key = f'custom:{identifier}'
            self.presets.addItem(label, key)
            if self._icons_loaded:
                self.presets.setItemIcon(self.presets.count() - 1, self._preset_icon(gradient))

    def refresh_custom_presets(self):
        try:
            presets = self._presets_service.list_presets()
        except OSError as exc:
            self.presets.setToolTip(f'Could not read custom gradients: {exc}')
            return
        if presets == self._custom_presets:
            return
        self._custom_presets = presets
        with QtCore.QSignalBlocker(self.presets):
            while self.presets.count() > self._custom_start:
                self.presets.removeItem(self._custom_start)
            self._append_custom_presets()
            self._refresh()

    def eventFilter(self, watched, event):
        if watched is self.presets and event.type() == QtCore.QEvent.Type.Paint:
            # Keep icons in the popup model, but draw only the name in the
            # collapsed control using the active platform's combobox style.
            option = QtWidgets.QStyleOptionComboBox()
            self.presets.initStyleOption(option)
            option.currentIcon = QtGui.QIcon()
            if self.presets.currentIndex() < 0:
                option.currentText = self.presets.placeholderText()
                option.palette.setBrush(QtGui.QPalette.ColorRole.ButtonText,
                    option.palette.brush(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.ButtonText))
            painter = QtWidgets.QStylePainter(self.presets)
            painter.drawComplexControl(QtWidgets.QStyle.ComplexControl.CC_ComboBox, option)
            painter.drawControl(QtWidgets.QStyle.ControlElement.CE_ComboBoxLabel, option)
            painter.end()
            return True
        if ((watched is self.presets and event.type() in (QtCore.QEvent.Type.MouseButtonPress, QtCore.QEvent.Type.KeyPress))
                or (watched is self._preset_view and event.type() == QtCore.QEvent.Type.Show)):
            self.refresh_custom_presets()
            self._ensure_preset_icons()
        return False

    def _ensure_preset_icons(self):
        if self._icons_loaded:
            return
        for index in range(self.presets.count()):
            name = self.presets.itemData(index)
            if name:
                self.presets.setItemIcon(index, self._preset_icon(self._preset_gradient(name)))
        self._icons_loaded = True

    @staticmethod
    def _preset_icon(gradient):
        # Keep the swatch 64 px wide, with 8 px of space before its label.
        pixmap = QtGui.QPixmap(72, 14)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.drawImage(0, 0, gradient_image(gradient).scaled(64, 14))
        painter.end()
        return QtGui.QIcon(pixmap)

    def _preset_gradient(self, key):
        if key.startswith('custom:'):
            return self._custom_presets[key.removeprefix('custom:')][1]
        return dict(preset_gradient(key), category='sequential')

    def _select_preset(self, index):
        name = self.presets.itemData(index)
        if not name:
            return
        # Categories organize colors here; new selections span the numeric
        # range. Existing saved center/period mappings survive opening/editing.
        self.gradient = self._editable_gradient(self._preset_gradient(name))
        self._source_preset_id = self.gradient.get('preset_id')
        self._selected = 0
        self._refresh()
        self._publish()

    def _refresh(self):
        self.editor.set_gradient(self.gradient, self._selected)
        self._refresh_value_labels()
        name = self.gradient['name'] if self.gradient['kind'] == 'matplotlib' else None
        source = self._custom_presets.get(self._source_preset_id)
        matches_source = False
        if source is not None:
            current = dict(self.gradient)
            saved = self._editable_gradient(source[1])
            current.pop('preset_id', None)
            saved.pop('preset_id', None)
            matches_source = current == saved
            name = f'custom:{self._source_preset_id}' if matches_source else None
        self.save.setEnabled(not matches_source)
        self.presets.setCurrentIndex(self.presets.findData(name) if name else -1)
        if name and self.presets.itemIcon(self.presets.currentIndex()).isNull():
            self.presets.setItemIcon(self.presets.currentIndex(), self._preset_icon(self._preset_gradient(name)))
        if hasattr(self, 'popup'):
            self.popup.refresh_tooltip()

    def _save_gradient(self):
        from DiscoveryArea.controllers.gradient_save_dialog_controller import GradientSaveDialogController

        saved = GradientSaveDialogController(
            self._presets_service, deepcopy(self.gradient), source_preset_id=self._source_preset_id).exec()
        if saved is not None:
            self.gradient = self._editable_gradient(saved)
            self._source_preset_id = saved['preset_id']
            self.refresh_custom_presets()
            self._presets_changed()
            self._refresh()
            self._publish()

    def _make_custom(self):
        self.gradient.pop('preset_id', None)
        self.gradient.update(kind='custom', name='Custom', reverse=False)

    def _select_stop(self, index):
        self._selected = index
        self._refresh()

    def _move_stop(self, position):
        stops = self.gradient['stops']
        low = stops[self._selected - 1][0] + .0001 if self._selected else 0.
        high = stops[self._selected + 1][0] - .0001 if self._selected + 1 < len(stops) else 1.
        position = round(max(low, min(high, position)), 8)
        if position != stops[self._selected][0]:
            self._make_custom()
            stops[self._selected][0] = position
            self._refresh()
            self._publish()

    def _add_stop(self, position):
        position = round(min(1., max(0., position)), 8)
        stops = self.gradient['stops']
        for index, (existing, _) in enumerate(stops):
            if abs(position - existing) < .0001:
                self._select_stop(index)
                return
        rgb = sample_gradient(self.gradient, [position])[0]
        self._make_custom()
        stops.append([position, QtGui.QColor.fromRgbF(*rgb).name()])
        stops.sort()
        self._selected = next(i for i, stop in enumerate(stops) if stop[0] == position)
        self._refresh()
        self._publish()

    def _request_color(self, index):
        self._selected = index
        QtCore.QTimer.singleShot(0, self, self._choose_color)

    def _choose_color(self):
        if self.widget is None:
            return
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.gradient['stops'][self._selected][1]), self.widget, "Stop Color")
        if color.isValid() and color.name() != self.gradient['stops'][self._selected][1]:
            self._make_custom()
            self.gradient['stops'][self._selected][1] = color.name()
            self._refresh()
            self._publish()

    def _show_stop_menu(self, index, position):
        self._selected = index
        self._remove_action.setEnabled(len(self.gradient['stops']) > 2)
        self._stop_menu.popup(position)

    def _remove_stop(self):
        if len(self.gradient['stops']) > 2:
            self._make_custom()
            self.gradient['stops'].pop(self._selected)
            self._selected = min(self._selected, len(self.gradient['stops']) - 1)
            self._refresh()
            self._publish()

    def _reverse(self):
        self.gradient.pop('preset_id', None)
        self.gradient['stops'] = [[round(1 - position, 8), color]
                                 for position, color in reversed(self.gradient['stops'])]
        if self.gradient['kind'] == 'matplotlib':
            self.gradient['reverse'] = not self.gradient['reverse']
        self._selected = len(self.gradient['stops']) - 1 - self._selected
        self._refresh()
        self._publish()

    def _publish(self):
        self._drag_changed = self.editor.dragging
        self._change_callback(read_gradient({'gradient': deepcopy(self.gradient)}))

    def _finish_drag(self):
        if self._drag_changed:
            self._publish()

    def dispose(self):
        if self.widget is None:
            return
        for signal, slot in self._connections:
            signal.disconnect(slot)
        self._connections.clear()
        self.popup.dispose()
        self.presets.removeEventFilter(self)
        self._preset_view.removeEventFilter(self)
        self.editor.dispose()
        self._stop_menu.close()
        self._change_callback = None
        self._presets_changed = None
        self.widget = None
