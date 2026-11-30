"""Shared sizing and behavior for panel tables, lists, and trees."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from shared.qt.widgets import delete_removed_widgets
from shared.qt.tooltip_style import InterfaceTooltipStyle


PANEL_ITEM_ROW_HEIGHT = 36


def fit_parameter_table_rows(table: QtWidgets.QTableWidget, *, fit_height: bool = True) -> None:
    """Use normal table rows, growing only to fit a cell editor's size hint."""
    height = 2 * table.frameWidth()
    if not table.horizontalHeader().isHidden():
        height += table.horizontalHeader().sizeHint().height()
    for row in range(table.rowCount()):
        if table.isRowHidden(row):
            continue
        editor = table.cellWidget(row, 1)
        row_height = max(
            table.verticalHeader().defaultSectionSize(),
            editor.sizeHint().height() if editor is not None else 0,
        )
        table.setRowHeight(row, row_height)
        height += table.rowHeight(row)
    if fit_height:
        table.setFixedHeight(height)


class _ParameterScrollEvents(QtCore.QObject):
    """Scroll the shared viewport over tables/editors without changing values."""
    def __init__(self, scroll: QtWidgets.QScrollArea):
        super().__init__(scroll)
        self._scroll = scroll

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Type.Wheel:
            QtWidgets.QApplication.sendEvent(self._scroll.viewport(), event)
            return True
        if event.type() == QtCore.QEvent.Type.FocusIn and isinstance(
                watched, (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox,
                          QtWidgets.QAbstractButton, QtWidgets.QLineEdit)):
            self._scroll.ensureWidgetVisible(watched, 0, 8)
        return False


def update_parameter_sections(scroll: QtWidgets.QScrollArea, tables: tuple[QtWidgets.QTableWidget, ...]) -> None:
    """Stack full-height parameter tables inside one shared scrolling viewport."""
    events = getattr(scroll, "_parameter_scroll_events", None)
    if events is None:
        events = _ParameterScrollEvents(scroll)
        scroll._parameter_scroll_events = events
    populated = False
    for table in tables:
        table.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        table.setTabKeyNavigation(False)
        for widget in (table, *table.findChildren(QtWidgets.QWidget)):
            widget.installEventFilter(events)
        visible = any(not table.isRowHidden(row) for row in range(table.rowCount()))
        table.parentWidget().setVisible(visible)
        table.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        fit_parameter_table_rows(table)
        populated = populated or visible
    scroll.setVisible(populated)
    # Without parameters, keep the remaining form fields at their natural height.
    form = scroll.parentWidget()
    policy = form.sizePolicy()
    policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Expanding if populated
                             else QtWidgets.QSizePolicy.Policy.Maximum)
    form.setSizePolicy(policy)


def configure_checkable_item_view(view: QtWidgets.QAbstractItemView) -> None:
    """Keep checkbox painting and hit-testing aligned, including on macOS."""
    # The native macOS item-view style can omit indicators or paint them at
    # the viewport origin. Use one view-local style for drawing and geometry.
    _configure_checkable_style(view)


def configure_parameter_checkbox(checkbox: QtWidgets.QCheckBox) -> None:
    """Use one style for the complete indicator, its geometry, and hit target."""
    # Cell widgets do not inherit the table's QStyle. Style each checkbox,
    # including nullable editors, without mixing a CSS outline and native tick.
    _configure_checkable_style(checkbox)


def _configure_checkable_style(widget: QtWidgets.QWidget) -> None:
    style = InterfaceTooltipStyle("Fusion")
    style.setParent(widget)
    widget.setStyle(style)
    # A view created lazily can retain the previous native palette when its
    # style changes. Reapply the active theme after installing the local style.
    from shared.qt.theme import prepare_surface_widgets

    prepare_surface_widgets(widget)


class _MinimumRowHeightDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, row_height: int, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self._row_height = max(1, int(row_height))

    def sizeHint(
        self,
        option: QtWidgets.QStyleOptionViewItem,
        index: QtCore.QModelIndex,
    ) -> QtCore.QSize:
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), self._row_height))
        return size


def configure_panel_item_view(
    view: QtWidgets.QAbstractItemView,
    *,
    row_height: int = PANEL_ITEM_ROW_HEIGHT,
) -> None:
    """Apply the common minimum row height without changing view styling."""
    height = max(1, int(row_height))
    view.setProperty("panelRowHeight", height)
    delegate = getattr(view, "_eidora_row_height_delegate", None)
    if not isinstance(delegate, _MinimumRowHeightDelegate) or delegate._row_height != height:
        delegate = _MinimumRowHeightDelegate(height, view)
        view.setItemDelegate(delegate)
        view._eidora_row_height_delegate = delegate

    if isinstance(view, QtWidgets.QTableView):
        header = view.verticalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Fixed)
        header.setMinimumSectionSize(height)
        header.setDefaultSectionSize(height)


def clear_list_items(view: QtWidgets.QListWidget) -> None:
    """Keep item wrappers alive until Qt finishes deleting the native rows."""
    # PySide detaches each wrapper before calling QListWidget::clear(). Losing
    # the last reference there can delete a row while the binding walks the list.
    items = [view.item(row) for row in range(view.count())]
    widgets = [widget for item in items if (widget := view.itemWidget(item)) is not None]
    view.clear()
    delete_removed_widgets(view, widgets)
    del items


def minimum_panel_row_size(size: QtCore.QSize) -> QtCore.QSize:
    """Return a row hint that never falls below the shared panel height."""
    return QtCore.QSize(size.width(), max(size.height(), PANEL_ITEM_ROW_HEIGHT))
