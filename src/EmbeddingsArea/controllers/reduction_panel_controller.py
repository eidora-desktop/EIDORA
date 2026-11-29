"""Binder for one Vector Data card's Designer-owned Reduction tab."""
from pathlib import Path
from PySide6 import QtCore, QtWidgets
from shared.qt.widgets import require_child
from shared.qt.item_views import configure_parameter_checkbox, fit_parameter_table_rows
from EmbeddingsArea.reduction.domain import ReductionRequest
from EmbeddingsArea.reduction.parameters import (
    METRICS, maximum_dimensions, storage_estimate, validate_request,
)


def _size(value):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1000 or unit == "TB":
            return f"{value:,.1f} {unit}"
        value /= 1000


class ReductionPanelController(QtCore.QObject):
    def __init__(self, widget, run_id, coordinator):
        super().__init__(widget)
        self.widget, self.run_id, self.coordinator = widget, run_id, coordinator
        self.dataset = self.run_record = None
        self._summary_key = None
        self._source_itemsize = 4
        self._inspection_error = ""
        self._automatic_name = True
        self.method = self.find(QtWidgets.QComboBox, "combo_reduction_method")
        for index, value in enumerate(("pca", "umap", "mds")):
            self.method.setItemData(index, value)
        self.incremental = self.find(QtWidgets.QCheckBox, "check_reduction_incremental")
        self.target = self.find(QtWidgets.QSpinBox, "spin_reduction_dimensions")
        self.name = self.find(QtWidgets.QLineEdit, "edit_reduction_name")
        self.estimate = self.find(QtWidgets.QLabel, "label_reduction_storage")
        self.result = self.find(QtWidgets.QLabel, "label_reduction_result")
        self.start = self.find(QtWidgets.QPushButton, "button_reduce_dimensions")
        self.metric = self.find(QtWidgets.QComboBox, "combo_reduction_metric")
        for index, value in enumerate(METRICS):
            self.metric.setItemData(index, value)
        self.neighbors = self.find(QtWidgets.QSpinBox, "spin_reduction_neighbors")
        self.min_dist = self.find(QtWidgets.QDoubleSpinBox, "spin_reduction_min_dist")
        self.parameters = self.find(QtWidgets.QTableWidget, "table_reduction_parameters")
        self.defaults = self.find(QtWidgets.QPushButton, "button_reduction_defaults")
        self._install_parameter_editors()
        self.result.hide()
        self.defaults.clicked.connect(self._reset_defaults)
        self.method.currentIndexChanged.connect(self._method_changed)
        self.metric.currentIndexChanged.connect(self._settings_changed)
        self.incremental.toggled.connect(self._settings_changed)
        self.name.textEdited.connect(self._name_edited)
        for control in (self.target, self.neighbors, self.min_dist):
            control.valueChanged.connect(self._settings_changed)
        self.start.clicked.connect(self._start)
        self._method_visibility()
        widget.installEventFilter(self)

    def find(self, kind, name):
        return require_child(self.widget, kind, name)

    def _install_parameter_editors(self):
        configure_parameter_checkbox(self.incremental)
        table = self.parameters
        table.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for row, editor in enumerate((self.target, self.incremental, self.metric, self.neighbors, self.min_dist)):
            table.setCellWidget(row, 1, editor)
            table.item(row, 0).setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
            table.item(row, 0).setToolTip(editor.toolTip())
        self.find(QtWidgets.QWidget, "panel_reduction_editors").hide()

    def _method_visibility(self):
        method = self.method.currentData()
        self.incremental.setVisible(method == "pca")
        self.parameters.setRowHidden(1, method != "pca")
        self.parameters.setRowHidden(2, method == "pca")
        self.parameters.setRowHidden(3, method != "umap")
        self.parameters.setRowHidden(4, method != "umap")
        fit_parameter_table_rows(self.parameters)

    def _method_changed(self, *_):
        self._method_visibility()
        self.target.setValue(min(15 if self.method.currentData() == "umap" else 48, self.target.maximum()))
        self._settings_changed()

    def _reset_defaults(self):
        self.incremental.setChecked(False)
        self.metric.setCurrentIndex(0)
        self.neighbors.setValue(min(30, self.neighbors.maximum()))
        self.min_dist.setValue(0)
        self._method_changed()

    def update(self, run, dataset, model_label=""):
        self.run_id = run.id
        self._model_name = (model_label or run.selected_model_id) if run.selected_model_id else run.label
        first = self.dataset is None
        self.run_record, self.dataset = run, dataset
        maximum = max(1, maximum_dimensions(dataset.item_count, dataset.dimensions)) if dataset else 1
        with QtCore.QSignalBlocker(self.target):
            self.target.setMaximum(maximum)
            if first:
                self.target.setValue(min(15 if self.method.currentData() == "umap" else 48, maximum))
        with QtCore.QSignalBlocker(self.neighbors):
            self.neighbors.setMaximum(max(2, dataset.item_count - 1) if dataset else 30)
            if first:
                self.neighbors.setValue(min(30, self.neighbors.maximum()))
        if self.widget.isVisible():
            self._inspect()
        self._settings_changed()

    def eventFilter(self, watched, event):
        if watched is self.widget and event.type() == QtCore.QEvent.Type.Show:
            self._inspect()
            self._settings_changed()
        return super().eventFilter(watched, event)

    def _inspect(self):
        if not self.dataset or not self.dataset.artifact_path:
            return
        key = (self.dataset.artifact_path, self.dataset.updated_at)
        if key == self._summary_key:
            return
        try:
            from EmbeddingsArea.reduction.repository import inspect_source
            _, _, dtype = inspect_source(Path(self.dataset.artifact_path))
            self._source_itemsize = dtype.itemsize
            self._summary_key = key
            self._inspection_error = ""
        except Exception as exc:
            self._inspection_error = f"Cannot inspect vector data: {exc}"

    def _name_edited(self, _text):
        self._automatic_name = False
        self._settings_changed()

    def _request(self):
        method = self.method.currentData()
        if method == "pca" and self.incremental.isChecked():
            method = "incremental_pca"
        return ReductionRequest(method=method, dimensions=self.target.value(),
            label=self.name.text().strip(),
            metric=self.metric.currentData(), n_neighbors=self.neighbors.value(), min_dist=self.min_dist.value())

    def _settings_changed(self, *_args):
        request = self._request()
        active = self.coordinator.state("reduction", self.run_id)
        busy = active is not None and active.state in {"queued", "running", "cancelling"}
        if self._automatic_name and self.run_record:
            suffix = {"pca": "PCA", "incremental_pca": "PCAin", "umap": "UMAP", "mds": "MDS"}[request.method]
            self.name.setText(f"{self._model_name} ({suffix}_{request.dimensions})")
        for control in (self.method, self.incremental, self.target, self.metric, self.neighbors,
                        self.min_dist, self.name, self.defaults):
            control.setEnabled(self.dataset is not None and not busy)
        blocked = self.coordinator.reduction_source_busy(self.run_id) if hasattr(self.coordinator, "reduction_source_busy") else False
        settings_error = ""
        if self.dataset:
            try:
                validate_request(request, self.dataset.item_count, self.dataset.dimensions)
            except ValueError as exc:
                settings_error = str(exc)
        self.start.setEnabled(self.dataset is not None and not busy and not blocked
                              and not settings_error and not self._inspection_error)
        self.method.setToolTip({
            "pca": "Retains major variation. Retained variance does not measure cluster quality.",
            "incremental_pca": "Fits PCA in batches to limit memory use. Results are approximate.",
            "umap": "Emphasizes neighborhoods and changes density and separation. Compare clusters with the original vectors.",
            "mds": "Approximates the selected distances. Lower stress indicates a closer fit, not better clusters.",
        }[request.method])
        if self.dataset:
            original, reduced = storage_estimate(self.dataset.item_count, self.dataset.dimensions,
                                                 request.dimensions, self._source_itemsize)
            self.estimate.setText(f"Vector size: {_size(original)} → {_size(reduced)}")
            self.estimate.setToolTip("Estimated vector values only; excludes metadata and saved transforms. Temporary disk space is required.")
        else:
            self.estimate.clear()
        self.estimate.setVisible(bool(self.estimate.text()))
        self.result.setText(self._inspection_error or settings_error)
        self.result.setVisible(bool(self.result.text()))

    def _start(self):
        self._settings_changed()
        if not self.start.isEnabled():
            return
        request = self._request()
        try:
            self.coordinator.submit_reduction(self.run_id, request)
        except MemoryError as exc:
            QtWidgets.QMessageBox.warning(self.widget, "Not enough RAM", str(exc))
        except Exception as exc:
            self.result.setText(str(exc))
            self.result.show()
