from __future__ import annotations
from shared.qt import message_dialogs

from collections.abc import Callable
from contextlib import ExitStack
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui, QtWidgets

from shared.qt import name_dialog

from MetadataArea.controllers.metadata_groups_export_dialog_controller import (
    MetadataGroupsExportDialogController,
)
from MetadataArea.domain import MetadataGroupExportDestination
from MetadataArea.group_repository import MetadataGroupRepository
from MetadataArea.group_service import MetadataGroupService
from MetadataArea.repository import MetadataRepository
from shared.qt.message_dialogs import show_error
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import require_child

if TYPE_CHECKING:
    from shared.qt.activity import ActivityManager


class MetadataGroupsPanelController:
    _ID_ROLE = QtCore.Qt.ItemDataRole.UserRole
    _SET_ID_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        status_callback: Callable[[str], None] | None = None,
        activity_manager: ActivityManager | None = None,
    ) -> None:
        self.widget = load_ui("MetadataArea", "ui/metadata_groups_panel.ui", parent)
        self._project = None
        self._status_callback = status_callback
        self._activity_manager = activity_manager
        self._changed_callback: Callable[[], None] | None = None
        self._metadata_changed_callback: Callable[[], None] | None = None
        self._row_height: int | None = None
        self._tabs = require_child(self.widget, QtWidgets.QTabWidget, "tabs_metadata_groups")
        # Honor Designer margins instead of the macOS tab widget's layout inset.
        self._tabs.setAttribute(QtCore.Qt.WidgetAttribute.WA_LayoutUsesWidgetRect, True)
        self._tabs.tabBar().setExpanding(False)
        self._tabs.tabBar().setElideMode(QtCore.Qt.TextElideMode.ElideNone)
        self._trees = (
            require_child(self.widget, QtWidgets.QTreeWidget, "tree_metadata_clusters"),
            require_child(self.widget, QtWidgets.QTreeWidget, "tree_metadata_groups"),
            require_child(self.widget, QtWidgets.QTreeWidget, "tree_metadata_neighbors"),
        )
        for tree in self._trees:
            tree.header().setStretchLastSection(False)
            tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
            tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
            tree.customContextMenuRequested.connect(self._open_row_context_menu)
        self._options_button = require_child(self.widget, QtWidgets.QPushButton, "button_group_options")
        self._export_action = require_child(self.widget, QtGui.QAction, "action_export_groups")
        self._add_to_metadata_action = require_child(self.widget, QtGui.QAction, "action_add_groups_to_metadata")
        menu = QtWidgets.QMenu(self._options_button)
        menu.addAction(self._export_action)
        menu.addAction(self._add_to_metadata_action)
        self._options_button.setMenu(menu)
        self._export_action.triggered.connect(lambda: self._export(MetadataGroupExportDestination.FILE))
        self._add_to_metadata_action.triggered.connect(lambda: self._export(MetadataGroupExportDestination.METADATA))
        self._update_actions()

    @property
    def _tree(self):
        return self._trees[self._tabs.currentIndex()]

    def select_group_set(self, group_set_id):
        self.refresh()
        target = None
        for parent in self._parents():
            if parent.data(0, self._SET_ID_ROLE) == group_set_id:
                target = parent
                if parent.childCount():
                    parent.setExpanded(True)
        if target is not None:
            self._tabs.setCurrentIndex(self._trees.index(target.treeWidget()))
            self._tree.setCurrentItem(target)
            self._tree.scrollToItem(target)
            self._tree.setFocus()

    def set_changed_callback(self, callback: Callable[[], None] | None) -> None:
        self._changed_callback = callback

    def set_metadata_changed_callback(self, callback: Callable[[], None] | None) -> None:
        self._metadata_changed_callback = callback

    def set_row_height(self, height: int) -> None:
        self._row_height = height
        for parent in self._parents():
            parent.setSizeHint(0, QtCore.QSize(0, height))
        for child in self._children():
            child.setSizeHint(0, QtCore.QSize(0, height))

    def set_project(self, project) -> None:
        self._project = project
        for tree in self._trees:
            with QtCore.QSignalBlocker(tree):
                tree.clear()
        self.refresh()

    def has_groups(self) -> bool:
        return self._project is not None and bool(self._service().list_groups())

    def clear_groups(self) -> None:
        if self._project is not None:
            self._service().clear()
            self.refresh()

    def refresh(self) -> None:
        expanded = {item.data(0, self._SET_ID_ROLE) for item in self._parents() if item.isExpanded()}
        selected_keys = {
            self._item_key(item) for tree in self._trees for item in tree.selectedItems()
        }
        with ExitStack() as blockers:
            for tree in self._trees:
                blockers.enter_context(QtCore.QSignalBlocker(tree))
                tree.clear()
            if self._project is not None:
                service = self._service()
                for entry in service.list_panel_group_sets(self._project):
                    group_set = entry.group_set
                    children = entry.groups
                    count = entry.member_count
                    parent = QtWidgets.QTreeWidgetItem([group_set.name, f"{count:,}"])
                    parent.setFlags(
                        parent.flags() & ~QtCore.Qt.ItemFlag.ItemIsUserCheckable
                    )
                    parent.setData(0, self._SET_ID_ROLE, group_set.group_set_id)
                    parent.setToolTip(0, f"{len(children)} subgroups · {count:,} distinct items · {group_set.mode.value}")
                    font = parent.font(0)
                    font.setBold(True)
                    parent.setFont(0, font)
                    tree = self._trees[0 if entry.is_clustering else 1]
                    tree.addTopLevelItem(parent)
                    for group in children:
                        child = QtWidgets.QTreeWidgetItem(parent, [group.name, f"{group.member_count:,}"])
                        child.setFlags(
                            child.flags() & ~QtCore.Qt.ItemFlag.ItemIsUserCheckable
                        )
                        child.setData(0, self._ID_ROLE, group.group_id)
                        child.setData(0, self._SET_ID_ROLE, group_set.group_set_id)
                        child.setToolTip(0, group.name)
                    parent.setExpanded(group_set.group_set_id in expanded)
                for group in service.list_nearest_neighbor_groups():
                    item = QtWidgets.QTreeWidgetItem([group.name, f"{group.member_count:,}"])
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                    item.setData(0, self._ID_ROLE, group.group_id)
                    item.setData(0, self._SET_ID_ROLE, group.group_set_id)
                    item.setToolTip(0, group.name)
                    self._trees[2].addTopLevelItem(item)
                for item in (*self._parents(), *self._children()):
                    if self._item_key(item) in selected_keys:
                        item.treeWidget().setCurrentItem(item)
                    item.setTextAlignment(1, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                if self._row_height is not None:
                    self.set_row_height(self._row_height)
        self._update_actions()

    def _parents(self):
        for tree in self._trees:
            for index in range(tree.topLevelItemCount()):
                yield tree.topLevelItem(index)

    def _children(self):
        for parent in self._parents():
            for index in range(parent.childCount()):
                yield parent.child(index)

    def _item_key(self, item):
        return item.data(0, self._SET_ID_ROLE), item.data(0, self._ID_ROLE)

    def _rename(self) -> None:
        selected = self._selected()
        if selected is None:
            return
        group_set_id, group_id = self._item_key(selected)
        if not group_id and self._tabs.currentIndex() == 1:
            self._show_status("Rename this projection in Discovery to change its group label.")
            return
        kind = "Subgroup" if selected.parent() is not None else "Group"
        service = self._service()
        existing_names = (
            [group.name for group in service.list_groups(group_set_id) if group.group_id != group_id]
            if group_id else
            [group.name for group in service.list_group_sets() if group.group_set_id != group_set_id]
        )
        name, accepted = name_dialog.prompt_name(
            f"Rename {kind}",
            text=selected.text(0),
            accept_text='Rename',
            existing_names=existing_names,
        )
        if not accepted:
            return
        try:
            if group_id:
                service.rename_group(group_id, name)
            else:
                service.rename_group_set(group_set_id, name)
        except Exception as exc:
            show_error(self.widget, f"Rename {kind} Failed", str(exc))
            return
        self._changed(f"Renamed {kind.lower()}")

    def _delete(self) -> None:
        selected = self._selected()
        if selected is None:
            return
        group_set_id, group_id = self._item_key(selected)
        kind = "Subgroup" if selected.parent() is not None else "Group"
        service = self._service()
        existing_names = (
            [group.name for group in service.list_groups(group_set_id) if group.group_id != group_id]
            if group_id else
            [group.name for group in service.list_group_sets() if group.group_set_id != group_set_id]
        )
        contents = "its memberships" if group_id else "all its subgroups and memberships"
        service = self._service()
        message = f"Delete '{selected.text(0)}' and {contents}? This cannot be undone."
        try:
            result = service.clustering_result(group_set_id)
        except Exception as exc:
            show_error(self.widget, f"Delete {kind} Failed", str(exc))
            return
        if result is not None:
            consequence = (
                "The linked clustering result in Embeddings will be kept and marked Modified. "
                "The other subgroups will be kept."
                if group_id else
                "This will also remove the linked clustering result in Embeddings."
            )
            message += f"\n\n{consequence}"
        if message_dialogs.confirm_action(
            self.widget,
            f"Delete {kind}",
            message,
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        ) != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            if group_id:
                service.delete_group(group_id)
            else:
                service.delete_group_set(group_set_id)
        except Exception as exc:
            show_error(self.widget, f"Delete {kind} Failed", str(exc))
            return
        self._changed(f"Deleted {kind.lower()}")

    def _export(self, destination: MetadataGroupExportDestination = MetadataGroupExportDestination.FILE) -> None:
        if self._project is None or not self.has_groups():
            return
        selected = self._selected()
        selected_group_ids = None
        if selected is not None:
            group_id = selected.data(0, self._ID_ROLE)
            selected_group_ids = (str(group_id),) if group_id else tuple(
                str(selected.child(index).data(0, self._ID_ROLE))
                for index in range(selected.childCount())
            )
        result = MetadataGroupsExportDialogController(
            self.widget,
            self._service(),
            activity_manager=self._activity_manager,
            project=self._project,
            selected_group_ids=selected_group_ids,
            destination=destination,
        ).exec()
        if result is None:
            return
        if result.destination == MetadataGroupExportDestination.METADATA:
            if self._metadata_changed_callback is not None:
                self._metadata_changed_callback()
            if self._activity_manager is None:
                self._show_status(
                    f"Added {len(result.output_columns)} group {'column' if len(result.output_columns) == 1 else 'columns'} to metadata."
                )
        elif self._activity_manager is None:
            self._show_status(f"Exported groups to {result.output_path}")

    def _selected(self):
        selected = self._tree.selectedItems()
        return selected[0] if selected else None

    def _open_row_context_menu(self, position: QtCore.QPoint) -> None:
        item = self._tree.itemAt(position)
        if item is None:
            return
        self._tree.setCurrentItem(item)
        menu = QtWidgets.QMenu(self.widget)
        action_rename = menu.addAction("Rename…")
        if self._tabs.currentIndex() == 1 and item.parent() is None:
            action_rename.setEnabled(False)
            action_rename.setToolTip("Rename the projection in Discovery")
        menu.addSeparator()
        action_remove = menu.addAction("Remove…")
        selected = self._exec_row_context_menu(menu, self._tree.viewport().mapToGlobal(position))
        if selected == action_rename:
            self._rename()
        elif selected == action_remove:
            self._delete()

    @staticmethod
    def _exec_row_context_menu(
        menu: QtWidgets.QMenu,
        global_position: QtCore.QPoint,
    ) -> QtGui.QAction | None:
        return menu.exec(global_position)

    def _update_actions(self) -> None:
        enabled = self.has_groups()
        self._options_button.setEnabled(enabled)
        self._export_action.setEnabled(enabled)
        self._add_to_metadata_action.setEnabled(enabled)

    def _changed(self, message: str) -> None:
        self.refresh()
        if self._changed_callback is not None:
            self._changed_callback()
        self._show_status(message)

    def _repository(self) -> MetadataGroupRepository:
        return MetadataGroupRepository(self._project.paths.metadata_groups_database)

    def _service(self) -> MetadataGroupService:
        return MetadataGroupService(
            self._repository(),
            MetadataRepository(self._project.paths.metadata_database, self._project.paths.metadata_columns),
        )

    def _show_status(self, message: str) -> None:
        if self._status_callback is not None:
            self._status_callback(message)
