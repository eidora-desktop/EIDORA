"""Propagate embedded form minimums through a QListWidget to its panel."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from shared.qt.item_views import minimum_panel_row_size


class WidgetListSizing(QtCore.QObject):
    def __init__(self, view: QtWidgets.QListWidget, *, fit_height: bool = False) -> None:
        super().__init__(view)
        self._view = view
        self._viewport = view.viewport()
        self._fit_height = fit_height
        self._minimum_width = view.minimumWidth()
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        view.installEventFilter(self)
        self._viewport.installEventFilter(self)
        view.model().rowsRemoved.connect(self.schedule)
        view.model().modelReset.connect(self.schedule)

    def watch(self, row: QtWidgets.QWidget, *, match_height: bool = False) -> None:
        row.setProperty("_matchListRowHeight", match_height)
        row.installEventFilter(self)
        self.schedule()

    def schedule(self, *args) -> None:
        self._timer.start(0)

    def eventFilter(self, watched, event) -> bool:
        if (watched is self._viewport and event.type() == QtCore.QEvent.Type.Resize) or event.type() in (
            QtCore.QEvent.Type.LayoutRequest,
            QtCore.QEvent.Type.FontChange,
            QtCore.QEvent.Type.StyleChange,
            QtCore.QEvent.Type.Show,
            QtCore.QEvent.Type.Hide,
        ):
            self.schedule()
        return False

    def refresh(self) -> None:
        width = 0
        height = 0
        spacing = self._view.spacing()
        rows = []
        shared_height = 0
        for index in range(self._view.count()):
            if self._view.isRowHidden(index):
                continue
            item = self._view.item(index)
            row = self._view.itemWidget(item)
            if row is None:
                continue
            row.ensurePolished()
            if row.layout() is not None:
                row.layout().activate()
            minimum = row.minimumSizeHint().expandedTo(row.minimumSize())
            size = minimum_panel_row_size(row.sizeHint().expandedTo(minimum))
            # Preferred widths must not force a flexible form beyond the viewport.
            size.setWidth(max(0, minimum.width()))
            match_height = bool(row.property("_matchListRowHeight"))
            if match_height:
                # Use the smallest height that fits every participating form.
                # Do not set widget minimum heights: those would prevent shrinking
                # again when a taller row is removed or the font becomes smaller.
                shared_height = max(shared_height, minimum_panel_row_size(minimum).height())
            rows.append((item, size, match_height))

        for item, size, match_height in rows:
            if match_height:
                size.setHeight(shared_height)
            if item.sizeHint() != size:
                item.setSizeHint(size)
            width = max(width, size.width() + 2 * spacing)
            height += size.height() + 2 * spacing

        margins = self._view.contentsMargins()
        chrome_width = margins.left() + margins.right()
        if self._view.verticalScrollBarPolicy() != QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
            # Reserve the scrollbar even before it appears, avoiding width jumps.
            chrome_width += self._view.style().pixelMetric(
                QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent, None, self._view)
            chrome_width += max(0, self._view.style().pixelMetric(
                QtWidgets.QStyle.PixelMetric.PM_ScrollView_ScrollBarSpacing, None, self._view))
        width += max(chrome_width, self._view.width() - self._view.viewport().width())
        width = max(width, self._minimum_width)
        if self._view.minimumWidth() != width:
            self._view.setMinimumWidth(width)
        if self._fit_height:
            height += margins.top() + margins.bottom()
            if self._view.minimumHeight() != height or self._view.maximumHeight() != height:
                self._view.setFixedHeight(height)
        # Native views can retain old index-widget rectangles after shrinking.
        self._view.doItemsLayout()
