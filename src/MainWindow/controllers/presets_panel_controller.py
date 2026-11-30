"""Browse preset types across projects; filesystem work stays off Qt."""
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from application_settings.presets_service import PRESET_TYPES, PresetsService
from shared.qt.background_tasks import BackgroundTasks
from shared.qt.item_views import configure_checkable_item_view
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import require_child


_CURRENT_PROJECT_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
_GRADIENT_ROLE = QtCore.Qt.ItemDataRole.UserRole + 2


class _PresetItemDelegate(QtWidgets.QStyledItemDelegate):
    """Roomy rows and palette-aware project headers, with native checkboxes."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), 48 if index.data(_CURRENT_PROJECT_ROLE) else 34))
        return size

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if not index.parent().isValid():
            option.backgroundBrush = QtGui.QBrush(option.palette.color(QtGui.QPalette.ColorRole.AlternateBase))
            if index.column() == 1:
                option.palette.setColor(QtGui.QPalette.ColorRole.Text,
                                        option.palette.color(QtGui.QPalette.ColorRole.PlaceholderText))

    def paint(self, painter, option, index):
        if index.column() == 0 and index.data(_CURRENT_PROJECT_ROLE):
            styled = QtWidgets.QStyleOptionViewItem(option)
            self.initStyleOption(styled, index)
            title, styled.text = styled.text, ''
            style = styled.widget.style()
            style.drawControl(QtWidgets.QStyle.ControlElement.CE_ItemViewItem, styled, painter, styled.widget)
            rect = style.subElementRect(QtWidgets.QStyle.SubElement.SE_ItemViewItemText, styled, styled.widget)
            painter.save()
            painter.setClipRect(rect)
            painter.setFont(styled.font)
            painter.setPen(styled.palette.color(QtGui.QPalette.ColorRole.Text))
            painter.drawText(rect.adjusted(0, 0, 0, -rect.height() // 2),
                             QtCore.Qt.AlignmentFlag.AlignVCenter, styled.fontMetrics.elidedText(
                                 title, QtCore.Qt.TextElideMode.ElideRight, rect.width()))
            font = QtGui.QFont(styled.font)
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(styled.palette.color(QtGui.QPalette.ColorRole.PlaceholderText))
            painter.drawText(rect.adjusted(0, rect.height() // 2, 0, 0),
                             QtCore.Qt.AlignmentFlag.AlignVCenter, 'Current project')
            painter.restore()
        else:
            super().paint(painter, option, index)
        preview = index.data(_GRADIENT_ROLE)
        if isinstance(preview, QtGui.QImage):
            rect = QtCore.QRectF(option.rect.right() - 90, option.rect.center().y() - 6, 84, 12)
            painter.drawImage(rect, preview)


class PresetsPanelController(QtCore.QObject):
    def __init__(self, dialog, projects, *, current_project=None, changed=lambda project: None,
                 required_paths=lambda project: (), busy_changed=lambda busy: None):
        super().__init__(dialog)
        self.dialog = dialog
        self.service = PresetsService(projects)
        self._current_project = current_project
        self._changed = changed
        self._required_paths = required_paths
        self._busy_changed = busy_changed
        self._revision = 0
        self._started = False
        self._disposed = False
        self._deleting = False
        self._loading = False
        self._connections = []
        self.pages = require_child(dialog, QtWidgets.QStackedWidget, 'stack_preset_types')
        self._types = (*PRESET_TYPES, ('gradients', 'Custom gradients'))
        self._type_buttons = {}
        self.trees = {}
        for index, (kind, _) in enumerate(self._types):
            button = require_child(dialog, QtWidgets.QPushButton, f'button_presets_{kind}')
            self._type_buttons[kind] = button
            self._connect(button.clicked, lambda checked, index=index: self.pages.setCurrentIndex(index))
            name = 'tree_presets' if kind == 'appearance' else f'tree_presets_{kind}'
            tree = require_child(dialog, QtWidgets.QTreeWidget, name)
            self.trees[kind] = tree
            configure_checkable_item_view(tree)
            tree.setItemDelegate(_PresetItemDelegate(tree))
            header = tree.header()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            self._connect(tree.itemChanged, self._selection_changed)
        self.status = require_child(dialog, QtWidgets.QLabel, 'label_presets_status')
        self.selection = require_child(dialog, QtWidgets.QLabel, 'label_preset_selection')
        self.delete_button = require_child(dialog, QtWidgets.QPushButton, 'button_delete_presets')
        self.clear_button = require_child(dialog, QtWidgets.QPushButton, 'button_clear_preset_selection')
        self._tasks = BackgroundTasks(dialog)
        self._connect(self._tasks.finished, self._finished)
        self._connect(self._tasks.failed, self._failed)
        self._connect(self.pages.currentChanged, self._type_changed)
        self._connect(self.delete_button.clicked, self._delete)
        self._connect(self.clear_button.clicked, self._clear_selection)
        self.pages.setCurrentIndex(0)
        self._type_changed()
        dialog.installEventFilter(self)

    @property
    def tree(self):
        return self.trees[self._types[self.pages.currentIndex()][0]]

    def _show_status(self, text):
        self.status.setText(text)
        pages = require_child(self.dialog, QtWidgets.QStackedWidget, 'stack_settings')
        self.status.setVisible(bool(text) and pages.currentWidget().objectName() == 'tab_presets')

    def _connect(self, signal, slot):
        signal.connect(slot)
        self._connections.append((signal, slot))

    def activate(self):
        if not self._started:
            self._started = True
            self._reload()

    def _request(self, operation):
        self._revision += 1
        self._tasks.submit(self._revision, lambda progress: operation())

    def _reload(self, deletion=None):
        self._loading = True
        self._clear()
        self._show_status('Loading presets…')
        service, current = self.service, self._current_project
        def catalog():
            entries = service.list_catalog(current)
            previews = service.gradient_previews(entry for _, group in entries['gradients'] for entry in group)
            return 'catalog', (entries, previews, deletion)
        self._request(catalog)

    def _clear(self):
        for tree in self.trees.values():
            with QtCore.QSignalBlocker(tree):
                tree.clear()
        self._selection_changed()

    def _type_changed(self, *args):
        kind, title = self._types[self.pages.currentIndex()]
        self._type_buttons[kind].setChecked(True)
        require_child(self.dialog, QtWidgets.QLabel, 'label_presets_title').setText(title)
        require_child(self.dialog, QtWidgets.QLabel, 'label_presets_scope').setText(
            'Shared across all projects.' if kind == 'gradients'
            else 'Saved in each project. Your current project appears first.')
        self._clear_selection()
        if not self._loading:
            self._empty_status()

    def _clear_selection(self):
        # A delete action always applies only to visible selections.
        for tree in self.trees.values():
            with QtCore.QSignalBlocker(tree):
                for index in range(tree.topLevelItemCount()):
                    tree.topLevelItem(index).setCheckState(0, QtCore.Qt.CheckState.Unchecked)
        self._selection_changed()

    def _empty_status(self):
        kind, title = self._types[self.pages.currentIndex()]
        empty = 'No custom gradients saved.' if kind == 'gradients' else f'No {title.lower()} presets saved.'
        self._show_status('' if self.tree.topLevelItemCount() else empty)

    def _finished(self, revision, result):
        if self._disposed or revision != self._revision or result is None:
            return
        kind, value = result
        if kind == 'catalog':
            catalog, previews, deletion = value
            self._populate(catalog, previews)
            self._loading = False
            self._set_deleting(False)
            self._empty_status()
            if deletion is not None:
                count, failures = deletion
                self._show_status(f"Deleted {count} {'preset' if count == 1 else 'presets'}." + (' Could not delete:\n' + '\n'.join(failures) if failures else ''))
        elif kind == 'deleted':
            removed, failures, changed = value
            if removed:
                for project in changed:
                    self._changed(project)
            # Keep navigation locked through the reload, including partial failures.
            self._reload((len(removed), failures))

    def _populate(self, catalog, previews):
        self._clear()
        for kind, groups in catalog.items():
            tree = self.trees[kind]
            with QtCore.QSignalBlocker(tree):
                for project, entries in groups:
                    if not entries:
                        continue
                    title = project.name if project is not None else 'Shared library'
                    count = f'{len(entries)} preset' + ('s' if len(entries) != 1 else '')
                    group = QtWidgets.QTreeWidgetItem(tree, [title, count])
                    group.setData(0, QtCore.Qt.ItemDataRole.UserRole, project)
                    current = (project is not None and self._current_project is not None
                               and project.root == self._current_project.root)
                    group.setData(0, _CURRENT_PROJECT_ROLE, current)
                    group.setData(0, QtCore.Qt.ItemDataRole.AccessibleDescriptionRole,
                                  'Current project' if current else title)
                    group.setToolTip(0, str(project.root) if project is not None else 'Shared custom gradients')
                    group.setFlags(group.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable | QtCore.Qt.ItemFlag.ItemIsAutoTristate)
                    group.setCheckState(0, QtCore.Qt.CheckState.Unchecked)
                    group.setTextAlignment(1, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                    font = group.font(0)
                    font.setBold(True)
                    group.setFont(0, font)
                    for entry in entries:
                        item = QtWidgets.QTreeWidgetItem(group, [entry.label])
                        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                        item.setCheckState(0, QtCore.Qt.CheckState.Unchecked)
                        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, str(entry.path))
                        item.setToolTip(0, str(entry.path))
                        pixels = previews.get(str(entry.path))
                        if pixels:
                            width = len(pixels) // 3
                            image = QtGui.QImage(pixels, width, 1, len(pixels), QtGui.QImage.Format.Format_RGB888).copy()
                            item.setData(1, _GRADIENT_ROLE, image)
                            item.setSizeHint(1, QtCore.QSize(96, 34))
                    group.setExpanded(True)
        self._selection_changed()

    def _selected(self):
        return [self.tree.topLevelItem(i).child(j)
                for i in range(self.tree.topLevelItemCount())
                for j in range(self.tree.topLevelItem(i).childCount())
                if self.tree.topLevelItem(i).child(j).checkState(0) == QtCore.Qt.CheckState.Checked]

    def _selection_changed(self, *args):
        selected = self._selected()
        count = len(selected)
        projects = {item.parent().data(0, QtCore.Qt.ItemDataRole.UserRole).root
                    for item in selected if item.parent().data(0, QtCore.Qt.ItemDataRole.UserRole) is not None}
        scope = (f' in {len(projects)} project' + ('s' if len(projects) != 1 else '')) if projects else ''
        self.selection.setText(f'{count} selected{scope}')
        self.clear_button.setVisible(bool(count))
        self.clear_button.setEnabled(not self._deleting and not self._loading)
        self.delete_button.setEnabled(bool(count) and not self._deleting and not self._loading)

    def _confirm_deletion(self, selected):
        dialog = load_ui('MainWindow', 'ui/delete_presets_dialog.ui', None)
        dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        count = len(selected)
        title = f'Delete {count} preset' + ('s' if count != 1 else '')
        require_child(dialog, QtWidgets.QLabel, 'label_delete_presets_title').setText(title + '?')
        if self._types[self.pages.currentIndex()][0] == 'gradients':
            require_child(dialog, QtWidgets.QLabel, 'label_delete_presets_description').setText(
                'Remove these gradients from the shared library.')
        tree = require_child(dialog, QtWidgets.QTreeWidget, 'tree_delete_presets')
        groups = {}
        for item in selected:
            project = item.parent().data(0, QtCore.Qt.ItemDataRole.UserRole)
            key = project.root if project is not None else None
            if key not in groups:
                groups[key] = QtWidgets.QTreeWidgetItem(tree, [item.parent().text(0)])
                groups[key].setToolTip(0, item.parent().toolTip(0))
                font = groups[key].font(0)
                font.setBold(True)
                groups[key].setFont(0, font)
                groups[key].setExpanded(True)
            child = QtWidgets.QTreeWidgetItem(groups[key], [item.text(0)])
            child.setToolTip(0, item.toolTip(0))
        buttons = require_child(dialog, QtWidgets.QDialogButtonBox, 'buttons_dialog')
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Yes).setText(title)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        return dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted

    def _delete(self):
        selected = self._selected()
        if not selected or self._deleting or self._loading:
            return
        selections = {}
        for item in selected:
            project = item.parent().data(0, QtCore.Qt.ItemDataRole.UserRole)
            key = project.root if project is not None else None
            selections.setdefault(key, (project, []))[1].append(Path(item.data(0, QtCore.Qt.ItemDataRole.UserRole)))
        if not self._confirm_deletion(selected):
            return
        for project, paths in selections.values():
            required = ({Path(path).resolve() for path in self._required_paths(project)}
                        if project is not None else set())
            if any(path.resolve() in required for path in paths):
                self._show_status('These presets are used by an open animation and were not deleted.')
                return
        self._set_deleting(True)
        self._show_status('Checking references and deleting presets…')
        service = self.service
        if None in selections:
            paths = tuple(selections[None][1])
            self._request(lambda: ('deleted', (*service.delete(None, paths), [None])))
        else:
            batch = tuple(selections.values())
            self._request(lambda: ('deleted', service.delete_projects(batch)))

    def _set_deleting(self, value):
        self._deleting = value
        self.pages.setEnabled(not value)
        for button in self._type_buttons.values():
            button.setEnabled(not value)
        self._busy_changed(value)
        self._selection_changed()

    def _failed(self, revision, message):
        if self._disposed or revision != self._revision:
            return
        self._loading = False
        self._set_deleting(False)
        self._show_status(message.removeprefix('ValueError: '))

    def eventFilter(self, watched, event):
        if self._deleting and (event.type() == QtCore.QEvent.Type.Close or (
                event.type() == QtCore.QEvent.Type.KeyPress and event.key() == QtCore.Qt.Key.Key_Escape)):
            event.ignore()
            return True
        return False

    def dispose(self):
        self._disposed = True
        self._tasks.shutdown()
        self.dialog.removeEventFilter(self)
        for signal, slot in self._connections:
            signal.disconnect(slot)
        self._connections.clear()
