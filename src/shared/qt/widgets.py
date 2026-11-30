from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6 import QtCore, QtWidgets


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


def fit_scrolled_dialog_to_contents(dialog: QtWidgets.QDialog, scroll: QtWidgets.QScrollArea) -> None:
    """Fit the initial form to the screen; later edits preserve the user's size."""
    dialog.ensurePolished()
    for layout in reversed(dialog.findChildren(QtWidgets.QLayout)):
        layout.invalidate()
        layout.activate()
    dialog.layout().activate()
    margins = dialog.layout().contentsMargins()
    content_width = dialog.width() - margins.left() - margins.right() - 2 * scroll.frameWidth()
    form_height = scroll.widget().layout().totalHeightForWidth(content_width)
    if form_height < 0:
        form_height = scroll.widget().sizeHint().height()
    # Ignored viewport size hints must still respect explicit minimum heights,
    # including wrapped controls at the current width.
    form_height = max(form_height, scroll.widget().layout().minimumHeightForWidth(content_width))
    window_height = dialog.layout().totalHeightForWidth(dialog.width())
    if window_height < 0:
        window_height = dialog.sizeHint().height()
    height = window_height + form_height - scroll.sizeHint().height()
    dialog.resize(dialog.width(), height)
    if (screen := dialog.screen()) is not None:
        available = screen.availableGeometry()
        dialog.resize(min(dialog.width(), available.width() - 40),
                      min(dialog.height(), available.height() - 80))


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
