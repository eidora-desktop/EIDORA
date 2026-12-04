from __future__ import annotations

from collections.abc import Callable, Sequence
from weakref import ref

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid


def delete_removed_widgets(host: QtWidgets.QWidget, widgets: Sequence[QtWidgets.QWidget]) -> None:
    """Release removed forms and their Python wrappers on the next Qt deletion pass."""
    if not widgets:
        return
    owner = QtWidgets.QWidget(host)
    owner.hide()
    for widget in widgets:
        widget.setParent(owner)
    # PySide's recursive lookups can leave a wrapper owned by the window that
    # queried it, even after its native widget dies. Bind the entire removed
    # subtree to this short-lived owner before Qt processes deferred deletes.
    owner.findChildren(QtCore.QObject)
    owner.deleteLater()


def require_child(parent: QtWidgets.QWidget, widget_type: type, object_name: str):
    widget = parent.findChild(widget_type, object_name)
    if widget is None:
        raise RuntimeError(f"{parent.objectName() or parent.__class__.__name__} is missing {object_name!r}")
    return widget


class _ParameterDialogMinimum(QtCore.QObject):
    """Include wrapped setup text when calculating the smallest usable window."""

    def __init__(self, dialog, tree):
        super().__init__(dialog)
        self._dialog_ref = ref(dialog)
        self._tree_ref = ref(tree)
        dialog.installEventFilter(self)

    def refresh(self):
        dialog_ref = getattr(self, '_dialog_ref', None)
        tree_ref = getattr(self, '_tree_ref', None)
        dialog = dialog_ref() if dialog_ref is not None else None
        tree = tree_ref() if tree_ref is not None else None
        if dialog is None or tree is None or not isValid(dialog) or not isValid(tree):
            return
        layout = dialog.layout()
        if layout is None:
            return
        height = layout.totalHeightForWidth(dialog.width())
        if height >= 0:
            # The tree can shrink to its minimum; fixed fields must keep their
            # wrapped height. QWidget.minimumSizeHint alone omits that wrapping.
            preferred = max(tree.minimumHeight(), tree.sizeHint().height())
            minimum = height - preferred + tree.minimumHeight()
            if dialog.minimumHeight() != minimum:
                dialog.setMinimumHeight(minimum)

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.LayoutRequest):
            self.refresh()
        return False


def fit_parameter_dialog_to_contents(dialog: QtWidgets.QDialog) -> None:
    """Fit fixed setup/footer fields around the dialog's only scrolling view."""
    dialog.ensurePolished()
    for layout in reversed(dialog.findChildren(QtWidgets.QLayout)):
        layout.invalidate()
        layout.activate()
    layout = dialog.layout()
    layout.activate()
    screen = dialog.screen()
    available = screen.availableGeometry() if screen is not None else QtCore.QRect(0, 0, 1200, 900)
    width = min(dialog.width(), available.width() - 40)
    height = layout.totalHeightForWidth(width)
    if height < 0:
        height = dialog.sizeHint().height()
    limit = available.height() - 80
    tree = dialog.findChild(QtWidgets.QTreeWidget, 'tree_parameters')
    if tree is not None and height > limit:
        tree.setMinimumHeight(max(96, tree.minimumHeight() - (height - limit)))
    dialog.resize(width, min(height, limit))
    if tree is not None:
        if not hasattr(dialog, '_parameter_dialog_minimum'):
            dialog._parameter_dialog_minimum = _ParameterDialogMinimum(dialog, tree)
        dialog._parameter_dialog_minimum.refresh()


def initialize_equal_splitter(splitter: QtWidgets.QSplitter) -> None:
    """Set equal defaults before restoring preferences, even while hidden."""
    panels = [splitter.widget(index) for index in range(splitter.count())]
    # Qt clamps each requested size to its panel's minimum. A hidden splitter
    # can be tiny, so using its current width would seed unequal proportions.
    width = max(
        (max(panel.minimumWidth(), panel.minimumSizeHint().width(), 1) for panel in panels),
        default=1,
    )
    for index in range(splitter.count()):
        splitter.setStretchFactor(index, 1)
    splitter.setSizes([width] * splitter.count())


def add_widget_to_container(
    container: QtWidgets.QWidget,
    widget: QtWidgets.QWidget,
) -> None:
    if container.layout() is None:
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
    container.layout().addWidget(widget)


def connect_placeholder_buttons(
    parent: QtWidgets.QWidget,
    on_triggered: Callable[[str], None],
) -> None:
    for button in parent.findChildren(QtWidgets.QAbstractButton):
        if button.property("hasRealAction"):
            continue
        text = button.text().strip() or button.objectName()
        if text:
            button.clicked.connect(lambda _checked=False, label=text: on_triggered(label))


def wire_page_buttons(
    parent: QtWidgets.QWidget,
    stack_name: str,
    button_names: list[str],
) -> None:
    stack = parent.findChild(QtWidgets.QStackedWidget, stack_name)
    if stack is None:
        return

    group = QtWidgets.QButtonGroup(parent)
    group.setExclusive(True)
    for index, button_name in enumerate(button_names):
        button = parent.findChild(QtWidgets.QAbstractButton, button_name)
        if button is None:
            continue
        button.setCheckable(True)
        group.addButton(button, index)
        button.clicked.connect(lambda _checked=False, page=index: stack.setCurrentIndex(page))
        if index == 0:
            button.setChecked(True)
            stack.setCurrentIndex(0)


def wire_two_option_stack(
    parent: QtWidgets.QWidget,
    stack_name: str,
    first_button_name: str,
    second_button_name: str,
) -> None:
    stack = parent.findChild(QtWidgets.QStackedWidget, stack_name)
    first = parent.findChild(QtWidgets.QAbstractButton, first_button_name)
    second = parent.findChild(QtWidgets.QAbstractButton, second_button_name)
    if stack is None or first is None or second is None:
        return

    group = QtWidgets.QButtonGroup(parent)
    group.setExclusive(True)
    group.addButton(first, 0)
    group.addButton(second, 1)
    first.toggled.connect(lambda checked: stack.setCurrentIndex(0) if checked else None)
    second.toggled.connect(lambda checked: stack.setCurrentIndex(1) if checked else None)
    first.setChecked(True)
    stack.setCurrentIndex(0)
