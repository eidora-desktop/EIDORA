"""Show repeated data tooltips only when the painted text is clipped."""
from PySide6 import QtCore, QtGui, QtWidgets


def _repeats(tooltip: str, text: str) -> bool:
    if not tooltip or not text:
        return False
    if tooltip == text:
        return True
    # Metadata values use an HTML wrapper to keep long tooltips readable.
    if tooltip.startswith("<"):
        document = QtGui.QTextDocument()
        document.setHtml(tooltip)
        return document.toPlainText() == text
    return False


def _fits(text, metrics, rect, alignment, wrap, visible_rect):
    flags = int(alignment)
    if wrap:
        flags |= int(QtCore.Qt.TextFlag.TextWordWrap)
    bounds = metrics.boundingRect(rect, flags, text)
    return rect.intersected(visible_rect).contains(bounds)


class TooltipVisibilityController(QtCore.QObject):
    def eventFilter(self, watched, event):
        if event.type() != QtCore.QEvent.Type.ToolTip:
            return False
        if self._redundant(watched, event.pos()):
            QtWidgets.QToolTip.hideText()
            event.accept()
            return True
        return False

    def _redundant(self, widget, position):
        if isinstance(widget, QtWidgets.QLabel):
            text = widget.text()
            if not _repeats(widget.toolTip(), text):
                return False
            # Rich labels may use several fonts; leave their own rendering alone.
            if widget.textFormat() == QtCore.Qt.TextFormat.RichText or text.startswith("<"):
                return False
            rect = widget.contentsRect()
            margin = widget.margin()
            rect.adjust(margin, margin, -margin, -margin)
            indent = widget.indent()
            if indent < 0:
                indent = widget.fontMetrics().horizontalAdvance("x") // 2 if widget.frameWidth() else 0
            alignment = widget.alignment()
            if alignment & QtCore.Qt.AlignmentFlag.AlignLeft:
                rect.adjust(indent, 0, 0, 0)
            elif alignment & QtCore.Qt.AlignmentFlag.AlignRight:
                rect.adjust(0, 0, -indent, 0)
            if alignment & QtCore.Qt.AlignmentFlag.AlignTop:
                rect.adjust(0, indent, 0, 0)
            elif alignment & QtCore.Qt.AlignmentFlag.AlignBottom:
                rect.adjust(0, 0, 0, -indent)
            return _fits(text, widget.fontMetrics(), rect, alignment, widget.wordWrap(), widget.visibleRegion().boundingRect())

        if isinstance(widget, QtWidgets.QProgressBar):
            if not widget.isTextVisible() or not _repeats(widget.toolTip(), widget.text()):
                return False
            option = QtWidgets.QStyleOptionProgressBar()
            widget.initStyleOption(option)
            rect = widget.style().subElementRect(QtWidgets.QStyle.SubElement.SE_ProgressBarLabel, option, widget)
            return _fits(widget.text(), widget.fontMetrics(), rect, widget.alignment(), False, widget.rect())

        if not isinstance(widget, QtWidgets.QWidget):
            return False
        view = widget.parentWidget()
        if not isinstance(view, QtWidgets.QAbstractItemView) or widget is not view.viewport():
            return False
        index = view.indexAt(position)
        if not index.isValid():
            return False
        tooltip = index.data(QtCore.Qt.ItemDataRole.ToolTipRole)
        if not tooltip:
            return False
        delegate = view.itemDelegateForIndex(index)
        if not isinstance(delegate, QtWidgets.QStyledItemDelegate):
            return False
        option = QtWidgets.QStyleOptionViewItem()
        view.initViewItemOption(option)
        option.rect = view.visualRect(index)
        delegate.initStyleOption(option, index)
        if not _repeats(str(tooltip), option.text):
            return False
        rect = view.style().subElementRect(QtWidgets.QStyle.SubElement.SE_ItemViewItemText, option, view)
        margin = view.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_FocusFrameHMargin, option, view) + 1
        rect.adjust(margin, 0, -margin, 0)
        wrap = bool(option.features & QtWidgets.QStyleOptionViewItem.ViewItemFeature.WrapText)
        return _fits(option.text, option.fontMetrics, rect, option.displayAlignment, wrap, widget.rect())


def install_tooltip_visibility(app: QtWidgets.QApplication) -> TooltipVisibilityController:
    controller = getattr(app, "_eidora_tooltip_visibility_controller", None)
    if controller is None:
        controller = TooltipVisibilityController(app)
        app.installEventFilter(controller)
        app._eidora_tooltip_visibility_controller = controller
    return controller
