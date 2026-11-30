from __future__ import annotations

from collections.abc import Iterable

import numpy as np
from PySide6 import QtWidgets

from DiscoveryArea.domain import DiscoveryDataset
from DiscoveryArea.service import DiscoveryService
from shared.qt.background_tasks import BackgroundTasks
from shared.qt.name_dialog import NameDialogController
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import require_child


class SaveAreaDialogController:
    def exec(
        self,
        *,
        polygon_points: list[list[float]],
        dataset: DiscoveryDataset,
        visibility: np.ndarray | None,
        existing_names: Iterable[str] = (),
    ) -> tuple[str, list[int]] | None:
        options = load_ui("DiscoveryArea", "ui/save_group_options.ui", None)
        count = require_child(options, QtWidgets.QLabel, "label_area_count")
        include = require_child(options, QtWidgets.QCheckBox, "checkbox_include_filtered")
        selected: list[int] = []
        filtered: list[int] = []
        ready = False
        count.setText("Counting points…")
        include.setChecked(False)
        include.hide()

        def name_error(_name):
            if not ready:
                return "Wait for the point count."
            if not selected and not (include.isChecked() and filtered):
                return "The group must contain at least one point."
            return ""

        prompt = NameDialogController("Save Group", options=options, validate=name_error, existing_names=existing_names)

        # Freeze the inputs before entering the dialog's nested event loop.
        snapshot = DiscoveryDataset(dataset.coordinates.copy(), dataset.metadata_ids.copy())
        visibility = None if visibility is None else visibility.copy()
        service = DiscoveryService()

        def calculate(_progress):
            return service.polygon_selection_members(
                polygon_points=polygon_points, dataset=snapshot, visibility=visibility,
            )

        def update(*_args):
            if not ready:
                return
            selected_count = len(selected) + (len(filtered) if include.isChecked() else 0)
            count.setText(f"{selected_count:,} points")
            prompt.validate()

        def completed(_revision, result):
            nonlocal selected, filtered, ready
            selected, filtered = result
            ready = True
            include.setVisible(bool(filtered))
            update()

        def failed(_revision, message):
            from shared.diagnostics.service import LOGGER

            LOGGER.warning("Save Group selection failed: %s", message)
            count.setText("Could not count points. Try again.")

        runner = BackgroundTasks(prompt.dialog)
        connections = [
            (runner.finished, completed), (runner.failed, failed),
            (include.toggled, update),
        ]
        for signal, slot in connections:
            signal.connect(slot)
        runner.submit(0, calculate)
        try:
            name, accepted = prompt.exec()
            if not accepted:
                return None
            members = selected + filtered if include.isChecked() else selected
            return name, members
        finally:
            runner.shutdown()
            for signal, slot in connections:
                signal.disconnect(slot)
