"""Configure a new reduction output without owning its background job."""
from dataclasses import replace
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from EmbeddingsArea.reduction.domain import ReductionRequest
from EmbeddingsArea.reduction.parameters import METHOD_NAMES, METRICS, maximum_dimensions, storage_estimate, validate_request
from shared.qt.background_tasks import BackgroundTasks
from shared.qt.item_views import configure_parameter_checkbox, update_parameter_sections
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import fit_scrolled_dialog_to_contents, require_child


def _size(value):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1000 or unit == "TB":
            return f"{value:,.1f} {unit}"
        value /= 1000


def _inspect_source(path, _progress):
    from EmbeddingsArea.reduction.repository import inspect_source
    _, _, dtype = inspect_source(Path(path))
    return dtype.itemsize


class ReductionDialogController:
    def __init__(self, coordinator, run, dataset, *, recipe=None):
        self.widget = load_ui("EmbeddingsArea", "ui/reduction_dialog.ui")
        self.widget.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        self.coordinator, self.run_record, self.dataset = coordinator, run, dataset
        self.run_id = run.id
        self._connections = []
        self._automatic_name = True
        self._source_itemsize = 4
        self._inspection_error = ""
        self._inspecting = False
        self._disposed = False
        self._base_request = ReductionRequest()
        self.method = self.find(QtWidgets.QComboBox, "combo_reduction_method")
        self.method.clear()
        for value in ("pca", "umap", "mds"):
            self.method.addItem(METHOD_NAMES[value], value)
        self.incremental = self.find(QtWidgets.QCheckBox, "check_reduction_incremental")
        self.target = self.find(QtWidgets.QSpinBox, "spin_reduction_dimensions")
        self.name = self.find(QtWidgets.QLineEdit, "edit_reduction_name")
        self.estimate = self.find(QtWidgets.QLabel, "label_reduction_storage")
        self.result = self.find(QtWidgets.QLabel, "label_reduction_result")
        self.start = self.find(QtWidgets.QPushButton, "button_reduce_dimensions")
        self.metric = self.find(QtWidgets.QComboBox, "combo_reduction_metric")
        self.metric.clear()
        for value in METRICS:
            self.metric.addItem(value.capitalize(), value)
        self.neighbors = self.find(QtWidgets.QSpinBox, "spin_reduction_neighbors")
        self.min_dist = self.find(QtWidgets.QDoubleSpinBox, "spin_reduction_min_dist")
        self.parameters = self.find(QtWidgets.QTableWidget, "table_basic")
        self.advanced = self.find(QtWidgets.QTableWidget, "table_advanced")
        self.defaults = self.find(QtWidgets.QPushButton, "button_reduction_defaults")
        self.find(QtWidgets.QLabel, "label_source_title").setText(run.label)
        self.find(QtWidgets.QLabel, "label_source_title").setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.find(QtWidgets.QLabel, "label_input_summary").setText(
            f"{dataset.item_count:,} vectors · {dataset.dimensions:,} dimensions")
        self.target.setMaximum(max(1, maximum_dimensions(dataset.item_count, dataset.dimensions)))
        self.neighbors.setMaximum(max(2, dataset.item_count - 1))
        self._install_parameter_editors()
        self._reset_defaults()
        if recipe:
            self._restore(recipe)
        self._bind(self.defaults.clicked, self._reset_defaults)
        self._bind(self.method.currentIndexChanged, self._reset_defaults)
        self._bind(self.metric.currentIndexChanged, self._settings_changed)
        self._bind(self.incremental.toggled, self._settings_changed)
        self._bind(self.name.textEdited, self._name_edited)
        for control in (self.target, self.neighbors, self.min_dist):
            self._bind(control.valueChanged, self._settings_changed)
        self._bind(self.start.clicked, self._start)
        self._bind(self.find(QtWidgets.QPushButton, "button_cancel").clicked, self.widget.reject)
        self._bind(coordinator.changed, self._settings_changed)
        self._tasks = BackgroundTasks(self.widget)
        self._bind(self._tasks.finished, self._inspected)
        self._bind(self._tasks.failed, self._inspection_failed)
        self._bind(self.widget.finished, self.dispose)
        if dataset.artifact_path:
            from functools import partial
            self._inspecting = True
            self._tasks.submit(0, partial(_inspect_source, str(dataset.artifact_path)))
        self._settings_changed()
        fit_scrolled_dialog_to_contents(self.widget, self.find(QtWidgets.QScrollArea, "scroll_reduction_form"))

    def find(self, kind, name):
        return require_child(self.widget, kind, name)

    def _bind(self, signal, slot):
        signal.connect(slot)
        self._connections.append((signal, slot))

    def dispose(self, *_):
        if self._disposed:
            return
        self._disposed = True
        self._tasks.shutdown()
        for signal, slot in reversed(self._connections):
            signal.disconnect(slot)
        self._connections.clear()

    def shutdown(self):
        self.widget.reject()
        self.dispose()

    def _install_parameter_editors(self):
        configure_parameter_checkbox(self.incremental)
        for table, rows in (
            (self.parameters, (("Dimensions", self.target), ("Distance", self.metric),
                               ("Neighbors", self.neighbors), ("Minimum distance", self.min_dist))),
            (self.advanced, (("Incremental PCA", self.incremental),)),
        ):
            table.setColumnCount(2)
            table.setRowCount(len(rows))
            table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
            for row, (label, editor) in enumerate(rows):
                item = QtWidgets.QTableWidgetItem(label + ":")
                item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip(editor.toolTip())
                table.setItem(row, 0, item)
                table.setCellWidget(row, 1, editor)
        self.find(QtWidgets.QWidget, "panel_reduction_editors").hide()
        controls = (self.method, self.name, self.target, self.metric, self.neighbors,
                    self.min_dist, self.incremental, self.defaults,
                    self.find(QtWidgets.QPushButton, "button_cancel"), self.start)
        for before, after in zip(controls, controls[1:]):
            QtWidgets.QWidget.setTabOrder(before, after)

    def _method_visibility(self):
        method = self.method.currentData()
        self.incremental.setVisible(method == "pca")
        self.advanced.setRowHidden(0, method != "pca")
        self.parameters.setRowHidden(1, method == "pca")
        self.parameters.setRowHidden(2, method != "umap")
        self.parameters.setRowHidden(3, method != "umap")
        update_parameter_sections(self.find(QtWidgets.QScrollArea, "scroll_parameters"),
                                  (self.parameters, self.advanced))

    def _reset_defaults(self, *_):
        self._base_request = ReductionRequest()
        controls = (self.incremental, self.metric, self.neighbors, self.min_dist, self.target)
        blockers = [QtCore.QSignalBlocker(control) for control in controls]
        self.incremental.setChecked(False)
        self.metric.setCurrentIndex(0)
        self.neighbors.setValue(min(30, self.neighbors.maximum()))
        self.min_dist.setValue(0)
        self.target.setValue(min(15 if self.method.currentData() == "umap" else 48, self.target.maximum()))
        del blockers
        self._method_visibility()
        self._settings_changed()

    def _restore(self, recipe):
        method = recipe["method"]
        settings = recipe.get("parameters") or {}
        # Preserve recorded settings which have no editor in this form too.
        self._base_request = ReductionRequest(
            seed=settings.get("random_state") if settings.get("random_state") is not None else 42,
            n_init=settings.get("n_init", 1), max_iter=settings.get("max_iter", 300),
            tolerance=settings.get("eps", 1e-6))
        self.method.setCurrentIndex(self.method.findData("pca" if method == "incremental_pca" else method))
        self.incremental.setChecked(method == "incremental_pca")
        self.target.setValue(recipe["dimensions"])
        self.metric.setCurrentIndex(self.metric.findData(settings.get("metric", "euclidean")))
        self.neighbors.setValue(settings.get("n_neighbors", 30))
        self.min_dist.setValue(settings.get("min_dist", 0))
        self.name.setText(recipe.get("output_label", ""))
        self._automatic_name = not bool(self.name.text())
        self._method_visibility()

    def _inspected(self, _revision, itemsize):
        self._inspecting = False
        self._source_itemsize = itemsize
        self._settings_changed()

    def _inspection_failed(self, _revision, message):
        self._inspecting = False
        self._inspection_error = f"Cannot inspect vector data: {message}"
        self._settings_changed()

    def _name_edited(self, _text):
        self._automatic_name = False
        self._settings_changed()

    def _request(self):
        method = self.method.currentData()
        if method == "pca" and self.incremental.isChecked():
            method = "incremental_pca"
        return replace(self._base_request, method=method, dimensions=self.target.value(),
                       label=self.name.text().strip(), metric=self.metric.currentData(),
                       n_neighbors=self.neighbors.value(), min_dist=self.min_dist.value())

    def _settings_changed(self, *_):
        if self._disposed:
            return
        request = self._request()
        if self._automatic_name:
            suffix = {"pca": "PCA", "incremental_pca": "PCAin", "umap": "UMAP", "mds": "MDS"}[request.method]
            self.name.setText(f"{self.run_record.label} ({suffix}_{request.dimensions})")
        error = self._inspection_error
        try:
            validate_request(request, self.dataset.item_count, self.dataset.dimensions)
        except ValueError as exc:
            error = error or str(exc)
        if self.coordinator.reduction_source_busy(self.run_id):
            error = error or "Wait for the active vector-data job to finish before reducing."
        self.start.setEnabled(not self._inspecting and not error)
        description = {
            "pca": "Retains major variation. Retained variance does not measure cluster quality.",
            "incremental_pca": "Fits PCA in batches to limit memory use. Results are approximate.",
            "umap": "Emphasizes neighborhoods and changes density and separation. Compare clusters with the original vectors.",
            "mds": "Approximates the selected distances. Lower stress indicates a closer fit, not better clusters.",
        }[request.method]
        self.find(QtWidgets.QLabel, "label_description").setText(description)
        original, reduced = storage_estimate(self.dataset.item_count, self.dataset.dimensions,
                                             request.dimensions, self._source_itemsize)
        self.estimate.setText("Inspecting source vector data…" if self._inspecting else
                              f"Vector size: {_size(original)} → {_size(reduced)}")
        self.estimate.setToolTip("Estimated vector values only; excludes metadata and saved transforms. Temporary disk space is required.")
        self.result.setText(error)
        self.result.setVisible(bool(error))

    def _start(self):
        self._settings_changed()
        if not self.start.isEnabled():
            return
        try:
            self.coordinator.submit_reduction(self.run_id, self._request())
        except Exception as exc:
            self.result.setText(str(exc))
            self.result.show()
            return
        self.widget.accept()
