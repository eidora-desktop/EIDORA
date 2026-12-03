"""Grouped parameter views with persistent scrollbars and resizable columns."""
from weakref import ref

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from shared.qt.tooltip_style import InterfaceTooltipStyle


class _ParameterScrollBarStyle(InterfaceTooltipStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QtWidgets.QStyle.StyleHint.SH_ScrollBar_Transient:
            return 0
        return super().styleHint(hint, option, widget, returnData)

    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QtWidgets.QStyle.PixelMetric.PM_ScrollView_ScrollBarOverlap:
            return 0
        return super().pixelMetric(metric, option, widget)


class _ParameterTreeEvents(QtCore.QObject):
    def __init__(self, tree):
        super().__init__(tree)
        # Qt owns the filter. Do not retain its owner through a Python cycle.
        self._tree_ref = ref(tree)
        # Retain this wrapper for identity checks without looking it up during
        # destruction of the tree's children.
        self._viewport = tree.viewport()
        self.parameter_fraction = 0.5
        self.resizing_columns = False
        tree.installEventFilter(self)
        self._viewport.installEventFilter(self)
        tree.header().sectionResized.connect(self._column_resized)

    def _live_widgets(self):
        # Qt may dispatch events while PySide is clearing the wrapper's state.
        tree_ref = getattr(self, '_tree_ref', None)
        tree = tree_ref() if tree_ref is not None else None
        viewport = getattr(self, '_viewport', None)
        if tree is None or viewport is None or not isValid(tree) or not isValid(viewport):
            return None
        return tree, viewport

    def _fit_columns(self, parameter_width=None):
        widgets = self._live_widgets()
        if widgets is None:
            return
        tree, viewport = widgets
        width = viewport.width()
        if self.resizing_columns or width <= 0:
            return
        self.resizing_columns = True
        try:
            minimum = min(80, width // 2)
            tree.header().setMinimumSectionSize(minimum)
            if parameter_width is None:
                parameter_width = round(width * self.parameter_fraction)
            parameter_width = max(minimum, min(width - minimum, parameter_width))
            tree.setColumnWidth(0, parameter_width)
            tree.setColumnWidth(1, width - parameter_width)
        finally:
            self.resizing_columns = False

    def _column_resized(self, column, _old_width, new_width):
        widgets = self._live_widgets()
        if widgets is None:
            return
        tree, viewport = widgets
        if self.resizing_columns or not tree.isVisible():
            return
        width = viewport.width()
        self._fit_columns(new_width if column == 0 else width - new_width)
        if width > 0:
            self.parameter_fraction = tree.columnWidth(0) / width

    def eventFilter(self, watched, event):
        if event.type() not in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show,
                               QtCore.QEvent.Type.Wheel, QtCore.QEvent.Type.FocusIn):
            return False
        widgets = self._live_widgets()
        if widgets is None:
            return False
        tree, viewport = widgets
        if watched is viewport:
            if event.type() == QtCore.QEvent.Type.Resize:
                self._fit_columns()
        elif watched is tree and event.type() == QtCore.QEvent.Type.Show:
            self._fit_columns()
        elif watched is not tree:
            if event.type() == QtCore.QEvent.Type.Wheel:
                QtWidgets.QApplication.sendEvent(viewport, event)
                return True
            if event.type() == QtCore.QEvent.Type.FocusIn:
                editor = watched
                while editor.parentWidget() is not viewport:
                    editor = editor.parentWidget()
                    if editor is None:
                        return False
                iterator = QtWidgets.QTreeWidgetItemIterator(tree)
                while iterator.value():
                    item = iterator.value()
                    if tree.itemWidget(item, 1) is editor:
                        tree.scrollToItem(item, QtWidgets.QAbstractItemView.ScrollHint.EnsureVisible)
                        break
                    iterator += 1
        return False


def configure_parameter_tree(tree: QtWidgets.QTreeWidget) -> None:
    """Keep the scrollbar outside the cells, including on native macOS."""
    if not hasattr(tree, '_parameter_tree_events'):
        tree._parameter_tree_events = _ParameterTreeEvents(tree)
        for bar in (tree.verticalScrollBar(), tree.horizontalScrollBar()):
            style = _ParameterScrollBarStyle()
            style.setParent(bar)
            bar.setStyle(style)
    tree.setHeaderLabels(['Parameter', 'Value'])
    tree.setHeaderHidden(False)
    tree.header().setStretchLastSection(False)
    tree.header().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
    tree.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    tree.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    tree.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
    tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
    tree.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)


def create_parameter_groups(tree: QtWidgets.QTreeWidget):
    configure_parameter_tree(tree)
    expanded = {tree.topLevelItem(index).text(0): tree.topLevelItem(index).isExpanded()
                for index in range(tree.topLevelItemCount())}
    for editor in parameter_editors(tree).values():
        editor.hide()
    tree.setRootIndex(QtCore.QModelIndex())
    tree.clear()
    groups = []
    for title in ('Basic', 'Advanced'):
        group = QtWidgets.QTreeWidgetItem(tree, [title, ''])
        group.setFirstColumnSpanned(True)
        group.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
        font = group.font(0)
        font.setBold(True)
        group.setFont(0, font)
        group.setExpanded(expanded.get(title, True))
        groups.append(group)
    return tuple(groups)


def add_parameter_row(group, label, editor, *, key='', tooltip=''):
    tree = group.treeWidget()
    item = QtWidgets.QTreeWidgetItem(group, [label.rstrip(':'), ''])
    item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
    item.setData(0, QtCore.Qt.ItemDataRole.UserRole, key or label)
    item.setToolTip(0, tooltip)
    editor.setToolTip(tooltip or editor.toolTip())
    editor.setAccessibleName(label.rstrip(':'))
    tree.setItemWidget(item, 1, editor)
    return item


def parameter_editors(tree: QtWidgets.QTreeWidget) -> dict:
    editors = {}
    iterator = QtWidgets.QTreeWidgetItemIterator(tree)
    while iterator.value():
        item = iterator.value()
        editor = tree.itemWidget(item, 1)
        if editor is not None:
            key = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
            # Older PySide versions return tuple-valued QVariant data as lists.
            editors[tuple(key) if isinstance(key, list) else key] = editor
        iterator += 1
    return editors


def bind_parameter_editor(tree: QtWidgets.QTreeWidget, editor: QtWidgets.QWidget) -> None:
    for widget in (editor, *editor.findChildren(QtWidgets.QWidget)):
        if widget.window() is tree.window():
            widget.installEventFilter(tree._parameter_tree_events)


def update_parameter_tree(tree: QtWidgets.QTreeWidget) -> None:
    configure_parameter_tree(tree)
    visible_groups = []
    for index in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(index)
        group.setHidden(not any(not group.child(row).isHidden() for row in range(group.childCount())))
        if not group.isHidden():
            visible_groups.append(group)
    # Show a lone section's rows directly. Changing the view root preserves
    # editors, row visibility and expansion state when available options change.
    single_group = len(visible_groups) == 1
    tree.setRootIndex(tree.indexFromItem(visible_groups[0]) if single_group else QtCore.QModelIndex())
    tree.setRootIsDecorated(not single_group)
    iterator = QtWidgets.QTreeWidgetItemIterator(tree)
    while iterator.value():
        item = iterator.value()
        editor = tree.itemWidget(item, 1)
        height = max(30, editor.sizeHint().height() if editor is not None else 0)
        item.setSizeHint(0, QtCore.QSize(tree.fontMetrics().horizontalAdvance(item.text(0)) + 24, height))
        if editor is not None:
            bind_parameter_editor(tree, editor)
        iterator += 1
