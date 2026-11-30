from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from MetadataArea.controllers.metadata_groups_export_selection_panel_controller import (
    MetadataGroupsExportSelectionPanelController,
)
from MetadataArea.domain import (
    MetadataGroupExportDestination,
    MetadataGroupExportLayout,
    MetadataGroupExportRequest,
    MetadataGroupExportResult,
)
from MetadataArea.group_service import MetadataGroupService
from MetadataArea.values import display_value
from shared.qt import file_dialogs
from shared.qt.message_dialogs import show_error
from shared.qt.table_preview import set_preview_continuation
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import require_child


class MetadataGroupsExportDialogController:
    """Keep selection, settings and preview stable while the export choices change."""

    _MEMBERSHIPS = (
        (MetadataGroupExportLayout.GROUP_LISTS,
         "One row per item, with a list of groups in each source column. Items without memberships get an empty list."),
        (MetadataGroupExportLayout.MEMBERSHIP_COLUMNS,
         "One row per item, with a true/false column for each group."),
        (MetadataGroupExportLayout.CLUSTER_ASSIGNMENTS,
         "One row per item, with an integer column per clustering result. Unassigned items are blank; Noise is -1."),
    )
    _FORMATS = {"csv": "CSV files (*.csv)", "tsv": "TSV files (*.tsv)",
                "json": "JSON files (*.json)", "xml": "XML files (*.xml)"}

    def __init__(self, parent, service: MetadataGroupService, *, activity_manager=None,
                 project=None, selected_group_ids: tuple[str, ...] | None = None,
                 destination: MetadataGroupExportDestination = MetadataGroupExportDestination.FILE) -> None:
        self._service = service
        self._activity_manager = activity_manager
        self._project = project
        self._initial_group_ids = selected_group_ids
        self._dialog = None
        self._destination = destination
        self._connections = []
        self._selection_controller = None
        self._result: MetadataGroupExportResult | None = None

    def exec(self) -> MetadataGroupExportResult | None:
        metadata = self._destination == MetadataGroupExportDestination.METADATA
        form = "metadata_groups_add_to_metadata_dialog.ui" if metadata else "metadata_groups_export_dialog.ui"
        dialog = load_ui("MetadataArea", f"ui/{form}", None)
        self._dialog = dialog
        self._result = None
        dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        self._selection_controller = MetadataGroupsExportSelectionPanelController(
            dialog, self._service, project=self._project, selected_group_ids=self._initial_group_ids,
        )
        self._memberships = require_child(dialog, QtWidgets.QComboBox, "combo_export_memberships")
        self._organize = None if metadata else require_child(dialog, QtWidgets.QComboBox, "combo_export_organize")
        self._memberships_label = require_child(dialog, QtWidgets.QLabel, "label_export_memberships")
        if self._selection_controller.clusters_only_selection:
            self._memberships.setCurrentIndex(2)
        self._format = None if metadata else require_child(dialog, QtWidgets.QComboBox, "combo_export_format")
        self._layout_help = require_child(dialog, QtWidgets.QLabel, "label_export_layout_help")
        self._preview_stack = require_child(dialog, QtWidgets.QStackedWidget, "stack_export_preview")
        self._table = require_child(dialog, QtWidgets.QTableView, "table_export_group_preview")
        self._nested_preview = None if metadata else require_child(dialog, QtWidgets.QPlainTextEdit, "text_export_nested_preview")
        if self._nested_preview is not None:
            self._nested_preview.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        self._status = require_child(dialog, QtWidgets.QLabel, "label_export_preview_count")
        self._output_summary = dialog.findChild(QtWidgets.QLabel, "label_export_output_summary")
        self._export_button = require_child(dialog, QtWidgets.QPushButton, "button_export_groups")
        self._identifier = None if metadata else require_child(dialog, QtWidgets.QComboBox, "combo_export_group_identifier")
        if self._identifier is not None:
            self._identifier.setItemData(0, "id")
            for column in self._service.list_metadata_columns():
                if column.name != "id":
                    self._identifier.addItem(column.label, column.name)
        self._preview_model = QtGui.QStandardItemModel(dialog)
        self._table.setModel(self._preview_model)
        self._table.horizontalHeader().setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        self._table.horizontalHeader().setStretchLastSection(True)
        if self._format is not None:
            for index, value in enumerate(self._FORMATS):
                self._format.setItemData(index, value)
        self._bind(self._selection_controller.selection_changed, self._refresh)
        for combo in (self._organize, self._memberships, self._format, self._identifier):
            if combo is not None:
                self._bind(combo.currentIndexChanged, self._refresh)
        self._bind(self._export_button.clicked, self._export)
        self._bind(require_child(dialog, QtWidgets.QPushButton, "button_cancel_group_export").clicked, dialog.reject)
        self._refresh()
        try:
            if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                return self._result
            return None
        finally:
            for signal, slot in reversed(self._connections):
                signal.disconnect(slot)
            self._connections.clear()
            self._selection_controller.dispose()
            self._selection_controller = None
            dialog.close()
            self._dialog = None

    def _bind(self, signal, slot) -> None:
        signal.connect(slot)
        self._connections.append((signal, slot))

    def _refresh(self, *_args) -> None:
        metadata = self._destination == MetadataGroupExportDestination.METADATA
        clusters_only = self._selection_controller.clusters_only_selection
        nested = self._format is not None and self._format.currentData() in ("json", "xml")
        grouped = self._organize is not None and self._organize.currentIndex() == 1
        self._memberships.setVisible(not grouped)
        self._memberships_label.setVisible(not grouped)
        assignment_option = self._memberships.model().item(2)
        assignment_option.setEnabled(clusters_only)
        assignment_option.setToolTip("One integer column per clustering result" if clusters_only
                                     else "Select only groups from Clusters to use cluster numbers")
        if not clusters_only and self._memberships.currentIndex() == 2:
            with QtCore.QSignalBlocker(self._memberships):
                self._memberships.setCurrentIndex(0)
        layout, help_text = self._MEMBERSHIPS[self._memberships.currentIndex()]
        if grouped:
            layout = MetadataGroupExportLayout.GROUPS_WITH_MEMBERS
            help_text = "One row per group, containing its source, label or cluster number, and a list of member identifiers."
        if metadata:
            help_text += " Existing columns are kept; conflicting names receive a suffix."
        self._layout_help.setText(help_text)
        if self._output_summary is not None:
            organization = "groups" if grouped else "items"
            self._output_summary.setText(
                f"1 {self._format.currentText()} file · organized by {organization}"
                if self._selected_group_ids() else "Select groups to define the output."
            )
        self._preview_stack.setCurrentIndex(1 if nested else 0)
        if not self._selected_group_ids():
            self._preview_model.clear()
            if self._nested_preview is not None:
                self._nested_preview.clear()
            self._status.setText("Select at least one group to preview.")
            self._status.setToolTip("")
            self._export_button.setEnabled(False)
            return
        destination_path = ""
        export_format = "csv"
        if not metadata:
            suggested_name, _filters, export_format = self._file_dialog_options()
            destination_path = str(Path.home() / suggested_name)
        preview = self._service.preview_export(self._request(
            self._destination, destination_path=destination_path, export_format=export_format,
        ), limit=25, project=self._project)
        if nested:
            self._nested_preview.setPlainText(preview.text + ("\n..." if preview.output_row_count > len(preview.rows) else ""))
        else:
            self._preview_model.clear()
            self._preview_model.setHorizontalHeaderLabels(list(preview.output_columns))
            for row in preview.rows:
                items = [QtGui.QStandardItem(display_value(value)) for value in row]
                for item in items:
                    item.setEditable(False)
                self._preview_model.appendRow(items)
            set_preview_continuation(self._preview_model, len(preview.rows), preview.output_row_count)
            self._table.resizeColumnsToContents()
            for column in range(self._preview_model.columnCount()):
                self._table.setColumnWidth(column, min(260, max(120, self._table.columnWidth(column))))
        unit = "groups" if layout == MetadataGroupExportLayout.GROUPS_WITH_MEMBERS else "items" if nested else "rows"
        status = f"Preview: {len(preview.rows):,}/{preview.output_row_count:,} {unit} · {preview.distinct_member_count:,} unique items"
        if layout == MetadataGroupExportLayout.GROUPS_WITH_MEMBERS:
            status += " · Up to 25 identifiers per group"
        self._status.setText("\n".join((status, *preview.messages)))
        self._status.setToolTip("\n".join(preview.messages))
        self._export_button.setEnabled(preview.valid)

    def _request(self, destination: MetadataGroupExportDestination, *, destination_path: str = "",
                 export_format: str = "csv") -> MetadataGroupExportRequest:
        layout = (MetadataGroupExportLayout.GROUPS_WITH_MEMBERS
                  if self._organize is not None and self._organize.currentIndex() == 1
                  else self._MEMBERSHIPS[self._memberships.currentIndex()][0])
        return MetadataGroupExportRequest(
            group_ids=self._selected_group_ids(), destination=destination, layout=layout,
            destination_path=destination_path if destination == MetadataGroupExportDestination.FILE else "",
            export_format=export_format,
            identifier_column="id" if destination == MetadataGroupExportDestination.METADATA else str(self._identifier.currentData()),
        )

    def _selected_group_ids(self) -> tuple[str, ...]:
        return self._selection_controller.selected_group_ids if self._selection_controller is not None else ()

    def _export(self) -> None:
        if self._destination == MetadataGroupExportDestination.METADATA:
            self._accept(MetadataGroupExportDestination.METADATA)
            return
        suggested_name, filters, export_format = self._file_dialog_options()
        path, _selected_filter = file_dialogs.get_save_file_name(
            self._dialog, "Export Groups", str(Path.home() / suggested_name), filters,
        )
        if path:
            self._accept(MetadataGroupExportDestination.FILE,
                         destination_path=str(Path(path).with_suffix(f".{export_format}")), export_format=export_format)

    def _file_dialog_options(self) -> tuple[str, str, str]:
        export_format = str(self._format.currentData())
        return f"metadata_groups.{export_format}", self._FORMATS[export_format], export_format

    def _accept(
        self,
        destination: MetadataGroupExportDestination,
        *,
        destination_path: str = "",
        export_format: str = "csv",
    ) -> None:
        if self._dialog is None:
            return
        label = (
            "Writing groups to metadata…"
            if destination == MetadataGroupExportDestination.METADATA
            else "Exporting metadata groups…"
        )
        activity = (
            self._activity_manager.progress(label, value=10, total=100)
            if self._activity_manager is not None
            else None
        )
        try:
            if activity is not None:
                activity.update(value=30)
            self._result = self._service.export_groups(
                self._request(
                    destination,
                    destination_path=destination_path,
                    export_format=export_format,
                ), project=self._project
            )
            if activity is not None:
                activity.update(message="Metadata group export complete", value=100)
                activity.retain_completed()
        except Exception as exc:
            if activity is not None:
                activity.retain_failed(f"Metadata group export failed: {exc}")
            show_error(self._dialog, "Export Groups Failed", str(exc))
            self._refresh()
            return
        finally:
            if activity is not None:
                activity.finish()
        self._dialog.accept()
