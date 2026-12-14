"""Descriptor-driven configuration dialog for an embedding run."""
from __future__ import annotations

from functools import partial
from PySide6 import QtCore, QtGui, QtWidgets

from EmbeddingsArea.domain import (
    EmbeddingModelDescriptor,
    EmbeddingModelParameter,
    EmbeddingRunState,
)
from DiscoveryArea.thumbnails.repository import ThumbnailVariantRepository
from shared.qt.background_tasks import BackgroundTasks
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import fit_parameter_dialog_to_contents, require_child
from shared.qt.item_views import configure_parameter_checkbox
from shared.qt.parameter_layout import add_parameter_row, create_parameter_groups, parameter_editors, update_parameter_tree


class ModelExecutionDialogController:
    def __init__(self, session, project, *, run_id: str | None = None, model_id: str = "", discard_on_cancel: bool = False, activity_manager=None) -> None:
        self._session = session
        self._project = project
        self._created = run_id is None or discard_on_cancel
        if run_id is None:
            if not model_id:
                raise ValueError("Choose an installed model before configuring an embedding run.")
            label = session.service.next_default_embedding_run_label(model_id)
            run = session.service.create_draft_embedding_run(label)
            run = session.service.update_embedding_run_configuration(run.id, model_id=model_id)
            run_id = run.id
        self.run_id = run_id
        configuration = self._session.service.get_embedding_run_configuration(self.run_id)
        self._model_id = configuration.run.selected_model_id or model_id
        self._model = self._session.model_catalog.get_model(self._model_id) if self._model_id else None
        self.dialog = load_ui("EmbeddingsArea", "ui/model_execution_dialog.ui", None)
        self.dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        self._name = require_child(self.dialog, QtWidgets.QLineEdit, "edit_output_name")
        self._model_label = require_child(self.dialog, QtWidgets.QLabel, "label_model_value")
        self._inputs = require_child(self.dialog, QtWidgets.QFormLayout, "form_inputs")
        self._execution = require_child(self.dialog, QtWidgets.QFormLayout, "form_execution")
        self._parameters = require_child(self.dialog, QtWidgets.QTreeWidget, "tree_parameters")
        self._batch_mode = require_child(self.dialog, QtWidgets.QComboBox, "combo_batch_mode")
        self._preparation_summary = require_child(self.dialog, QtWidgets.QLabel, "label_preparation_summary")
        self._pairing_tasks = BackgroundTasks(self.dialog)
        self._pairing_sources = ()
        self._pairing_revision = 0
        self._pairing = None
        self._thumbnails = require_child(self.dialog, QtWidgets.QCheckBox, "check_create_thumbnails")
        note = require_child(self.dialog, QtWidgets.QLabel, "label_thumbnails_note")
        note.setVisible(bool(note.text()))
        self._error = require_child(self.dialog, QtWidgets.QLabel, "label_error")
        self._error.hide()
        self._run = require_child(self.dialog, QtWidgets.QPushButton, "button_run")
        self._input_combos: dict[str, QtWidgets.QComboBox] = {}
        self._required_input_ids: set[str] = set()
        self._parameter_readers: dict[tuple[str, str], callable] = {}
        self._parameter_widgets = {}
        self._connections = []
        self._finished = False
        self._name_warning = ""
        self._bind(self.dialog.finished, self._finish_dialog)
        self._bind(self._pairing_tasks.finished, self._pairing_ready)
        self._bind(self._pairing_tasks.failed, self._pairing_failed)
        self._load(configuration)
        from EmbeddingsArea.controllers.cuda_setup_controller import CudaSetupController

        self._cuda_setup = CudaSetupController(
            require_child(self.dialog, QtWidgets.QPushButton, "button_enable_cuda"),
            activity_manager=activity_manager,
            declared=bool(self._model and "CUDAExecutionProvider" in self._model.runtime_contract.get("execution_providers", [])),
        )
        self._bind(self._cuda_setup.ready, self._cuda_ready)
        self._bind(require_child(self.dialog, QtWidgets.QPushButton, "button_reset_preparation").clicked, self._reset_preparation)
        self._bind(self._name.textChanged, self._update_availability)
        self._bind(self._run.clicked, self._accept)
        require_child(self.dialog, QtWidgets.QPushButton, "button_cancel").clicked.connect(self.dialog.reject)
        self._update_availability()
        first_input = next(iter(self._input_combos.values()), self._name)
        first_input.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self._fit_dialog_to_screen()

    def exec(self) -> str | None:
        try:
            accepted = self.dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        finally:
            self.dispose()
        if accepted:
            self._created = False
            return self.run_id
        self._discard_unused_draft()
        return None

    def _bind(self, signal, slot):
        signal.connect(slot)
        self._connections.append((signal, slot))

    def dispose(self):
        self._cuda_setup.close()
        self._pairing_tasks.shutdown()
        # Release callbacks while the unparented dialog and its controller are
        # intact, rather than leaving Qt teardown to cyclic garbage collection.
        for signal, slot in reversed(self._connections):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass  # An editor may already have been deleted during teardown.
        self._connections.clear()
        self._parameter_readers.clear()

    def _cuda_ready(self) -> None:
        device = self._device_combo
        if device.findData("cuda") < 0:
            device.addItem("CUDA (NVIDIA GPU)", "cuda")
        device.setCurrentIndex(device.findData("cuda"))

    def _fit_dialog_to_screen(self) -> None:
        fit_parameter_dialog_to_contents(self.dialog)

    def _load(self, configuration) -> None:
        self._name.setText(configuration.run.label)
        self._model_label.setText(self._model.label if self._model is not None else self._model_id or "Unavailable model")
        self._model_label.setToolTip(self._model_id)
        details = []
        if self._model is not None:
            modalities = " + ".join(value.value for value in self._model.compatible_content_types)
            details.append(f"{modalities.capitalize()} embeddings" if modalities else "Embeddings")
            if self._model.output_dimensions:
                details.append(f"{self._model.output_dimensions:,} dimensions")
        subtitle = require_child(self.dialog, QtWidgets.QLabel, "label_model_details")
        subtitle.setText(" · ".join(details))
        subtitle.setVisible(bool(details))
        self._rebuild(configuration)
        variants = [variant for variant in ThumbnailVariantRepository(self._project.paths.root).list_variants()
                    if variant.preview_kind == "image"]
        saved = {
            (value.scope, value.parameter_id): value.value
            for value in configuration.parameter_values
        }
        default = not variants
        self._thumbnails.setChecked(
            saved.get(("run", "create_thumbnails"), str(default)).lower() in {"1", "true", "yes"}
        )
        supports_thumbnails = bool(
            self._model
            and any(value.value in {"image", "video"} for value in self._model.compatible_content_types)
        )
        show_thumbnails = not bool(variants) and supports_thumbnails
        self._thumbnails.setVisible(show_thumbnails)
        require_child(self.dialog, QtWidgets.QWidget, "panel_thumbnails").setVisible(show_thumbnails)

    def _rebuild(self, configuration) -> None:
        self._clear_form(self._inputs)
        self._clear_form(self._execution)
        self._basic_group, self._advanced_group = create_parameter_groups(self._parameters)
        self._preparation_summary.hide()
        require_child(self.dialog, QtWidgets.QLabel, "label_source_summary").hide()
        self._input_combos = {}
        self._required_input_ids = set()
        self._parameter_readers = {}
        self._parameter_widgets = {}
        self._device_combo = None
        model = self._model
        require_child(self.dialog, QtWidgets.QPushButton, "button_reset_preparation").setEnabled(False)
        require_child(self.dialog, QtWidgets.QWidget, "panel_execution_device").hide()
        self._parameters.hide()
        self._batch_mode.clear()
        if model is None:
            return
        saved_bindings = {value.input_id: value.source_id for value in configuration.input_bindings}
        sources = self._session.service.list_embedding_input_sources()
        self._source_summaries = {summary.source.id: summary for summary in sources}
        requirements = [
            value for value in model.input_requirements
            if value.visible and value.source_kind == "media_source"
        ]
        if not requirements and model.compatible_content_types:
            requirements = [type("Input", (), {"id": "source", "label": "Media source", "modality": model.compatible_content_types[0], "required": True})()]
        for requirement in requirements:
            if requirement.required:
                self._required_input_ids.add(requirement.id)
            combo = QtWidgets.QComboBox(self.dialog)
            combo.setObjectName(f"combo_input_{requirement.id}")
            combo.setSizeAdjustPolicy(
                QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            combo.setMinimumContentsLength(12)
            combo.setToolTip("Process available inputs from a registered file-based Media Source")
            combo.addItem("Select a Media Source" if requirement.required else "Not used", "")
            placeholder = combo.model().item(0)
            if requirement.required and isinstance(placeholder, QtGui.QStandardItem):
                placeholder.setForeground(QtGui.QBrush(QtGui.QColor("#e53935")))
            usable_source_ids: list[str] = []
            for summary in sources:
                if summary.source.content_type == requirement.modality:
                    item_count = max(0, summary.asset_count - summary.missing_count - summary.error_count)
                    usable = item_count > 0
                    if usable:
                        usable_source_ids.append(summary.source.id)
                    suffix = (
                        f"{item_count} {'input' if item_count == 1 else 'inputs'}"
                        if usable
                        else "no available inputs"
                    )
                    combo.addItem(summary.source.label, summary.source.id)
                    item = combo.model().item(combo.count() - 1)
                    if isinstance(item, QtGui.QStandardItem):
                        item.setEnabled(usable)
                        item.setToolTip(f"{suffix}\n{summary.source.path}")
                        if not usable:
                            item.setForeground(QtGui.QBrush(QtGui.QColor("#e53935")))
            selected = saved_bindings.get(requirement.id, "")
            if not selected and len(configuration.run.selected_source_ids) == 1:
                selected = configuration.run.selected_source_ids[0]
            if selected not in usable_source_ids:
                selected = ""
            if not selected and not configuration.run.selected_source_ids and len(usable_source_ids) == 1:
                selected = usable_source_ids[0]
            index = combo.findData(selected)
            combo.setCurrentIndex(index if index >= 0 else 0)
            label = "Media Source" if len(requirements) == 1 else requirement.label
            combo.setAccessibleName(label)
            self._inputs.addRow(label.rstrip(":"), combo)
            self._input_combos[requirement.id] = combo
            self._bind(combo.currentIndexChanged, self._update_availability)
        saved = {(value.scope, value.parameter_id): value.value for value in configuration.parameter_values}
        if model.runtime_adapter_id.startswith("onnx") or model.backend.casefold() == "onnx":
            device = QtWidgets.QComboBox(self.dialog)
            self._device_combo = device
            from EmbeddingsArea.runtime.adapters.onnx import execution_device_availability, unavailable_device_reason
            availability = execution_device_availability(model.runtime_contract.get("execution_providers", ["CPUExecutionProvider"]))
            for label, key in (("Auto", "auto"), ("CPU", "cpu"), ("CUDA (NVIDIA GPU)", "cuda"), ("CoreML (Apple GPU / Neural Engine)", "coreml")):
                enabled = availability.get(key, False)
                if key not in {"auto", "cpu"} and not enabled:
                    continue
                device.addItem(label if enabled else f"{label} — unavailable", key)
                item = device.model().item(device.count() - 1)
                if isinstance(item, QtGui.QStandardItem):
                    item.setEnabled(enabled)
                    item.setToolTip(unavailable_device_reason(key) if not enabled else "")
            device.setCurrentIndex(max(0, device.findData(saved.get(("run", "device"), "auto"))))
            self._execution.addRow("Execution device", device)
            self._parameter_readers[("run", "device")] = lambda widget=device: str(widget.currentData())
        batch_value = saved.get(("run", "batch_size"), "auto").strip().casefold()
        options = ('auto', 'high', 'low', '4', '8', '16', '32', '64')
        for value in options:
            self._batch_mode.addItem(value.title(), value)
        self._batch_mode.setToolTip(
            "Auto balances speed and memory use; Low uses smaller batches, High tests larger ones. All modes retain resource limits."
        )
        require_child(self.dialog, QtWidgets.QWidget, "panel_execution_device").setVisible(self._device_combo is not None)
        # Preserve saved sizes outside today's choices (for example batch one).
        if batch_value not in options:
            self._batch_mode.addItem(batch_value, batch_value)
        self._batch_mode.setCurrentIndex(self._batch_mode.findData(batch_value))
        self._parameter_readers[("run", "batch_size")] = lambda: str(self._batch_mode.currentData())
        for parameter in _editable_model_parameters(model):
            widget, read = self._parameter_editor(parameter, saved.get((parameter.scope, parameter.id), parameter.default))
            self._add_parameter_row(parameter.label, widget, parameter.description, parameter.id)
            self._parameter_widgets[parameter.id] = widget
            self._parameter_readers[(parameter.scope, parameter.id)] = read
            signal = (widget.currentIndexChanged if isinstance(widget, QtWidgets.QComboBox)
                      else widget.valueChanged if isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox))
                      else widget.textChanged if isinstance(widget, QtWidgets.QLineEdit) else widget.toggled)
            self._bind(signal, self._update_parameter_conditions)
        update_parameter_tree(self._parameters)
        self._parameters.show()
        require_child(self.dialog, QtWidgets.QPushButton, "button_reset_preparation").setEnabled(bool(self._parameter_widgets))
        self._update_parameter_conditions()
        self._update_source_summary()
        self._set_tab_order()

    def _add_parameter_row(self, label, widget, description, key):
        add_parameter_row(self._basic_group, label, widget, key=key, tooltip=description)

    def _update_source_summary(self) -> None:
        lines = []
        tooltips = []
        for combo in self._input_combos.values():
            summary = self._source_summaries.get(combo.currentData())
            if summary is not None:
                count = max(0, summary.asset_count - summary.missing_count - summary.error_count)
                lines.append(f"{count:,} {'input' if count == 1 else 'inputs'}")
                tooltips.append(f"{summary.source.label}: {lines[-1]}\n{summary.source.path}")
                combo.setToolTip(tooltips[-1])
            else:
                combo.setToolTip("Process available inputs from a registered file-based Media Source")
        label = require_child(self.dialog, QtWidgets.QLabel, "label_source_summary")
        label.setText("\n".join(lines))
        label.setToolTip("\n".join(tooltips))
        label.setVisible(len(lines) == 1)

    def _check_pairing(self):
        source_ids = tuple(sorted(combo.currentData() for combo in self._input_combos.values() if combo.currentData()))
        if self._model is None or not self._model.runtime_contract.get("components") or len(source_ids) < 2:
            source_ids = ()
        if source_ids == self._pairing_sources:
            return
        self._pairing_sources = source_ids
        self._pairing_revision += 1
        self._pairing = None
        self._preparation_summary.setVisible(bool(source_ids))
        if source_ids:
            self._preparation_summary.setText("Checking for paired files…")
            self._preparation_summary.setToolTip("")
            preview = partial(self._session.service.pairings.preview, source_ids)
            self._pairing_tasks.submit(self._pairing_revision, lambda _: preview())

    def _pairing_ready(self, revision, result):
        if revision != self._pairing_revision or result is None or self._finished:
            return
        self._pairing = result
        summary = result.summary
        if not result.groups:
            summary += "\nUse matching filename stems, for example bird.wav and bird.txt."
        self._preparation_summary.setText(summary)
        self._preparation_summary.setToolTip("Existing Item links take priority. Remaining files match by filename stem.")
        self._update_availability()

    def _pairing_failed(self, revision, message):
        if revision != self._pairing_revision or self._finished:
            return
        self._preparation_summary.setText(message)
        self._update_availability()

    def _set_tab_order(self) -> None:
        controls = [*self._input_combos.values(), require_child(self.dialog, QtWidgets.QLineEdit, "edit_output_name")]
        if self._device_combo is not None:
            controls.append(self._device_combo)
        controls.append(self._batch_mode)
        controls.extend(require_child(self.dialog, QtWidgets.QWidget, name) for name in (
            "button_enable_cuda", "check_create_thumbnails", "tree_parameters",
        ))
        controls.extend(widget for widget in parameter_editors(self._parameters).values()
                        if widget.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus)
        controls.extend(require_child(self.dialog, QtWidgets.QWidget, name) for name in (
            "button_reset_preparation", "button_cancel", "button_run",
        ))
        for previous, following in zip(controls, controls[1:]):
            QtWidgets.QWidget.setTabOrder(previous, following)

    def _update_parameter_conditions(self, *_args):
        from EmbeddingsArea.preparation_contract import OPTIONS
        for identity, widget in self._parameter_widgets.items():
            prefix, _, key = identity.rpartition(".")
            conditions = OPTIONS.get(key, {}).get("enabled_when", {})
            component = self._model.runtime_contract.get("components", {}).get(prefix, self._model.runtime_contract)
            enabled = True
            for dependency, choices in conditions.items():
                target = f"{prefix}.{dependency}" if prefix else dependency
                reader = self._parameter_readers.get(("preprocess", target))
                prep = component.get("preparation", {})
                value = reader() if reader else prep.get("parameters", {}).get(dependency, {}).get("default", prep.get(dependency))
                enabled = enabled and value in choices
            widget.setEnabled(enabled)

    def _reset_preparation(self):
        for parameter in _editable_model_parameters(self._model):
            widget = self._parameter_widgets[parameter.id]
            value = parameter.default
            if isinstance(widget, QtWidgets.QComboBox):
                widget.setCurrentIndex(widget.findData(value))
            elif isinstance(widget, QtWidgets.QSpinBox):
                widget.setValue(-1 if value == "mono" else int(value))
            elif isinstance(widget, QtWidgets.QDoubleSpinBox):
                widget.setValue(float(value))
            elif isinstance(widget, QtWidgets.QLineEdit):
                widget.setText(value)
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.setChecked(str(value).lower() in {"1", "true", "yes"})
        self._update_parameter_conditions()

    def _update_availability(self, *_args) -> None:
        if self._input_combos:
            self._update_source_summary()
        self._check_pairing()
        previous = self._name_warning
        self._name_warning = self._output_name_error()
        if self._name_warning or (previous and self._error.text() == previous):
            self._show_error(self._name_warning)
        reason = self._name_warning
        if reason:
            self._run.setEnabled(False)
            self._run.setToolTip(reason)
            return
        if self._model is None:
            reason = "Install the selected model before running it"
        elif not self._input_combos:
            reason = "Select a compatible registered Media Source"
        elif self._required_input_ids and any(
            not self._input_combos[input_id].currentData()
            for input_id in self._required_input_ids
        ):
            reason = "Select sources for all required model inputs"
        elif not self._required_input_ids and not any(
            combo.currentData() for combo in self._input_combos.values()
        ):
            reason = "Select a compatible registered Media Source"
        elif self._pairing_sources and (self._pairing is None or not self._pairing.groups):
            reason = "Select sources with matching filename stems or existing Item links."
        self._run.setEnabled(not reason and not self._finished)
        self._run.setToolTip(reason)

    def _parameter_editor(self, parameter: EmbeddingModelParameter, selected: str):
        if parameter.choices or parameter.kind in {"choice", "select"}:
            widget = QtWidgets.QComboBox(self.dialog)
            for choice in parameter.choices or (parameter.default,):
                widget.addItem(str(choice).replace("_", " "), str(choice))
            widget.setCurrentIndex(max(0, widget.findData(selected)))
            return widget, lambda: str(widget.currentData() or "")
        if parameter.kind in {"integer", "number", "channel"}:
            if parameter.kind == "number":
                widget = QtWidgets.QDoubleSpinBox(self.dialog)
                widget.setDecimals(12)
                widget.setRange(parameter.minimum if parameter.minimum is not None else 0,
                                parameter.maximum if parameter.maximum is not None else 86400)
                widget.setValue(float(selected))
                return widget, lambda: str(widget.value())
            widget = QtWidgets.QSpinBox(self.dialog)
            widget.setRange(-1 if parameter.kind == "channel" else int(parameter.minimum or 0), int(parameter.maximum if parameter.maximum is not None else 16384))
            if parameter.kind == "channel":
                widget.setSpecialValueText("Mono")
            widget.setValue(-1 if selected == "mono" else int(selected))
            return widget, lambda: "mono" if widget.value() == -1 else str(widget.value())
        if parameter.kind in {"bool", "boolean"}:
            widget = QtWidgets.QCheckBox(self.dialog)
            configure_parameter_checkbox(widget)
            widget.setChecked(str(selected).lower() in {"1", "true", "yes"})
            return widget, lambda: "true" if widget.isChecked() else "false"
        widget = QtWidgets.QLineEdit(str(selected), self.dialog)
        return widget, widget.text

    def _output_name_error(self) -> str:
        from shared.naming import name_error

        return name_error(
            self._name.text(), (run.label for run in self._session.runs.list_runs() if run.id != self.run_id),
            empty_message="Enter an output name.",
            duplicate_message="An embedding output with this name already exists.",
        )

    def _accept(self) -> None:
        if self._finished or not self._run.isEnabled():
            return
        name = self._name.text().strip()
        model_id = self._model_id
        error = self._output_name_error()
        if error:
            self._show_error(error)
            return
        if self._model is None:
            self._show_error("Install the selected model before running it")
            return
        model = self._model
        bindings = {key: str(combo.currentData() or "") for key, combo in self._input_combos.items()}
        available = {
            summary.source.id: summary
            for summary in self._session.service.list_embedding_input_sources()
        }
        required = [value.id for value in model.input_requirements if value.required and value.source_kind == "media_source"]
        if required and any(not bindings.get(key) for key in required):
            self._show_error("Select media sources for all required inputs.")
            return
        if not required and not any(bindings.values()):
            self._show_error("Select an input source.")
            return
        invalid = [
            source_id
            for source_id in bindings.values()
            if source_id
            and (
                source_id not in available
                or available[source_id].asset_count <= available[source_id].missing_count + available[source_id].error_count
            )
        ]
        if invalid:
            self._show_error("Selected sources no longer contain available inputs.")
            return
        parameters = {key: read() for key, read in self._parameter_readers.items()}
        parameters[("run", "input_scope")] = "assets"
        parameters[("run", "create_thumbnails")] = "true" if self._thumbnails.isChecked() else "false"
        if self._pairing is not None:
            parameters[("run", "media_pairing_signature")] = self._pairing.signature
        try:
            self._session.service.rename_embedding_run(self.run_id, name)
            self._session.service.update_embedding_run_configuration(
                self.run_id,
                model_id=model_id,
                input_bindings={key: value for key, value in bindings.items() if value},
                parameter_values=parameters,
            )
        except Exception as exc:  # noqa: BLE001
            self._show_error(str(exc))
            return
        self._show_error("")
        self.dialog.accept()

    def _finish_dialog(self, result):
        self._finished = True
        self._pairing_tasks.shutdown()
        if result == QtWidgets.QDialog.DialogCode.Accepted:
            self._created = False

    def _discard_unused_draft(self) -> None:
        if not self._created:
            return
        try:
            run = self._session.service.get_embedding_run_configuration(self.run_id).run
            if run.state == EmbeddingRunState.DRAFT:
                self._session.service.delete_embedding_run(self.run_id)
        except Exception:
            pass

    def _show_error(self, message: str) -> None:
        self._error.setText(message)
        self._error.setVisible(bool(message))

    @staticmethod
    def _clear_form(form: QtWidgets.QFormLayout) -> None:
        while form.count():
            item = form.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()


def _editable_model_parameters(model: EmbeddingModelDescriptor) -> list[EmbeddingModelParameter]:
    if model.backend.strip().casefold() != "onnx":
        return []
    visible = [
        parameter
        for parameter in (*model.preprocess_parameters, *model.postprocess_parameters)
        if parameter.visible
    ]
    referenced = {
        preprocess_id
        for requirement in model.input_requirements
        for preprocess_id in requirement.preprocess
        if preprocess_id
    }
    if referenced:
        filtered = [
            parameter
            for parameter in visible
            if parameter.scope != "preprocess" or parameter.id in referenced
        ]
        if filtered:
            return filtered
    return visible
