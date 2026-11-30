"""Vector Data cards combining embedding work, outputs, and clustering."""
from __future__ import annotations
from shared.qt import message_dialogs

import logging
from functools import partial
from pathlib import Path
from PySide6 import QtCore, QtWidgets

from shared.qt import name_dialog

from shared.qt import file_dialogs

from EmbeddingsArea.controllers.clustering_dialog_controller import ClusteringDialogController
from EmbeddingsArea.controllers.vector_data_card_controller import VectorDataCardController
from EmbeddingsArea.domain import EmbeddingRunState
from shared.qt.item_views import configure_panel_item_view
from shared.qt.panel_controller import UiPanelController
from shared.qt.panel_rows import schedule_row_layout
from shared.qt.widgets import delete_removed_widgets, require_child

_ACTIVE = {"queued", "running", "cancelling"}
_RECOVERABLE = {EmbeddingRunState.PAUSED, EmbeddingRunState.INTERRUPTED, EmbeddingRunState.FAILED}
LOGGER = logging.getLogger(__name__)


class _VectorDataTreeItem(QtWidgets.QTreeWidgetItem):
    """Sort without detaching live card widgets from their model rows."""

    order = 0

    def __lt__(self, other):
        return self.order < other.order


class VectorDataPanelController(UiPanelController):
    package = "EmbeddingsArea"
    ui_path = "ui/vector_data_panel.ui"

    def __init__(self, *args, coordinator, **kwargs):
        self._session = None
        self._coordinator = coordinator
        self._groups_changed = self._show_groups = self._metadata_changed = None
        self._run_again_callback = None
        self._cards, self._items, self._dialogs = {}, {}, set()
        self._running_embedding_ids = set()
        super().__init__(*args, **kwargs)

    def _wire(self):
        self._tree = require_child(self._widget, QtWidgets.QTreeWidget, "tree_vector_data_runs")
        self._import = require_child(self._widget, QtWidgets.QPushButton, "button_import_embeddings")
        configure_panel_item_view(self._tree)
        self._tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self._tree.itemExpanded.connect(self._sync_card_expansion)
        self._tree.itemCollapsed.connect(self._sync_card_expansion)
        self._import.clicked.connect(self._import_embeddings)
        self._coordinator.changed.connect(self.refresh)
        self._coordinator.progress.connect(self._progress)
        self._coordinator.output_ready.connect(self._output_ready)
        self._coordinator.reduction_started.connect(self._reduction_started)
        self._coordinator.reduction_memory_warning.connect(self._show_reduction_memory_warning,
                                                          QtCore.Qt.ConnectionType.QueuedConnection)
        self._coordinator.groups_changed.connect(self._notify_groups_changed)
        self._import.setEnabled(False)
        self._render_empty("Open or create a project to view vector data.")

    def _show_reduction_memory_warning(self, message):
        QtWidgets.QMessageBox.warning(self._widget, "Not enough RAM", message)

    def set_session(self, session): self._session = session
    def set_run_again_callback(self, callback): self._run_again_callback = callback
    def set_groups_changed_callback(self, callback): self._groups_changed = callback
    def set_show_groups_callback(self, callback): self._show_groups = callback
    def set_metadata_changed_callback(self, callback): self._metadata_changed = callback

    def set_project(self, project):
        if project != self._project:
            self._clear_cards()
        super().set_project(project)
        self.refresh()

    def shutdown(self):
        for controller in tuple(self._dialogs):
            if hasattr(controller, "shutdown"): controller.shutdown()
        self._dialogs.clear()
        self._clear_cards()

    def refresh(self):
        enabled = self._project is not None and self._session is not None
        self._import.setEnabled(enabled)
        if not enabled:
            self._clear_cards(); self._render_empty("Open or create a project to view vector data."); return
        try:
            datasets = {value.run_id: value for value in self._session.datasets.list_datasets()}
            runs = [
                run for run in self._session.runs.list_runs()
                if run.state != EmbeddingRunState.DRAFT or self._coordinator.state("embedding", run.id)
            ]
            saved_ids = {run.id for run in runs}
            runs.extend(run for run in self._coordinator.reduction_card_runs() if run.id not in saved_ids)
            runs.sort(key=lambda run: self._sort_key(run, datasets.get(run.id)))
            details = {}
            for run in runs:
                records = list(self._session.clusters.list_cluster_results(run.id)) if run.id in datasets else []
                records.sort(key=lambda value: str(value.get("created_at", "")), reverse=True)
                details[run.id] = records, self._model_label(run.selected_model_id)
        except Exception as exc:  # noqa: BLE001
            message = f"Vector data refresh failed; displayed results may be out of date: {exc}"
            if self._cards:
                self._show_status(message)
            else:
                self._render_empty(message)
            return
        if not runs:
            self._clear_cards(); self._render_empty("No vector data yet. Select a model on the left and click Run, or import an existing dataset."); return
        scroll_value = self._tree.verticalScrollBar().value()
        self._remove_empty()
        current = {run.id for run in runs}
        for identity in tuple(self._cards):
            if identity not in current: self._remove_card(identity)
        running_ids = set()
        for position, run in enumerate(runs):
            card = self._cards.get(run.id) or self._create_card(run.id)
            self._items[run.id].order = position
            self._items[run.id].setData(0, QtCore.Qt.ItemDataRole.AccessibleTextRole, run.label)
            dataset = datasets.get(run.id)
            records, model_label = details[run.id]
            card.update(run, dataset, records, model_label, self._info_loader(run, dataset, model_label))
            live = self._coordinator.state("embedding", run.id)
            if live is not None and live.state == "running":
                running_ids.add(run.id)
            self._resize_card(run.id)
        # Follow starts, not refreshes or queue admission, so user toggles persist.
        started_ids = running_ids - self._running_embedding_ids
        for run in runs:
            if run.id in started_ids:
                for identity, card in self._cards.items():
                    if identity == run.id:
                        card.tabs.setCurrentWidget(card.progress_tab)
                    card.toggle.setChecked(identity == run.id)
        self._running_embedding_ids = running_ids
        self._tree.sortItems(0, QtCore.Qt.SortOrder.AscendingOrder)
        self._tree.verticalScrollBar().setValue(scroll_value)

    def select_output(self, kind, identity):
        cluster_id = identity if kind == "clustering" else None
        if cluster_id and self._session:
            record = self._session.clusters.repository.get(identity)
            run_id = str(record.get("run_id")) if record else ""
        else: run_id = identity
        card = self._cards.get(run_id)
        if card is None: self.refresh(); card = self._cards.get(run_id)
        if card:
            if kind == "reduction":
                card.toggle.setChecked(True)
                card.tabs.setCurrentWidget(card.progress_tab)
            if cluster_id: card.select_cluster(cluster_id)
            self._tree.scrollToItem(self._items[run_id])

    @QtCore.Slot(str)
    def _reduction_started(self, identity):
        self.select_output("reduction", identity)

    def open_clustering(self, run_id=None, result_id=None, duplicate=False):
        if self._session is None: return
        card = self._cards.get(run_id)
        dataset = card.dataset if card is not None else None
        if run_id is None:
            datasets = self._session.datasets.list_datasets()
            if not datasets: self._show_status("Create or import vector data before running clustering."); return
            labels = [value.name for value in datasets]
            label, accepted = QtWidgets.QInputDialog.getItem(self._widget, "Add Clustering", "Vector data", labels, 0, False)
            if not accepted: return
            dataset = datasets[labels.index(label)]
            run_id = dataset.run_id
        created = result_id is None or duplicate
        try:
            if result_id is None: record = self._session.clusters.create_draft(run_id)
            else:
                source = self._session.clusters.repository.get(result_id)
                record = self._session.clusters.create_draft(run_id, source=source) if duplicate else source
        except Exception as exc:  # noqa: BLE001
            self._show_status(str(exc)); return
        controller = ClusteringDialogController(self._coordinator, record, dataset=dataset)
        try:
            accepted = controller.widget.exec() == QtWidgets.QDialog.DialogCode.Accepted
        finally:
            controller.dispose()
        if created and not accepted:
            try:
                self._session.clusters.delete_result(str(record["id"]))
            except (KeyError, ValueError):
                pass
        self.refresh()

    def open_reduction(self, run_id, *, recipe=None):
        if self._session is None:
            return
        from EmbeddingsArea.controllers.reduction_dialog_controller import ReductionDialogController
        try:
            dataset = next((value for value in self._session.datasets.list_datasets()
                            if value.run_id == run_id), None)
            if dataset is None:
                raise ValueError("The original source vector data is no longer available. Choose another source to reduce.")
            run = self._session.runs.require_run(run_id)
            controller = ReductionDialogController(self._coordinator, run, dataset, recipe=recipe)
        except Exception as exc:
            self._show_status(str(exc))
            return
        self._dialogs.add(controller)
        try:
            controller.widget.exec()
        finally:
            controller.dispose()
            self._dialogs.discard(controller)

    def refresh_clustering_groups(self): self.refresh()

    def _create_card(self, run_id):
        card = VectorDataCardController(self._tree, run_id, coordinator=self._coordinator, on_action=self._card_action, on_cluster_action=self._cluster_action)
        item = _VectorDataTreeItem([""])
        item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsSelectable)
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, run_id)
        item.setChildIndicatorPolicy(QtWidgets.QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        self._tree.addTopLevelItem(item)
        self._tree.setItemWidget(item, 0, card.widget)
        card.toggle.toggled.connect(item.setExpanded)
        card.resized.connect(lambda key=run_id: self._resize_card(key))
        self._cards[run_id], self._items[run_id] = card, item
        return card

    def _sync_card_expansion(self, item):
        card = self._cards.get(item.data(0, QtCore.Qt.ItemDataRole.UserRole))
        if card is not None:
            card.toggle.setChecked(item.isExpanded())

    def _resize_card(self, run_id):
        card, item = self._cards.get(run_id), self._items.get(run_id)
        if card and item and item.sizeHint(0).height() != card.widget.minimumHeight():
            item.setSizeHint(0, QtCore.QSize(0, card.widget.minimumHeight()))
            schedule_row_layout(self._tree)

    def _card_action(self, run_id, action, payload):
        if action == "resume": self._submit_embedding(run_id)
        elif action == "pause": self._coordinator.pause_embedding(run_id)
        elif action == "cancel": self._coordinator.cancel("embedding", run_id)
        elif action == "cluster": self.open_clustering(run_id)
        elif action == "reduce": self.open_reduction(run_id)
        elif action == "menu": self._run_menu(run_id, payload)

    def _run_menu(self, run_id, anchor):
        reduction = self._coordinator.active_reduction(run_id)
        if reduction is not None:
            self._show_status(f"Wait for reduction to finish, or cancel it in the Progress tab of '{reduction.title}'.")
            return
        reduction = self._coordinator.reduction_state(run_id)
        if reduction is not None and reduction.display_run is not None and reduction.state in {"failed", "cancelled"}:
            menu = QtWidgets.QMenu(anchor)
            retry = menu.addAction("Retry…")
            menu.addSeparator()
            dismiss = menu.addAction("Dismiss")
            selected = menu.exec(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height())))
            if selected == retry:
                self.open_reduction(reduction.source_run_id, recipe=reduction.operation)
            elif selected == dismiss:
                QtCore.QTimer.singleShot(0, self.widget, lambda: self._coordinator.dismiss_reduction(run_id))
            return
        run = self._session.runs.require_run(run_id)
        dataset = next((v for v in self._session.datasets.list_datasets() if v.run_id == run_id), None)
        live = self._coordinator.state("embedding", run_id); active = live is not None and live.state in _ACTIVE
        clustering_active = self._run_has_active_clustering(run_id)
        card = self._cards.get(run_id)
        recipe = None
        summary_error = ""
        if dataset and card is not None:
            try:
                recipe = (card._artifact_summary().get("provenance") or {}).get("reduction")
            except (OSError, ValueError) as exc:
                summary_error = f"Cannot read vector data: {exc}"
        checkpoint = self._session.runs.inspect_run_checkpoint(run_id)
        menu = QtWidgets.QMenu(anchor)
        model_run = bool(run.selected_model_id) and not recipe and not summary_error
        resume = menu.addAction("Resume") if model_run and run.state in _RECOVERABLE and checkpoint.get("resumable") else None
        retry = menu.addAction("Retry…") if model_run and dataset is None and not active and resume is None else None
        again = menu.addAction("Run Again…") if dataset else None
        if again is not None:
            again.setEnabled(bool(recipe or model_run) and run.state == EmbeddingRunState.COMPLETED and not active)
            if not again.isEnabled():
                again.setToolTip(summary_error or "Complete a model run successfully before using Run Again")
        reduce = menu.addAction("Reduce Dimensions…") if dataset else None
        if reduce is not None:
            reduce.setEnabled(not self._coordinator.reduction_source_busy(run_id))
        if any(action is not None for action in (resume, retry, again, reduce)):
            menu.addSeparator()
        rename = menu.addAction("Rename…"); export = menu.addAction("Export Data…") if dataset else None
        cite = menu.addAction("Methods && Citations…") if dataset else None
        menu.addSeparator()
        if dataset:
            remove_label = "Remove…"
        elif run.state in {EmbeddingRunState.FAILED, EmbeddingRunState.CANCELLED, EmbeddingRunState.INTERRUPTED} and not checkpoint.get("resumable"):
            remove_label = "Dismiss"
        else:
            remove_label = "Discard"
        remove = menu.addAction(remove_label)
        rename.setEnabled(not active)
        remove.setEnabled(not active and not clustering_active)
        if clustering_active:
            remove.setToolTip("Wait for clustering to finish before removing this vector data")
        selected = menu.exec(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height())))
        if selected is None or not selected.isEnabled():
            return
        if selected == resume: self._submit_embedding(run_id)
        elif selected == reduce: self.open_reduction(run_id)
        elif selected == again and recipe:
            self.open_reduction(recipe.get("source_run_id", ""), recipe=recipe)
        elif selected in {retry, again} and self._run_again_callback: self._run_again_callback(run_id)
        elif selected == rename: self._rename_dataset(run_id)
        elif selected == cite and cite is not None: self._cite_run(run_id)
        elif selected == export: self._export(run_id)
        elif selected == remove: self._delete_dataset(run_id, published=dataset is not None)

    def _cluster_action(self, identity, action, anchor):
        if action != "menu" or self._session is None: return
        record = self._session.clusters.repository.get(identity)
        if not record: return
        live = self._coordinator.state("clustering", identity); active = live is not None and live.state in _ACTIVE
        state = str(record.get("state", "draft")); menu = QtWidgets.QMenu(anchor)
        cancel = menu.addAction("Cancel") if active else None
        show = menu.addAction("Show Groups") if state == "completed" else None
        retry = menu.addAction("Run Again…" if state == "completed" else "Retry…") if not active and state != "draft" else None
        configure = menu.addAction("Configure…") if not active and state == "draft" else None
        if any(item is not None for item in (cancel, show, retry, configure)):
            menu.addSeparator()
        rename = menu.addAction("Rename…")
        cite = menu.addAction("Methods && Citations…") if state == "completed" else None
        menu.addSeparator()
        remove = menu.addAction("Remove")
        rename.setEnabled(not active); remove.setEnabled(not active)
        selected = menu.exec(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height())))
        if selected is None or not selected.isEnabled():
            return
        if selected == cancel: self._coordinator.cancel("clustering", identity)
        elif selected == show and self._show_groups: self._show_groups(record.get("group_set_id"))
        elif selected == retry: self.open_clustering(str(record["run_id"]), identity, True)
        elif selected == configure: self.open_clustering(str(record["run_id"]), identity)
        elif selected == cite and cite is not None: self._cite_run(str(record["run_id"]), record)
        elif selected == rename: self._rename_cluster(record)
        elif selected == remove: self._remove_cluster(record)

    def _cite_run(self, run_id, cluster=None):
        from project.methods_service import ProjectMethodsService
        from shared.qt.methods_citations_dialog import MethodsCitationsDialogController
        try:
            key = f"clustering:{cluster['id']}" if cluster is not None else f"embedding:{run_id}"
            report = ProjectMethodsService(self._project).load(key)
        except (OSError, ValueError) as exc:
            self._show_status(f"Methods report unavailable: {exc}")
            return
        MethodsCitationsDialogController().exec(report)

    def _submit_embedding(self, run_id):
        configuration = self._session.service.get_embedding_run_configuration(run_id)
        thumbnails = any(v.scope == "run" and v.parameter_id == "create_thumbnails" and v.value.lower() in {"1", "true", "yes"} for v in configuration.parameter_values)
        try: self._coordinator.submit_embedding(run_id, create_thumbnails=thumbnails)
        except Exception as exc: self._show_status(str(exc))

    def _info_loader(self, run, dataset, model_label):
        state = self._coordinator.reduction_state(run.id)
        if dataset is None and state is not None:
            from EmbeddingsArea.reporting import vector_info_rows
            return partial(vector_info_rows, run, None, {"provenance": {"reduction": dict(state.operation)}},
                           [], model_label, [])
        from EmbeddingsArea.service import load_vector_info
        # Capture plain services/data, never a callback that closes over this
        # panel or looks up whichever project is current when the worker runs.
        return partial(load_vector_info, self._session, run, dataset, model_label)

    def _model_label(self, model_id):
        if not model_id: return "Imported"
        model = self._session.model_catalog.get_model(model_id)
        return model.label if model else model_id

    def _rename_dataset(self, run_id):
        run = self._session.runs.require_run(run_id)
        value, accepted = name_dialog.prompt_name(
            "Rename Vector Data",
            text=run.label, accept_text='Rename',
            existing_names=[item.label for item in self._session.runs.list_runs() if item.id != run_id],
        )
        if accepted and value.strip():
            try: self._session.datasets.rename_dataset(run_id, value.strip())
            except Exception as exc: self._show_status(str(exc))
            self.refresh()

    def _delete_dataset(self, run_id, *, published):
        reduction = self._coordinator.active_reduction(run_id)
        if reduction is not None:
            self._show_status("Cancel reduction before removing its source vector data.")
            return
        run = self._session.runs.require_run(run_id)
        live = self._coordinator.state("embedding", run_id)
        if live is not None and live.state in _ACTIVE:
            self._show_status("Cancel or pause this embedding run before removing it.")
            return
        if self._run_has_active_clustering(run_id):
            self._show_status("Cancel clustering before removing its vector data.")
            return
        if published and message_dialogs.confirm_action(self._widget, "Remove Vector Data", f"Remove '{run.label}' and its vector artifact?", QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No, QtWidgets.QMessageBox.StandardButton.No) != QtWidgets.QMessageBox.StandardButton.Yes: return
        try: self._session.datasets.delete_dataset(run_id)
        except Exception as exc: self._show_status(str(exc)); return
        self.refresh()

    def _run_has_active_clustering(self, run_id):
        for state in self._coordinator.states():
            if state.kind != "clustering" or state.state not in _ACTIVE:
                continue
            record = self._session.clusters.repository.get(state.id)
            if record is not None and str(record.get("run_id")) == run_id:
                return True
        return False

    def _rename_cluster(self, record):
        value, accepted = name_dialog.prompt_name(
            "Rename Clustering",
            text=str(record["label"]), accept_text='Rename',
            existing_names=(
                [item["label"] for item in self._session.clusters.repository.list() if item["id"] != record["id"]]
                + [group.name for group in self._session.clusters.repository.groups.list_group_sets()
                   if group.group_set_id != record.get("group_set_id")]
            ),
        )
        if not accepted or not value.strip():
            return
        try:
            self._session.clusters.rename_cluster_result(str(record["run_id"]), str(record["id"]), value.strip())
        except Exception as exc:
            self._show_status(str(exc))
            return
        if record.get("group_set_id"):
            self._notify_groups_changed()
        self.refresh()

    def _remove_cluster(self, record):
        try: deleted = self._session.clusters.delete_result(str(record["id"]), delete_groups=True)
        except Exception as exc: self._show_status(str(exc)); return
        if deleted and self._groups_changed: self._groups_changed()
        self.refresh()

    def _export(self, run_id):
        from EmbeddingsArea.controllers.embedding_export_dialog_controller import EmbeddingExportDialogController
        controller = EmbeddingExportDialogController(self._session.service, run_id, activity_manager=self._activity_manager, finished_callback=self._export_finished)
        self._dialogs.add(controller); controller.exec()
        if not controller.detached_export: self._dialogs.discard(controller)

    def _export_finished(self, controller, _result, error):
        self._dialogs.discard(controller)
        if error: self._show_status(f"Embedding export failed: {error}")

    def _import_embeddings(self):
        if self._session is None: return
        from EmbeddingsArea.controllers.embedding_import_dialog_controller import EmbeddingImportDialogController
        from EmbeddingsArea.exchange.importer import IMPORT_FILE_FILTER
        sources, _selected = file_dialogs.get_open_file_names(self._widget, "Import Embeddings", "", IMPORT_FILE_FILTER)
        if not sources:
            return
        groups = [sources]
        if len(sources) > 1:
            choice, accepted = QtWidgets.QInputDialog.getItem(
                self._widget, "Import embedding files", "These files contain",
                ["Parts of one embedding set", "Separate embedding sets"], 0, False,
            )
            if not accepted:
                return
            if choice == "Separate embedding sets":
                groups = [[source] for source in sources]
        for group in groups:
            controller = EmbeddingImportDialogController(self._session.service, [Path(source) for source in group], process_manager=getattr(self._activity_manager,"processes",None))
            if not controller.exec():
                break
            try:
                self.refresh()
                self.select_output("embedding", controller.imported_run_id)
                if self._metadata_changed:
                    self._metadata_changed()
            except Exception as exc:
                LOGGER.exception("Vectors were imported, but the display could not be refreshed")
                self._show_status(f"Embeddings imported; display refresh failed: {exc}")

    @QtCore.Slot(str, str, int, str)
    def _progress(self, kind, identity, value, detail):
        if kind == "embedding" and identity in self._cards:
            self._cards[identity].update_progress(value, detail)
        elif kind == "reduction" and identity in self._cards:
            self._cards[identity].update_reduction_progress()
        elif kind == "clustering":
            record = self._session.clusters.repository.get(identity) if self._session else None
            if record and str(record["run_id"]) in self._cards:
                self._cards[str(record["run_id"])].update_cluster_progress(identity, value, detail)

    @QtCore.Slot(str, str)
    def _output_ready(self, kind, identity):
        self.refresh(); self.select_output(kind, identity)
        if kind in {"embedding", "reduction"} and self._metadata_changed: self._metadata_changed()

    @QtCore.Slot()
    def _notify_groups_changed(self):
        if self._groups_changed:
            self._groups_changed()

    @staticmethod
    def _sort_key(run, dataset):
        group = 0 if run.state in {EmbeddingRunState.QUEUED, EmbeddingRunState.RUNNING} else 1 if run.state in _RECOVERABLE else 2
        timestamp = dataset.updated_at if dataset else run.updated_at
        return group, tuple(-ord(char) for char in str(timestamp))

    def _render_empty(self, message):
        self._remove_empty(); item = QtWidgets.QTreeWidgetItem([message]); item.setData(0, QtCore.Qt.ItemDataRole.UserRole, "empty")
        item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEnabled & ~QtCore.Qt.ItemFlag.ItemIsSelectable)
        self._tree.addTopLevelItem(item)

    def _remove_empty(self):
        for index in range(self._tree.topLevelItemCount() - 1, -1, -1):
            if self._tree.topLevelItem(index).data(0, QtCore.Qt.ItemDataRole.UserRole) == "empty": self._tree.takeTopLevelItem(index)

    def _remove_card(self, run_id):
        item, card = self._items.pop(run_id, None), self._cards.pop(run_id, None)
        if item is not None and self._tree.indexOfTopLevelItem(item) >= 0:
            self._tree.takeTopLevelItem(self._tree.indexOfTopLevelItem(item))
        if card is not None:
            delete_removed_widgets(self._tree, [card.widget])

    def _clear_cards(self):
        for identity in tuple(self._cards): self._remove_card(identity)
        self._running_embedding_ids.clear()
        self._remove_empty()
