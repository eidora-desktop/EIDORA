from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from MetadataArea.group_service import MetadataGroupService
from shared.qt.item_views import configure_checkable_item_view, configure_panel_item_view
from shared.qt.widgets import require_child


class MetadataGroupsExportSelectionPanelController(QtCore.QObject):
    """Keep checked groups across tabs; bulk actions affect only the visible tab."""

    selection_changed = QtCore.Signal()
    _GROUP_ID_ROLE = QtCore.Qt.ItemDataRole.UserRole

    def __init__(self, root, service: MetadataGroupService, *, project=None,
                 selected_group_ids: tuple[str, ...] | None = None) -> None:
        super().__init__(root)
        self._tabs = require_child(root, QtWidgets.QTabWidget, "tabs_export_groups")
        self._tabs.setAttribute(QtCore.Qt.WidgetAttribute.WA_LayoutUsesWidgetRect, True)
        self._tabs.tabBar().setExpanding(False)
        self._tabs.tabBar().setElideMode(QtCore.Qt.TextElideMode.ElideNone)
        self._trees = tuple(require_child(root, QtWidgets.QTreeWidget, f"tree_export_{key}")
                            for key in ("clusters", "manual", "neighbors", "other"))
        self._count_label = require_child(root, QtWidgets.QLabel, "label_export_group_selection_count")
        self._all_items = tuple(tree.topLevelItem(0) for tree in self._trees)
        self._group_items: list[QtWidgets.QTreeWidgetItem] = []
        self._parent_items: list[QtWidgets.QTreeWidgetItem] = []
        for tree in self._trees:
            configure_checkable_item_view(tree)
            configure_panel_item_view(tree)
            tree.header().setStretchLastSection(False)
            tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
            tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            tree.topLevelItem(0).setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            tree.topLevelItem(0).setToolTip(0, "Select or deselect all groups in this tab")
        selected = None if selected_group_ids is None else set(selected_group_ids)
        sections = service.list_export_group_sections(project)
        self._tabs.setTabVisible(3, bool(sections.get("Other Groups")))
        for index, section in enumerate(("Clusters", "Manual Groups", "Nearest Neighbors", "Other Groups")):
            tree = self._trees[index]
            entries = sections.get(section, [])
            for entry in entries:
                parent = None
                if section != "Nearest Neighbors":
                    parent = QtWidgets.QTreeWidgetItem(tree, [entry.group_set.name, ""])
                    parent.setFlags(parent.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                    self._parent_items.append(parent)
                for group in entry.groups:
                    child = QtWidgets.QTreeWidgetItem(parent if parent is not None else tree,
                                                     [group.name, f"{group.member_count:,}"])
                    child.setData(0, self._GROUP_ID_ROLE, group.group_id)
                    child.setFlags(child.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                    child.setCheckState(0, QtCore.Qt.CheckState.Checked if selected is None or group.group_id in selected
                                        else QtCore.Qt.CheckState.Unchecked)
                    child.setToolTip(0, group.name)
                    child.setTextAlignment(1, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                    self._group_items.append(child)
                if parent is not None:
                    self._update_parent(parent)
                    parent.setExpanded(False)
        initial = next((item.treeWidget() for item in self._group_items
                        if selected is not None and item.data(0, self._GROUP_ID_ROLE) in selected), None)
        if initial is None:
            initial = next((item.treeWidget() for item in self._group_items), self._trees[0])
        self._tabs.setCurrentIndex(self._trees.index(initial))
        self._update_count()
        self._tabs.currentChanged.connect(self._update_count)
        for tree in self._trees:
            tree.itemChanged.connect(self._on_item_changed)

    @property
    def _tree(self):
        return self._trees[self._tabs.currentIndex()]

    @property
    def clusters_only_selection(self) -> bool:
        selected = [item for item in self._group_items if item.checkState(0) == QtCore.Qt.CheckState.Checked]
        return bool(selected) and all(item.treeWidget() is self._trees[0] for item in selected)

    @property
    def selected_group_ids(self) -> tuple[str, ...]:
        return tuple(str(item.data(0, self._GROUP_ID_ROLE)) for item in self._group_items
                     if item.checkState(0) == QtCore.Qt.CheckState.Checked)

    def dispose(self) -> None:
        self._tabs.currentChanged.disconnect(self._update_count)
        for tree in self._trees:
            tree.itemChanged.disconnect(self._on_item_changed)

    def _on_item_changed(self, item: QtWidgets.QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        with QtCore.QSignalBlocker(item.treeWidget()):
            if item in self._all_items:
                state = item.checkState(0)
                if state == QtCore.Qt.CheckState.PartiallyChecked:
                    state = QtCore.Qt.CheckState.Checked
                for child in self._group_items:
                    if child.treeWidget() is item.treeWidget():
                        child.setCheckState(0, state)
                for parent in self._parent_items:
                    if parent.treeWidget() is item.treeWidget():
                        self._update_parent(parent)
            elif item in self._parent_items:
                state = item.checkState(0)
                if state == QtCore.Qt.CheckState.PartiallyChecked:
                    state = QtCore.Qt.CheckState.Checked
                for index in range(item.childCount()):
                    item.child(index).setCheckState(0, state)
                self._update_parent(item)
            elif item.parent() is not None:
                self._update_parent(item.parent())
        self._update_count()
        self.selection_changed.emit()

    @staticmethod
    def _update_parent(parent: QtWidgets.QTreeWidgetItem) -> None:
        states = {parent.child(index).checkState(0) for index in range(parent.childCount())}
        parent.setCheckState(0, next(iter(states)) if len(states) == 1 else QtCore.Qt.CheckState.PartiallyChecked)

    def _update_count(self, *_args) -> None:
        self._count_label.setText(f"{len(self.selected_group_ids)} of {len(self._group_items)} groups selected")
        for index, tree in enumerate(self._trees):
            groups = [item for item in self._group_items if item.treeWidget() is tree]
            checked = sum(item.checkState(0) == QtCore.Qt.CheckState.Checked for item in groups)
            self._tabs.setTabToolTip(index, f"{checked} of {len(groups)} groups selected")
            with QtCore.QSignalBlocker(tree):
                self._all_items[index].setDisabled(not groups)
                self._all_items[index].setCheckState(0,
                    QtCore.Qt.CheckState.Unchecked if not checked else
                    QtCore.Qt.CheckState.Checked if checked == len(groups) else
                    QtCore.Qt.CheckState.PartiallyChecked)
