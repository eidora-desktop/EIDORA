from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
import copy
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from typing import Any, TYPE_CHECKING

from shared.plot_fonts import initialize_plot_fonts

initialize_plot_fonts()

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_agg import FigureCanvasAgg
from PySide6 import QtCore, QtGui, QtWidgets

from FiguresArea.domain import (
    SnapshotAnimationFrame,
    SlicerAnimationFrame,
    FigureComposition,
    FigureElement,
    FigureElementDirection,
    FigureElementKind,
    FigurePlotSettings,
    PlotCell,
)
from FiguresArea.controllers.figure_preview_adapter import FigurePreviewAdapter
from FiguresArea.controllers.preview_memory import PreviewMemoryBudget
from FiguresArea.cache_budget import FigureCacheBudgets
from FiguresArea.controllers.preview_coordinator import FigurePreviewCoordinator
from FiguresArea.composition_service import snapshot_composition, preview_needs_worker
from FiguresArea.work_service import FigureWorkService
from FiguresArea.snapshot_service import FigureSnapshotService
from FiguresArea.transform_service import FigureTransformService, reanchor_pins
from FiguresArea.controllers.transform_coordinator import FigureTransformCoordinator
from FiguresArea.renderer import FigureLayoutMap, FigureMatplotlibRenderer
from FiguresArea.template_settings import default_plot_settings
from DiscoveryArea.presets_repository import PresetRepository
from shared.qt.icons import apply_icon_color
from shared.qt.ui_loader import load_ui
from shared.qt.widgets import require_child

if TYPE_CHECKING:
    from shared.qt.activity import ActivityManager


@dataclass
class _PlotCell:
    row: int
    column: int
    block: QtWidgets.QFrame
    drop_target: QtWidgets.QFrame
    canvas: QtWidgets.QWidget | None = None
    add_buttons: list[QtWidgets.QPushButton] = field(default_factory=list)
    drop_label: QtWidgets.QLabel | None = None
    settings_button: QtWidgets.QToolButton | None = None
    preset_panel: QtWidgets.QFrame | None = None
    preset_combos: dict[str, QtWidgets.QWidget] = field(default_factory=dict)
    overlay_signature: tuple | None = None
    preset_signature: tuple | None = None


@dataclass
class _PinDragState:
    cell: tuple[int, int]
    annotation_id: str
    start_overlay_pos: QtCore.QPoint
    start_rect: QtCore.QRect
    start_mouse_data: tuple[float, float]
    start_box_anchor_data: tuple[float, float]
    point_data: tuple[float, float]


@dataclass
class _PendingPlotLoad:
    future: Future
    target: PlotCell
    path: Path
    overrides: dict | None = None
    announce: bool = True
    projection: bool = False
    label: str | None = None


class PlotTabController(QtCore.QObject):
    """Controller for one figure plot tab with one authoritative Matplotlib canvas."""

    measurements_changed = QtCore.Signal()

    _ADD_BUTTON_SIZE = 28
    _GLOBAL_ADD_BUTTON_HEIGHT = 32
    _CONTROL_MARGIN = 72
    _MIN_PREVIEW_SCALE = 0.01

    def __init__(
        self,
        *,
        project: Any | None = None,
        project_root: Path | None,
        figure_kind: str = "journal",
        parent: QtWidgets.QWidget | None = None,
        status_callback: Callable[[str], None] | None = None,
        selection_callback: Callable[[str], None] | None = None,
        state_changed_callback: Callable[[], None] | None = None,
        plot_edit_callback: Callable[[dict[str, Any]], None] | None = None,
        activity_manager: ActivityManager | None = None,
        work_service: FigureWorkService | None = None,
        defer_render: bool = False,
        preview_memory: PreviewMemoryBudget | None = None,
        cache_budgets: FigureCacheBudgets | None = None,
    ) -> None:
        super().__init__(parent)
        self._cache_budgets = cache_budgets or FigureCacheBudgets()
        self._project = project
        self._project_root = project_root
        self._snapshot_service = FigureSnapshotService(project, project_root, transform_cache=self._cache_budgets.transforms)
        self._transform_service = FigureTransformService(self._snapshot_service, cache=self._cache_budgets.transforms)
        self._status_callback = status_callback
        self._selection_callback = selection_callback
        self._state_changed_callback = state_changed_callback
        self._plot_edit_callback = plot_edit_callback
        self._activity_manager = activity_manager
        self._owns_work_service = work_service is None
        self._work_service = work_service or FigureWorkService(project_root / "state" if project_root else None)
        self._defer_render = defer_render
        self._render_dirty = False
        self._preview_memory = preview_memory or PreviewMemoryBudget()
        self._disposed = False
        self.measurement_revision = 0
        self._preview_pending = False
        self._preview_activity = None
        self._plot_settings = self._default_settings_for_figure_kind(figure_kind)
        self._composition = FigureComposition(settings=self._plot_settings)
        self._sync_composition_grid()
        self._sync_parameter_elements()
        self._renderer = FigureMatplotlibRenderer()
        self._widget = load_ui("FiguresArea", "ui/plot_base_layout.ui", parent)
        self._overflow_notice = require_child(self._widget, QtWidgets.QLabel, "label_figure_overflow")
        self._overflow_notice.hide()
        self._preview_coordinator = FigurePreviewCoordinator(
            self._work_service, self._widget, image_base=lambda: self._preview.frame_id,
        )
        self._preview_coordinator.ready.connect(self._preview_ready)
        self._preview_coordinator.published.connect(self._adopt_preview_datasets)
        self._preview_coordinator.set_active(not defer_render)
        self._preview_coordinator.failed.connect(self._preview_failed)
        self._snapshot_jobs: dict[tuple[int, int], _PendingPlotLoad] = {}
        self._snapshot_timer = QtCore.QTimer(self._widget)
        self._snapshot_timer.setInterval(25)
        self._snapshot_timer.timeout.connect(self._poll_snapshot_jobs)
        self._plot_viewport = require_child(self._widget, QtWidgets.QWidget, "plot_viewport")
        self._canvas_host = require_child(self._widget, QtWidgets.QWidget, "matplotlib_canvas_host")
        self._overlay = require_child(self._widget, QtWidgets.QWidget, "plot_interaction_overlay")
        self._plot_grid_shell = self._overlay
        self._drop_targets: dict[QtWidgets.QWidget, tuple[int, int]] = {}
        self._add_button_drop_targets: dict[QtWidgets.QWidget, tuple[tuple[int, int], str]] = {}
        self._context_menu_targets: dict[QtWidgets.QWidget, tuple[int, int]] = {}
        self._settings_button_targets: dict[QtWidgets.QWidget, tuple[int, int]] = {}
        self._element_context_menu_targets: dict[QtWidgets.QWidget, str] = {}
        self._element_widgets: dict[str, QtWidgets.QFrame] = {}
        self._preset_control_targets: dict[QtWidgets.QWidget, tuple[int, int]] = {}
        self._preset_combo_targets: dict[QtWidgets.QComboBox, tuple[tuple[int, int], str]] = {}
        self._refreshing_preset_controls = False
        self._transform_coordinator = FigureTransformCoordinator(self._widget)
        self._transform_coordinator.ready.connect(self._figure_transform_ready)
        self._transform_coordinator.failed.connect(self._figure_transform_failed)
        self._transform_coordinator.cancelled.connect(self._figure_transform_cancelled)
        self._pending_transform: dict[str, Any] | None = None
        self._transform_activity = None
        self._active_preset_control_cell: tuple[int, int] | None = None
        self._layout_map = FigureLayoutMap(canvas_size_px=(1, 1))
        self._preview_scale = 1.0
        self._canvas: FigureCanvas | None = None
        self._preview = FigurePreviewAdapter(self._canvas_host)
        self._active_context_menu: QtWidgets.QMenu | None = None
        self._global_main_title_button: QtWidgets.QPushButton | None = None
        self._controls_visible = False
        self._active_settings_button_cell: tuple[int, int] | None = None
        self._pin_drag: _PinDragState | None = None
        self._pin_drag_frame: QtWidgets.QFrame | None = None
        self._pin_hover_frame: QtWidgets.QFrame | None = None
        self._plot_cells: dict[tuple[int, int], _PlotCell] = {
            (0, 0): self._create_plot_overlay_cell((0, 0), is_main=True)
        }
        self._plot_area = self._plot_cells[(0, 0)].drop_target
        self._main_plot_block = self._plot_cells[(0, 0)].block
        self._plot_drop_count = 0
        self._plot_viewport.installEventFilter(self)
        self._overlay.installEventFilter(self)
        self._canvas_host.installEventFilter(self)
        self._plot_viewport.setMouseTracking(True)
        self._overlay.setMouseTracking(True)
        self._canvas_host.setMouseTracking(True)
        self._overlay.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, False)
        self._overlay.raise_()
        self._redraw_figure(show_activity=False, notify_state=False)

    @staticmethod
    def _default_settings_for_figure_kind(figure_kind: str) -> FigurePlotSettings:
        return default_plot_settings(figure_kind)

    @property
    def widget(self) -> QtWidgets.QWidget:
        return self._widget

    @property
    def snapshot_drop_target(self) -> QtWidgets.QFrame:
        return self._plot_area

    def set_project(self, project: Any | None) -> None:
        self._cancel_snapshot_jobs()
        self._preview_coordinator.cancel()
        self._cancel_transform()
        self._pending_transform = None
        self._project = project
        self._project_root = project.root if project is not None else None
        self._snapshot_service = FigureSnapshotService(project, self._project_root, transform_cache=self._cache_budgets.transforms)
        self._transform_service = FigureTransformService(self._snapshot_service, cache=self._cache_budgets.transforms)

    def shutdown(self) -> None:
        self._disposed = True
        self._cancel_snapshot_jobs()
        self._snapshot_timer.stop()
        self._preview_coordinator.shutdown()
        self._preview_memory.activate(self._preview)
        self._preview.clear()
        self._release_render_canvas()
        self._finish_preview_activity()
        if self._owns_work_service:
            self._work_service.shutdown()
        self._cancel_transform()
        self._transform_coordinator.shutdown()
        self._pending_transform = None

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if obj is self._plot_viewport:
            if event.type() == QtCore.QEvent.Type.Resize:
                QtCore.QTimer.singleShot(0, self._widget, self._apply_preview_scale)
                return False
            if event.type() == QtCore.QEvent.Type.Enter:
                self._set_add_controls_visible(True)
                return False
            if event.type() == QtCore.QEvent.Type.Leave:
                self._set_add_controls_visible(False)
                return False
        if obj in {self._overlay, self._canvas_host}:
            if obj is self._overlay and self._pin_drag is not None and self._handle_pin_drag_event(obj, event):
                return True
            if self._handle_pin_interaction_event(obj, event):
                return True
            if event.type() == QtCore.QEvent.Type.Enter:
                self._set_add_controls_visible(True)
                return False
            if event.type() == QtCore.QEvent.Type.Leave:
                self._set_add_controls_visible(False)
                return False
        if isinstance(obj, QtWidgets.QWidget) and obj in self._element_context_menu_targets:
            if event.type() == QtCore.QEvent.Type.ContextMenu:
                self._show_element_context_menu(obj, event)
                return True
            if event.type() == QtCore.QEvent.Type.MouseButtonDblClick:
                self._edit_figure_element_text(self._element_context_menu_targets[obj])
                return True
            if event.type() == QtCore.QEvent.Type.MouseButtonPress:
                self._select_element(self._element_context_menu_targets[obj])
                self._edit_figure_element_text(self._element_context_menu_targets[obj])
                return False
            if event.type() == QtCore.QEvent.Type.Enter:
                obj.setStyleSheet("background: rgba(47, 111, 237, 24); border: 1px solid palette(highlight);")
                return False
            if event.type() == QtCore.QEvent.Type.Leave:
                obj.setStyleSheet("background: transparent;")
                return False
        if isinstance(obj, QtWidgets.QWidget) and obj in self._settings_button_targets:
            cell = self._settings_button_targets[obj]
            if event.type() == QtCore.QEvent.Type.Enter:
                self._show_settings_button_for_cell(cell)
                return False
            if event.type() == QtCore.QEvent.Type.Leave:
                QtCore.QTimer.singleShot(0, self._widget, lambda c=cell: self._hide_plot_cell_controls_if_not_hovered(c))
                return False
        if isinstance(obj, QtWidgets.QWidget) and obj in self._preset_control_targets:
            cell = self._preset_control_targets[obj]
            if event.type() == QtCore.QEvent.Type.Enter:
                self._show_settings_button_for_cell(cell)
                return False
            if event.type() == QtCore.QEvent.Type.Leave:
                QtCore.QTimer.singleShot(0, self._widget, lambda c=cell: self._hide_plot_cell_controls_if_not_hovered(c))
                return False
        if isinstance(obj, QtWidgets.QWidget) and obj in self._context_menu_targets:
            if self._handle_pin_interaction_event(obj, event):
                return True
            if event.type() == QtCore.QEvent.Type.ContextMenu:
                self._show_plot_cell_context_menu(obj, event)
                return True
            if event.type() == QtCore.QEvent.Type.MouseButtonPress:
                self._select_plot_cell(self._context_menu_targets[obj])
                return False
            if event.type() == QtCore.QEvent.Type.Enter:
                self._show_settings_button_for_cell(self._context_menu_targets[obj])
                return False
            if event.type() == QtCore.QEvent.Type.Leave:
                obj.unsetCursor()
                self._set_pin_hover_rect(None)
                QtCore.QTimer.singleShot(0, self._widget, lambda c=self._context_menu_targets[obj]: self._hide_plot_cell_controls_if_not_hovered(c))
                return False
        if isinstance(obj, QtWidgets.QWidget) and obj in self._add_button_drop_targets:
            if event.type() == QtCore.QEvent.Type.Enter:
                self._set_add_controls_visible(True)
                return False
            return self._handle_add_button_drop_event(obj, event)
        if isinstance(obj, QtWidgets.QWidget) and (
            obj in self._drop_targets or obj in self._context_menu_targets or obj in self._element_context_menu_targets
        ):
            if event.type() == QtCore.QEvent.Type.Enter:
                self._set_add_controls_visible(True)
                return False
        if not isinstance(obj, QtWidgets.QWidget) or obj not in self._drop_targets:
            return super().eventFilter(obj, event)
        if event.type() == QtCore.QEvent.Type.DragEnter:
            if self._snapshot_path_from_mime(event.mimeData()) is not None:
                event.acceptProposedAction()
                return True
        if event.type() == QtCore.QEvent.Type.Drop:
            path = self._snapshot_path_from_mime(event.mimeData())
            cell = self._drop_targets[obj]
            if path is not None and self._render_snapshot(path, target=self._plot_cells[cell].drop_target):
                event.acceptProposedAction()
                return True
        return super().eventFilter(obj, event)

    def plot_canvas_size_px(self) -> tuple[int, int]:
        return self._layout_map.canvas_size_px

    def plot_preview_size_px(self) -> tuple[int, int]:
        return self._preview.preview_size_px(
            self._layout_map.preview_size_px,
            self._preview_scale,
            min_scale=self._minimum_preview_scale,
        )

    @property
    def _minimum_preview_scale(self) -> float:
        return 1e-9 if self._layout_map.preview_rect_px else self._MIN_PREVIEW_SCALE

    def build_matplotlib_figure(self):
        return self._renderer.build(self._composition).figure

    def export_figure(
        self,
        path: Path,
        *,
        progress_callback: Callable[[str, int], None] | None = None,
    ) -> None:
        self._renderer.export(self._composition, path, progress_callback=progress_callback)

    def export_figure_async(self, path: Path):
        composition = snapshot_composition(self._composition)
        if not preview_needs_worker(composition):
            return None
        return self._work_service.preview(composition, destination=path)

    def render_animation_frame(self, frame: SnapshotAnimationFrame) -> bool:
        """Render one animation frame into the authoritative preview canvas."""

        return self._render_snapshot(
            Path(frame.snapshot_path),
            announce=False,
            plot_overrides=frame.plot_overrides,
        )

    def render_animation_base_snapshot(self, snapshot_path: Path) -> bool:
        """Load the shared snapshot used by generated slicer frames."""

        return self._render_snapshot(Path(snapshot_path), announce=False)

    def render_slicer_animation_frame(
        self,
        frame: SlicerAnimationFrame,
        base_snapshot_path: Path,
    ) -> bool:
        """Render a generated slicer frame into the authoritative preview."""

        overrides = copy.deepcopy(frame.plot_overrides)
        overrides.setdefault('state', {})['slicer_selection'] = {
            'column': frame.column, 'values': list(frame.active_values)}
        return self._render_snapshot(Path(base_snapshot_path), announce=False, plot_overrides=overrides, label=frame.label)

    def export_animation_frame_async(self, frame, destination, base_path=None):
        return self._work_service.export_frame(self._snapshot_service,
            snapshot_composition(self._composition), copy.deepcopy(frame), base_path, Path(destination))

    def export_animation_frame_png(
        self, frame: SnapshotAnimationFrame, destination: Path
    ) -> None:
        """Render one full-quality animation frame without changing the preview."""

        prepared = self._snapshot_service.prepare_with_overrides(Path(frame.snapshot_path), frame.plot_overrides)
        composition = copy.deepcopy(self._composition)
        plot_cell = composition.plot_cells.get((0, 0))
        if plot_cell is None:
            plot_cell = composition.add_plot_cell(0, 0)
        self._apply_prepared_snapshot(plot_cell, prepared)
        self._update_subtitle_text_for_cell((0, 0), composition=composition)
        figure = self._renderer.build(composition).figure
        try:
            canvas = FigureCanvasAgg(figure)
            canvas.print_png(str(destination))
        finally:
            figure.clear()

    def export_slicer_animation_frame_png(
        self,
        frame: SlicerAnimationFrame,
        base_snapshot_path: Path,
        destination: Path,
    ) -> None:
        """Render one generated slicer frame without changing the preview."""

        prepared = self._prepare_slicer_animation_plot_cell(
            frame, Path(base_snapshot_path)
        )
        composition = copy.deepcopy(self._composition)
        plot_cell = composition.plot_cells.get((0, 0))
        if plot_cell is None:
            plot_cell = composition.add_plot_cell(0, 0)
        self._apply_prepared_snapshot(plot_cell, prepared)
        self._update_subtitle_text_for_cell((0, 0), composition=composition)
        figure = self._renderer.build(composition).figure
        try:
            canvas = FigureCanvasAgg(figure)
            canvas.print_png(str(destination))
        finally:
            figure.clear()

    def figure_settings(self) -> FigurePlotSettings:
        return self._composition.settings

    def figure_measurements(self):
        return self._layout_map.plot_measurements

    def figure_size_overrides(self):
        from FiguresArea.measurements import size_override_payload
        return size_override_payload(self._composition)

    def restore_size_overrides(self, payload):
        from FiguresArea.measurements import restore_size_overrides
        restore_size_overrides(self._composition, payload)
        self._redraw_figure()

    def prepare_measurement_edit(self, values):
        return self._work_service.prepare_measurements(self._composition, values)

    def apply_measurement_overrides(self, overrides):
        for key, values in overrides.items():
            cell = self._composition.plot_cells.get(tuple(key))
            if cell is not None:
                cell.size_overrides = dict(values)
        self._redraw_figure()

    def figure_composition(self) -> FigureComposition:
        return self._composition

    def apply_figure_composition(self, composition: FigureComposition) -> None:
        from FiguresArea.page_layout import migrate_page_dimensions
        composition = migrate_page_dimensions(composition)
        self._composition = composition
        self._plot_settings = composition.settings
        self._sync_composition_grid()
        self._sync_parameter_elements()
        self._redraw_figure(show_activity=False)

    def activate(self) -> None:
        self._preview_coordinator.set_active(True)
        # Presets can be saved or renamed while this view is inactive.
        active = self._plot_cells.get(self._active_preset_control_cell)
        if active is not None:
            active.preset_signature = None
        self._preview_memory.activate(self._preview)
        self._defer_render = False
        if self._render_dirty or (self._preview.source_size_px() == (0, 0) and not self._preview_pending):
            self._redraw_figure(show_activity=False, notify_state=False)
        self._apply_preview_scale(force=True)

    def deactivate(self) -> None:
        self._preview_coordinator.set_active(False)
        self._defer_render = True
        if self._preview_pending:
            self._render_dirty = True
        # Let an in-flight publication deliver durable dataset references; its
        # hidden image is discarded in _preview_ready without retaining pixels.
        self._preview_pending = False
        self._finish_preview_activity()
        self._release_render_canvas()
        self._preview_memory.deactivate(self._preview)

    def _release_render_canvas(self) -> None:
        if self._canvas is not None:
            self._canvas.figure.clear()
            self._canvas.setParent(None)
            self._canvas.deleteLater()
            self._canvas = None

    def apply_figure_settings(
        self,
        settings: FigurePlotSettings,
        *,
        progress_callback: Callable[[str, int], None] | None = None,
        defer_legacy_migration: bool = False,
    ) -> None:
        if progress_callback is not None:
            progress_callback("Updating figure layout…", 10)
        from FiguresArea.composition_service import clear_inherited_bands
        settings = clear_inherited_bands(self._composition.settings, settings)
        self._plot_settings = settings
        self._composition.settings = settings
        self._sync_composition_grid()
        self._sync_parameter_elements()
        if settings.layout_version < 2 and not defer_legacy_migration:
            from FiguresArea.page_layout import migrate_page_dimensions
            self._composition = migrate_page_dimensions(self._composition)
            self._plot_settings = self._composition.settings
        if progress_callback is not None:
            progress_callback("Rendering figure preview…", 30)
        self._redraw_figure(show_activity=progress_callback is None)
        if progress_callback is not None and not self._preview_pending:
            progress_callback("Finalizing figure preview…", 90)
        self._show_status(getattr(self, "_layout_error", None) or (
            "Updating figure preview…" if self._preview_pending else ''
        ))
        if self._state_changed_callback is not None:
            self._state_changed_callback()
        if progress_callback is not None and not self._preview_pending:
            progress_callback("Figure settings applied", 100)

    def _sync_composition_grid(self) -> None:
        rows = max(int(getattr(self._composition.settings, "rows", 1)), 1)
        columns = max(int(getattr(self._composition.settings, "columns", 1)), 1)
        desired = {(row, column) for row in range(rows) for column in range(columns)}
        for cell in sorted(desired):
            if cell not in self._composition.plot_cells:
                self._composition.add_plot_cell(*cell)
        for cell in list(self._composition.plot_cells):
            if cell in desired:
                continue
            self._remove_elements_for_plot_cell(cell)
            self._composition.plot_cells.pop(cell, None)
            overlay_cell = self._plot_cells.pop(cell, None) if hasattr(self, "_plot_cells") else None
            if overlay_cell is not None:
                self._delete_overlay_cell(overlay_cell)
        if hasattr(self, "_plot_cells"):
            for cell in sorted(desired):
                if cell not in self._plot_cells:
                    self._plot_cells[cell] = self._create_plot_overlay_cell(cell, is_main=cell == (0, 0))
            self._plot_area = self._plot_cells[(0, 0)].drop_target

    def _sync_parameter_elements(self) -> None:
        settings = self._composition.settings
        self._sync_main_title_element(settings)
        self._sync_subtitle_elements(settings)
        self._sync_legend_elements(settings)
        self._sync_caption_elements(settings)

    def _sync_main_title_element(self, settings: FigurePlotSettings) -> None:
        element_id = "main_title_settings"
        existing = self._composition.figure_elements.get(element_id)
        if not settings.main_title_show:
            if existing is not None:
                self._remove_figure_element(element_id)
            return
        if existing is None:
            existing = FigureElement(
                element_id=element_id,
                kind="main_title",
                direction=settings.main_title_location,
                source_cell=None,
                text="Main title",
                order=-1000,
            )
            self._composition.figure_elements[element_id] = existing
        existing.direction = settings.main_title_location
        existing.visible = True
        existing.font_family = settings.main_title_font
        existing.font_size = float(settings.main_title_size)
        existing.alignment = settings.main_title_alignment

    def _sync_subtitle_elements(self, settings: FigurePlotSettings) -> None:
        prefix = "plot_title_settings_"
        desired_ids: set[str] = set()
        if settings.subtitle_show:
            for cell in sorted(self._composition.plot_cells):
                if self._composition.plot_cells[cell].reserved_only:
                    continue
                element_id = f"{prefix}{cell[0]}_{cell[1]}"
                desired_ids.add(element_id)
                element = self._composition.figure_elements.get(element_id)
                if element is None:
                    element = FigureElement(
                        element_id=element_id,
                        kind="plot_title",
                        direction=settings.subtitle_location,
                        source_cell=cell,
                        text=self._default_subtitle_text(cell),
                        order=cell[0] * 1000 + cell[1],
                    )
                    self._composition.figure_elements[element_id] = element
                    self._composition.plot_cells[cell].element_ids.append(element_id)
                element.direction = settings.subtitle_location
                element.visible = True
                element.font_family = settings.subtitle_font
                element.font_size = float(settings.subtitle_size)
                element.alignment = settings.subtitle_alignment
        for element_id, element in list(self._composition.figure_elements.items()):
            if not element_id.startswith(prefix) or element_id in desired_ids:
                continue
            self._remove_figure_element(element_id)

    def _sync_caption_elements(self, settings: FigurePlotSettings) -> None:
        self._sync_main_caption_element(settings)
        self._sync_subplot_caption_elements(settings)

    def _sync_legend_elements(self, settings: FigurePlotSettings) -> None:
        from FiguresArea.legend_groups import PREFIX, resolve_legends
        self._composition = resolve_legends(self._composition, force=True)
        for key, cell in self._composition.plot_cells.items():
            cell.element_ids = [name for name in cell.element_ids if not name.startswith(PREFIX)]
            cell.element_ids.extend(name for name, element in self._composition.figure_elements.items()
                                    if name.startswith(PREFIX) and element.source_cell == key)
        if self._composition.selected_element_id not in self._composition.figure_elements:
            self._composition.selected_element_id = None

    def _sync_main_caption_element(self, settings: FigurePlotSettings) -> None:
        element_id = "main_caption_settings"
        existing = self._composition.figure_elements.get(element_id)
        if not settings.main_caption_show:
            if existing is not None:
                existing.visible = False
                if self._composition.selected_element_id == element_id:
                    self._composition.selected_element_id = None
            return
        if existing is None:
            existing = FigureElement(
                element_id=element_id,
                kind="caption",
                direction="bottom",
                source_cell=None,
                text="",
                caption_generated=True,
                order=1000,
            )
            self._composition.figure_elements[element_id] = existing
        if existing.text == "Main caption" and not existing.rich_text:
            existing.caption_generated = True
        existing.direction = "bottom"
        existing.visible = True
        existing.font_family = settings.main_caption_font
        existing.font_size = float(settings.main_caption_size)
        existing.alignment = "justify" if settings.main_caption_justify else "left"
        existing.line_spacing = settings.main_caption_line_spacing

    def _sync_subplot_caption_elements(self, settings: FigurePlotSettings) -> None:
        prefix = "subplot_caption_settings_"
        desired_ids: set[str] = set()
        if settings.subplot_caption_show:
            for cell in sorted(self._composition.plot_cells):
                if self._composition.plot_cells[cell].reserved_only:
                    continue
                element_id = f"{prefix}{cell[0]}_{cell[1]}"
                desired_ids.add(element_id)
                element = self._composition.figure_elements.get(element_id)
                if element is None:
                    element = FigureElement(
                        element_id=element_id,
                        kind="caption",
                        direction="bottom",
                        source_cell=cell,
                        text="",
                        caption_generated=True,
                        order=2000 + (cell[0] * 1000) + cell[1],
                    )
                    self._composition.figure_elements[element_id] = element
                    self._composition.plot_cells[cell].element_ids.append(element_id)
                if element.text == f"Caption {cell[0] + 1}, {cell[1] + 1}" and not element.rich_text:
                    element.caption_generated = True
                element.direction = "bottom"
                element.visible = True
                element.font_family = settings.subplot_caption_font
                element.font_size = float(settings.subplot_caption_size)
                element.alignment = settings.subplot_caption_alignment
                element.line_spacing = settings.subplot_caption_line_spacing
        else:
            for element_id, element in self._composition.figure_elements.items():
                if not element_id.startswith(prefix):
                    continue
                element.visible = False
                if self._composition.selected_element_id == element_id:
                    self._composition.selected_element_id = None
        for element_id, element in list(self._composition.figure_elements.items()):
            if not element_id.startswith(prefix) or element_id in desired_ids:
                continue
            if settings.subplot_caption_show:
                self._remove_figure_element(element_id)

    def _apply_preview_scale(self, *, force: bool = False) -> None:
        if self._defer_render or self._disposed:
            return
        previous_scale = self._preview_scale
        self._preview_scale = self._preview_scale_for_viewport()
        if not force and abs(previous_scale - self._preview_scale) < 0.001:
            self._position_canvas_stack()
            self._sync_overlay_geometry()
            return
        self._update_preview_canvas()
        self._position_canvas_stack()
        self._sync_overlay_geometry()

    def _preview_scale_for_viewport(self) -> float:
        original_width, original_height = self._layout_map.preview_size_px
        available_width = self._plot_viewport.width()
        available_height = self._plot_viewport.height()
        if available_width <= 0 or available_height <= 0:
            return 1.0
        return max(min(1.0, available_width / float(original_width), available_height / float(original_height)), self._minimum_preview_scale)

    def _redraw_figure(
        self,
        *,
        show_activity: bool = True,
        notify_state: bool = True,
    ) -> None:
        if self._disposed:
            return
        for element in self._composition.figure_elements.values():
            if element.kind == 'caption' and element.caption_generated:
                element.text = self._snapshot_methods_caption(element.source_cell)
                element.rich_text = None
        self.measurement_revision += 1
        self._layout_error = None
        if notify_state and self._state_changed_callback is not None:
            self._state_changed_callback()
        if self._defer_render:
            self._render_dirty = True
            return
        self._render_dirty = False
        composition = snapshot_composition(self._composition)
        if preview_needs_worker(composition):
            self._preview_pending = True
            self._preview_coordinator.submit(composition)
            if self._activity_manager is not None and self._preview_activity is None:
                self._preview_activity = self._activity_manager.progress("Rendering figure preview…")
            self._show_status("Refreshing figure preview…")
            return
        self._preview_coordinator.cancel()
        self._preview_pending = False
        self._finish_preview_activity()
        if show_activity and self._activity_manager is not None:
            with self._activity_manager.busy("Refreshing plot…"):
                self._redraw_figure(show_activity=False, notify_state=False)
            return
        try:
            result = self._renderer.build(self._composition, preview=True)
        except ValueError as error:
            self._layout_error = str(error)
            self._show_status(self._layout_error)
            return
        self._layout_map = result.layout_map
        self._adopt_legend_summaries()
        self._preview_scale = self._preview_scale_for_viewport()
        if self._canvas is not None:
            self._canvas.setParent(None)
            self._canvas.deleteLater()
        self._canvas = FigureCanvas(result.figure)
        self._canvas.setObjectName("matplotlib_render_canvas")
        self._canvas.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        self._canvas.setFixedSize(*self._canvas.get_width_height())
        self._canvas.draw()
        self._preview.capture(self._canvas)
        self._update_preview_canvas()
        self._position_canvas_stack()
        self._sync_overlay_geometry()
        self.measurements_changed.emit()

    def _adopt_preview_datasets(self, datasets) -> None:
        if self._disposed:
            return
        for row, column, reference, count, data_key in datasets:
            cell = self._composition.plot_cells.get((row, column))
            if cell is not None and cell.data_key == data_key:
                # The durable dataset now owns these values. Keep the GUI
                # document small; workers load them lazily for future edits.
                cell.data_ref, cell.point_count = reference, count
                cell.coordinates, cell.metadata_ids, cell.metadata = [], [], {}
                cell.data_sources = (cell.coordinates, cell.metadata_ids, cell.metadata)
                cell.data_key = reference

    def _preview_ready(self, result) -> None:
        if self._disposed:
            return
        self._adopt_preview_datasets(result.get("datasets", []))
        if self._defer_render:
            return
        self._release_render_canvas()
        if not self._preview.apply_frame(result):
            self._redraw_figure(show_activity=False, notify_state=False)
            return
        self._layout_map = result["layout"]
        self._adopt_legend_summaries()
        self._set_pin_hover_rect(None)
        self._preview_scale = self._preview_scale_for_viewport()
        self._update_preview_canvas()
        self._position_canvas_stack()
        self._sync_overlay_geometry()
        self._preview_pending = False
        self._finish_preview_activity()
        self.measurements_changed.emit()
        self._show_status('')

    def _finish_preview_activity(self) -> None:
        activity, self._preview_activity = self._preview_activity, None
        if activity is not None:
            activity.finish()

    def figure_legend_columns(self):
        return self._layout_map.legend_columns

    def _adopt_legend_summaries(self) -> None:
        for key, categories in self._layout_map.legend_categories.items():
            if key in self._composition.plot_cells:
                self._composition.plot_cells[key].render_state['legend_categories'] = categories
        for key, ranges in self._layout_map.legend_ranges.items():
            if key in self._composition.plot_cells:
                self._composition.plot_cells[key].render_state['legend_ranges'] = ranges
        self._sync_legend_elements(self._composition.settings)

    def _preview_failed(self, message: str) -> None:
        self._preview_pending = False
        if self._preview_activity is not None:
            self._preview_activity.retain_failed(f"Figure preview failed: {message}")
            self._preview_activity = None
        self._show_status(f"Figure preview failed: {message}")

    def _update_preview_canvas(self) -> None:
        self._overflow_notice.setVisible(self._layout_map.overflow)
        left, top = self._layout_map.preview_rect_px[:2] if self._layout_map.preview_rect_px else (0, 0)
        page_rect = (-left, -top, *self._layout_map.canvas_size_px) if self._layout_map.overflow else None
        self._preview.update(
            self._layout_map.preview_size_px,
            self._preview_scale,
            min_scale=self._minimum_preview_scale,
            page_rect_px=page_rect,
        )

    def _position_canvas_stack(self) -> None:
        width, height = self.plot_preview_size_px()
        overlay_width = width + (2 * self._CONTROL_MARGIN)
        overlay_height = height + (2 * self._CONTROL_MARGIN)
        self._canvas_host.setFixedSize(width, height)
        self._overlay.setFixedSize(overlay_width, overlay_height)
        canvas_left = max((self._plot_viewport.width() - width) // 2, 0)
        canvas_top = max((self._plot_viewport.height() - height) // 2, 0)
        self._canvas_host.move(canvas_left, canvas_top)
        self._overlay.move(canvas_left - self._CONTROL_MARGIN, canvas_top - self._CONTROL_MARGIN)
        self._canvas_host.show()
        self._overlay.show()
        self._overlay.raise_()

    def _sync_overlay_geometry(self) -> None:
        self._sync_composition_grid()
        for cell_key, cell in self._plot_cells.items():
            rect = self._overlay_rect_from_canvas_rect(self._layout_map.plot_rects_px.get(cell_key, (0, 0, 1, 1)))
            domain_cell = self._composition.plot_cells.get(cell_key)
            occupied = bool(domain_cell and (domain_cell.snapshot_path or len(domain_cell.coordinates) or domain_cell.data_ref))
            signature = (tuple(rect), occupied)
            if signature != cell.overlay_signature:
                cell.block.setGeometry(*rect)
                cell.drop_target.setGeometry(0, 0, rect[2], rect[3])
                self._sync_drop_label(cell, cell_key)
                self._position_settings_button(cell)
                self._position_preset_controls(cell)
                cell.block.show()
                cell.drop_target.show()
                if cell.settings_button is not None:
                    cell.settings_button.raise_()
                if cell.preset_panel is not None:
                    cell.preset_panel.raise_()
                cell.overlay_signature = signature
            if cell_key == self._active_preset_control_cell:
                if self._populate_preset_controls(cell, refresh=False):
                    self._position_preset_controls(cell)
        self._clear_all_plot_cell_add_buttons()
        self._sync_element_overlay_geometry()
        self._set_add_controls_visible(self._controls_visible)

    def _create_plot_overlay_cell(self, cell: tuple[int, int], *, is_main: bool = False) -> _PlotCell:
        row, column = cell
        block = QtWidgets.QFrame(self._overlay)
        block.setObjectName("main_plot_block" if is_main else f"drop_plot_{row}_{column}")
        block.setProperty("plotRow", row)
        block.setProperty("plotColumn", column)
        block.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        block.setStyleSheet("background: transparent;")
        block.setMouseTracking(True)
        target = QtWidgets.QFrame(block)
        target.setObjectName("main_plot_area" if is_main else f"drop_plot_area_{row}_{column}")
        target.setProperty("plotRow", row)
        target.setProperty("plotColumn", column)
        target.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        target.setStyleSheet("background: transparent; border: none;")
        target.setMouseTracking(True)
        drop_label = QtWidgets.QLabel("drag & drop snapshot here", target)
        drop_label.setObjectName(f"label_plot_drop_here_{row}_{column}")
        drop_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        drop_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        drop_label.setStyleSheet(
            """
            QLabel {
                color: palette(mid);
                background: transparent;
                border: 1px dashed palette(mid);
                border-radius: 4px;
                padding: 6px;
            }
            """
        )
        self._register_drop_target(target, cell)
        self._register_context_menu_target(block, cell)
        self._register_context_menu_target(target, cell)
        plot_cell = _PlotCell(row=row, column=column, block=block, drop_target=target, drop_label=drop_label)
        self._create_settings_button(plot_cell)
        self._create_preset_controls(plot_cell)
        self._sync_drop_label(plot_cell, cell)
        return plot_cell

    def _delete_overlay_cell(self, plot_cell: _PlotCell) -> None:
        self._delete_preset_controls(plot_cell)
        if plot_cell.settings_button is not None:
            self._settings_button_targets.pop(plot_cell.settings_button, None)
            plot_cell.settings_button.setParent(None)
            plot_cell.settings_button.deleteLater()
            plot_cell.settings_button = None
        for button in plot_cell.add_buttons:
            self._add_button_drop_targets.pop(button, None)
            button.setParent(None)
            button.deleteLater()
        self._drop_targets.pop(plot_cell.drop_target, None)
        self._context_menu_targets.pop(plot_cell.block, None)
        self._context_menu_targets.pop(plot_cell.drop_target, None)
        plot_cell.block.setParent(None)
        plot_cell.block.deleteLater()

    def _create_settings_button(self, plot_cell: _PlotCell) -> None:
        button = QtWidgets.QToolButton(plot_cell.block)
        button.setObjectName(f"button_plot_settings_{plot_cell.row}_{plot_cell.column}")
        button.setProperty("iconName", "settings")
        button.setText("Presets")
        button.setToolTip("Choose or manage presets")
        button.setAutoRaise(False)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setIconSize(QtCore.QSize(18, 18))
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(self._settings_button_stylesheet())
        button.clicked.connect(lambda _checked=False, c=(plot_cell.row, plot_cell.column): self._toggle_preset_controls_for_cell(c))
        button.installEventFilter(self)
        self._settings_button_targets[button] = (plot_cell.row, plot_cell.column)
        apply_icon_color(button)
        plot_cell.settings_button = button
        self._position_settings_button(plot_cell)
        button.hide()

    def _create_preset_controls(self, plot_cell: _PlotCell) -> None:
        panel = load_ui("FiguresArea", "ui/plot_preset_panel.ui", parent=self._overlay)
        panel.setStyleSheet("QFrame#panel_plot_presets { background: palette(base); border: 1px solid palette(mid); border-radius: 4px; }")
        for key in ("discovery", "transform", "camera", "appearance", "filter", "slicer"):
            combo = require_child(panel, QtWidgets.QComboBox, f"combo_plot_{key}")
            combo.setToolTip("Settings are copied into this plot. Select the preset again to apply its latest saved settings.")
            combo.installEventFilter(self)
            # activated also fires when the same preset is explicitly chosen again.
            combo.activated.connect(lambda _index, c=(plot_cell.row, plot_cell.column), k=key: self._handle_plot_preset_combo_changed(c, k))
            plot_cell.preset_combos[key] = combo
            self._preset_control_targets[combo] = (plot_cell.row, plot_cell.column)
            self._preset_combo_targets[combo] = ((plot_cell.row, plot_cell.column), key)
        panel.installEventFilter(self)
        self._preset_control_targets[panel] = (plot_cell.row, plot_cell.column)
        plot_cell.preset_panel = panel
        panel.hide()

    def _delete_preset_controls(self, plot_cell: _PlotCell) -> None:
        if plot_cell.preset_panel is not None:
            self._preset_control_targets.pop(plot_cell.preset_panel, None)
        for combo in plot_cell.preset_combos.values():
            self._preset_control_targets.pop(combo, None)
            self._preset_combo_targets.pop(combo, None)
        plot_cell.preset_combos.clear()
        if plot_cell.preset_panel is not None:
            plot_cell.preset_panel.setParent(None)
            plot_cell.preset_panel.deleteLater()
            plot_cell.preset_panel = None

    def _clear_all_plot_cell_add_buttons(self) -> None:
        if self._global_main_title_button is not None:
            self._global_main_title_button.setParent(None)
            self._global_main_title_button.deleteLater()
            self._global_main_title_button = None
        for cell in self._plot_cells.values():
            for button in cell.add_buttons:
                self._add_button_drop_targets.pop(button, None)
                button.setParent(None)
                button.deleteLater()
            cell.add_buttons.clear()

    def _register_drop_target(self, widget: QtWidgets.QWidget, cell: tuple[int, int]) -> None:
        widget.setAcceptDrops(True)
        widget.installEventFilter(self)
        self._drop_targets[widget] = cell

    def _register_context_menu_target(self, widget: QtWidgets.QWidget, cell: tuple[int, int]) -> None:
        widget.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.DefaultContextMenu)
        widget.installEventFilter(self)
        self._context_menu_targets[widget] = cell

    def _sync_drop_label(self, plot_cell: _PlotCell, cell: tuple[int, int]) -> None:
        label = plot_cell.drop_label
        if label is None:
            return
        label.setGeometry(0, 0, plot_cell.drop_target.width(), plot_cell.drop_target.height())
        domain_cell = self._composition.plot_cells.get(cell)
        is_empty = domain_cell is None or (
            not bool(domain_cell.snapshot_path) and (not len(domain_cell.coordinates) and not domain_cell.data_ref)
        )
        label.setVisible(is_empty)
        label.raise_()

    def _position_settings_button(self, plot_cell: _PlotCell) -> None:
        button = plot_cell.settings_button
        if button is None:
            return
        button.adjustSize()
        width = max(button.sizeHint().width(), 86)
        height = max(button.sizeHint().height(), 28)
        button.setFixedSize(width, height)
        button.move(max(plot_cell.block.width() - button.width() - 4, 0), 4)

    @staticmethod
    def _settings_button_stylesheet() -> str:
        return """
            QToolButton {
                color: palette(button-text);
                background: palette(button);
                border: 1px solid palette(mid);
                border-radius: 4px;
                padding: 3px 8px;
            }
            QToolButton:hover {
                background: palette(light);
                border-color: palette(highlight);
            }
            QToolButton:pressed {
                background: palette(midlight);
            }
            QToolButton::menu-indicator {
                image: none;
                width: 0px;
            }
            """

    def _position_preset_controls(self, plot_cell: _PlotCell) -> None:
        panel = plot_cell.preset_panel
        if panel is None:
            return
        panel.adjustSize()
        available = self._overlay.rect().adjusted(4, 4, -4, -4)
        width = min(max(panel.sizeHint().width(), 1), max(available.width(), 1))
        height = min(max(panel.sizeHint().height(), 1), max(available.height(), 1))
        panel.setFixedSize(width, height)
        corner = plot_cell.block.mapTo(self._overlay, QtCore.QPoint(plot_cell.block.width(), 32))
        panel.move(max(available.left(), min(corner.x() - width, available.right() - width)),
                   max(available.top(), min(corner.y(), available.bottom() - height)))

    def _register_add_button_drop_target(
        self,
        button: QtWidgets.QPushButton,
        *,
        source_cell: tuple[int, int],
        direction: str,
    ) -> None:
        button.setAcceptDrops(True)
        button.installEventFilter(self)
        self._add_button_drop_targets[button] = (source_cell, direction)

    def _configure_add_button(
        self,
        button: QtWidgets.QPushButton,
        direction: str,
        *,
        source_cell: tuple[int, int],
    ) -> None:
        button.setProperty("iconName", "add_circle")
        button.setMenu(self._subplot_add_menu(direction, source_cell=source_cell))

    def _main_title_add_menu(self) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self._widget)
        menu.addAction("Add Main Title…", lambda checked=False: self._add_figure_element("main_title", "top", None))
        return menu

    def _subplot_add_menu(self, direction: str, *, source_cell: tuple[int, int]) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self._widget)
        add_plot_action = menu.addAction("Add Plot", lambda checked=False, d=direction, c=source_cell: self._add_plot_adjacent(c, d))
        add_plot_action.setEnabled(direction in self._valid_add_directions(source_cell))
        menu.addAction("Add Plot Subtitle…", lambda checked=False, d=direction, c=source_cell: self._add_figure_element("plot_title", d, c))
        menu.addAction("Add Caption…", lambda checked=False, d=direction, c=source_cell: self._add_figure_element("caption", d, c))
        return menu

    def _add_plot_adjacent(self, source_cell: tuple[int, int], direction: str, *, redraw: bool = True) -> QtWidgets.QFrame:
        source = self._plot_cells.get(source_cell)
        if source is None:
            raise KeyError(f"Unknown source plot cell: {source_cell}")
        if direction not in self._valid_add_directions(source_cell):
            self._show_status('Cannot add a plot in this direction.')
            return source.block
        target_cell = self._adjacent_cell(source_cell, direction)
        existing = self._plot_cells.get(target_cell)
        if existing is not None:
            self._show_status('This grid cell already contains a plot.')
            return existing.block
        self._plot_drop_count += 1
        plot_cell = self._create_plot_overlay_cell(target_cell)
        self._plot_cells[target_cell] = plot_cell
        self._composition.add_plot_cell(*target_cell)
        from FiguresArea.composition_service import reserve_grid
        shifted = target_cell[0] < 0 or target_cell[1] < 0
        self._composition = reserve_grid(self._composition)
        self._plot_settings = self._composition.settings
        if shifted:
            offset_row, offset_column = max(-target_cell[0], 0), max(-target_cell[1], 0)
            self._snapshot_jobs = {(row + offset_row, column + offset_column): job
                                   for (row, column), job in self._snapshot_jobs.items()}
            if self._pending_transform is not None:
                row, column = self._pending_transform['cell']
                self._pending_transform['cell'] = (row + offset_row, column + offset_column)
            self._active_preset_control_cell = self._active_settings_button_cell = None
            for overlay_cell in self._plot_cells.values():
                self._delete_overlay_cell(overlay_cell)
            self._plot_cells.clear()
        self._sync_composition_grid()
        self._sync_parameter_elements()
        if shifted:
            target_cell = (max(target_cell[0], 0), max(target_cell[1], 0))
            plot_cell = self._plot_cells[target_cell]
        if redraw:
            self._redraw_figure()
        self.measurements_changed.emit()
        self._show_status(f"Added plot area at row {target_cell[0]}, column {target_cell[1]}.")
        return plot_cell.block

    @staticmethod
    def _adjacent_cell(source_cell: tuple[int, int], direction: str) -> tuple[int, int]:
        row, column = source_cell
        offsets = {
            "top": (-1, 0),
            "left": (0, -1),
            "right": (0, 1),
            "bottom": (1, 0),
        }
        row_offset, column_offset = offsets[direction]
        return row + row_offset, column + column_offset

    def _valid_add_directions(self, source_cell: tuple[int, int]) -> set[str]:
        row, column = source_cell
        valid: set[str] = set()
        if self._adjacent_cell(source_cell, "top") not in self._plot_cells and not any(
            other_column == column and other_row < row for other_row, other_column in self._plot_cells
        ):
            valid.add("top")
        if self._adjacent_cell(source_cell, "bottom") not in self._plot_cells and not any(
            other_column == column and other_row > row for other_row, other_column in self._plot_cells
        ):
            valid.add("bottom")
        if self._adjacent_cell(source_cell, "left") not in self._plot_cells and not any(
            other_row == row and other_column < column for other_row, other_column in self._plot_cells
        ):
            valid.add("left")
        if self._adjacent_cell(source_cell, "right") not in self._plot_cells and not any(
            other_row == row and other_column > column for other_row, other_column in self._plot_cells
        ):
            valid.add("right")
        return valid

    @staticmethod
    def _add_button_directions() -> tuple[str, ...]:
        return "top", "left", "right", "bottom"

    def _rebuild_main_title_add_button(self) -> None:
        if self._global_main_title_button is None:
            button = QtWidgets.QPushButton(self._overlay)
            button.setObjectName("add_top_button")
            button.setProperty("iconName", "add_circle")
            button.setFlat(False)
            button.setIconSize(QtCore.QSize(24, 24))
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setMenu(self._main_title_add_menu())
            button.setStyleSheet(self._add_button_stylesheet(radius=16))
            apply_icon_color(button)
            self._global_main_title_button = button
        self._position_main_title_add_button()
        self._global_main_title_button.raise_()

    def _position_main_title_add_button(self) -> None:
        if self._global_main_title_button is None:
            return
        button = self._global_main_title_button
        button.setFixedSize(self._overlay.width(), self._GLOBAL_ADD_BUTTON_HEIGHT)
        button.move(0, 0)
        button.setVisible(self._controls_visible and not self._has_main_title())

    def _has_main_title(self) -> bool:
        return any(
            element.kind == "main_title" and element.visible
            for element in self._composition.figure_elements.values()
        )

    def _create_subplot_add_button(
        self,
        source_cell: tuple[int, int],
        direction: str,
        parent: QtWidgets.QWidget,
    ) -> QtWidgets.QPushButton:
        row, column = source_cell
        button = QtWidgets.QPushButton(parent)
        button.setObjectName(f"add_{direction}_button_for_plot_{row}_{column}")
        button.setProperty("addDirection", direction)
        button.setFlat(False)
        button.setFixedSize(self._ADD_BUTTON_SIZE, self._ADD_BUTTON_SIZE)
        button.setIconSize(QtCore.QSize(24, 24))
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(self._add_button_stylesheet(radius=14))
        self._configure_add_button(button, direction, source_cell=source_cell)
        self._register_add_button_drop_target(button, source_cell=source_cell, direction=direction)
        apply_icon_color(button)
        self._position_overlay_add_button(button, direction, source_cell)
        button.setVisible(self._controls_visible)
        button.raise_()
        return button

    def _position_overlay_add_button(
        self,
        button: QtWidgets.QPushButton,
        direction: str,
        source_cell: tuple[int, int],
    ) -> None:
        x, y, width, height = self._overlay_rect_from_canvas_rect(
            self._layout_map.plot_rects_px.get(source_cell, (0, 0, 1, 1))
        )
        button_width = button.width()
        button_height = button.height()
        positions = {
            "top": (x + (width - button_width) // 2, y - button_height - 2),
            "left": (x - button_width - 2, y + (height - button_height) // 2),
            "right": (min(x + width + 2, self._overlay.width() - button_width), y + (height - button_height) // 2),
            "bottom": (x + (width - button_width) // 2, min(y + height + 2, self._overlay.height() - button_height)),
        }
        button.move(*positions[direction])

    @staticmethod
    def _add_button_stylesheet(*, radius: int) -> str:
        _ = radius
        return f"""
            QPushButton {{
                padding: 1px;
            }}
            QPushButton::menu-indicator {{
                image: none;
                width: 0px;
            }}
            """

    def _raise_plot_cell_buttons(self, cell: _PlotCell) -> None:
        for button in cell.add_buttons:
            if button.parent() is not self._overlay:
                button.setParent(self._overlay)
            button.setVisible(self._controls_visible)
            self._position_overlay_add_button(button, str(button.property("addDirection")), (cell.row, cell.column))
            button.raise_()

    def _set_add_controls_visible(self, visible: bool) -> None:
        self._controls_visible = visible
        if self._global_main_title_button is not None:
            self._global_main_title_button.setVisible(False)
        for cell in self._plot_cells.values():
            for button in cell.add_buttons:
                button.setVisible(False)

    def _handle_add_button_drop_event(self, widget: QtWidgets.QWidget, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.Type.DragEnter:
            if self._snapshot_path_from_mime(event.mimeData()) is not None:
                event.acceptProposedAction()
                return True
        if event.type() == QtCore.QEvent.Type.Drop:
            path = self._snapshot_path_from_mime(event.mimeData())
            if path is None:
                return False
            source_cell, direction = self._add_button_drop_targets[widget]
            if direction not in self._valid_add_directions(source_cell):
                return False
            self._add_plot_adjacent(source_cell, direction, redraw=False)
            target_cell = self._adjacent_cell(source_cell, direction)
            target = self._plot_cells.get(target_cell)
            if target is not None and self._render_snapshot(path, target=target.drop_target):
                event.acceptProposedAction()
                return True
        return super().eventFilter(widget, event)

    def _populate_preset_controls(self, plot_cell: _PlotCell, *, refresh: bool = True) -> bool:
        domain_cell = self._composition.plot_cells.get((plot_cell.row, plot_cell.column))
        if domain_cell is None or not plot_cell.preset_combos:
            return False
        state = domain_cell.render_state
        paths = self._selected_preset_paths(domain_cell)
        base = state.get("snapshot_base", {})
        sources = state.get("component_sources", {})
        signature = (tuple(paths.items()), tuple(sources.items()), bool(base))
        if not refresh and signature == plot_cell.preset_signature:
            return False
        source_label = require_child(plot_cell.preset_panel, QtWidgets.QLabel, "label_snapshot_source")
        source_label.setText(str(base.get("name") or domain_cell.snapshot_label or "Custom plot"))
        source_label.setToolTip(f"Captured: {base.get('created_at') or 'unknown'}. Drop an updated snapshot onto this plot to replace its saved view.")
        entries = {"discovery": self._discovery_entries(), **{
            kind: self._preset_entries("filters" if kind == "filter" else kind)
            for kind in ("transform", "camera", "appearance", "filter", "slicer")}}
        has_projection = bool(paths.get("discovery"))
        self._refreshing_preset_controls = True
        try:
            for kind, combo in plot_cell.preset_combos.items():
                combo.clear()
                if base:
                    combo.addItem("From snapshot", "__snapshot__")
                else:
                    combo.addItem("Custom", "__custom__")
                if kind in ("transform", "filter", "slicer"):
                    combo.addItem("None (Original)" if kind == "transform" else "None", "__original__" if kind == "transform" else "__none__")
                for label, path in entries[kind]:
                    combo.addItem(label, str(path))
                    if kind == "transform" and not has_projection:
                        combo.model().item(combo.count() - 1).setEnabled(False)
                source = sources.get(kind)
                current = paths.get(kind) if source == "preset" or not base else None
                if source == "none":
                    current = "__original__" if kind == "transform" else "__none__"
                elif source == "custom":
                    current = "__custom__"
                elif base and source is None:
                    current = "__snapshot__"
                index = combo.findData(current)
                if index < 0:
                    label = f"{Path(current).stem} (saved copy)" if current and not str(current).startswith("__") else "Custom"
                    combo.addItem(label, "__custom__")
                    index = combo.count() - 1
                combo.setCurrentIndex(index)
        finally:
            self._refreshing_preset_controls = False
        plot_cell.preset_signature = signature
        return True

    def refresh_preset_menus(self) -> None:
        for cell in self._plot_cells.values():
            cell.preset_signature = None
            if cell.preset_panel is not None and cell.preset_panel.isVisible():
                self._populate_preset_controls(cell)

    def _show_preset_controls_for_cell(self, cell: tuple[int, int]) -> None:
        self._active_preset_control_cell = cell
        self._show_settings_button_for_cell(cell)
        for cell_key, plot_cell in self._plot_cells.items():
            panel = plot_cell.preset_panel
            if panel is None:
                continue
            if cell_key == cell:
                self._populate_preset_controls(plot_cell)
                self._position_preset_controls(plot_cell)
                panel.show()
                panel.raise_()
            else:
                panel.hide()

    def _toggle_preset_controls_for_cell(self, cell: tuple[int, int]) -> None:
        plot_cell = self._plot_cells.get(cell)
        if plot_cell is None or plot_cell.preset_panel is None:
            return
        if plot_cell.preset_panel.isVisible():
            plot_cell.preset_panel.hide()
            self._active_preset_control_cell = None
            return
        self._show_preset_controls_for_cell(cell)

    def _show_settings_button_for_cell(self, cell: tuple[int, int]) -> None:
        self._active_settings_button_cell = cell
        for cell_key, plot_cell in self._plot_cells.items():
            button = plot_cell.settings_button
            if button is None:
                continue
            button.setVisible(cell_key == cell)
            if cell_key == cell:
                self._position_settings_button(plot_cell)
                button.raise_()

    def _hide_plot_cell_controls_if_not_hovered(self, cell: tuple[int, int]) -> None:
        if self._disposed:
            return
        plot_cell = self._plot_cells.get(cell)
        if plot_cell is None:
            return
        if any(combo.view().isVisible() for combo in plot_cell.preset_combos.values()):
            return
        global_position = QtGui.QCursor.pos()
        if plot_cell.preset_panel is not None and plot_cell.preset_panel.rect().contains(plot_cell.preset_panel.mapFromGlobal(global_position)):
            return
        local_position = plot_cell.block.mapFromGlobal(global_position)
        if plot_cell.block.rect().contains(local_position):
            return
        if plot_cell.settings_button is not None:
            plot_cell.settings_button.hide()
        if plot_cell.preset_panel is not None:
            plot_cell.preset_panel.hide()
        if self._active_settings_button_cell == cell:
            self._active_settings_button_cell = None
        if self._active_preset_control_cell == cell:
            self._active_preset_control_cell = None

    def _handle_plot_preset_combo_changed(self, cell: tuple[int, int], kind: str) -> None:
        if self._refreshing_preset_controls:
            return
        plot_cell = self._plot_cells.get(cell)
        if plot_cell is None:
            return
        combo = plot_cell.preset_combos.get(kind)
        if combo is None:
            return
        value = combo.currentData()
        if value is None or str(value) == "__custom__":
            return
        if kind == "transform" and str(value) == "__original__":
            self._apply_original_projection(cell)
            self._show_preset_controls_for_cell(cell)
            return
        self._apply_component_preset(cell, kind, str(value))
        self._show_preset_controls_for_cell(cell)

    def _apply_component_preset(self, cell: tuple[int, int], kind: str, path: Path | str) -> bool:
        self._cancel_snapshot_jobs(cell)
        plot_cell = self._composition.plot_cells.get(cell)
        if plot_cell is None:
            return False
        value = str(path)
        if kind == "transform" and value != "__snapshot__":
            return self._start_figure_transform(cell, Path(value))
        self._cancel_transform()
        self._pending_transform = None
        if kind == "discovery" and value != "__snapshot__":
            paths = self._selected_preset_paths(plot_cell)
            paths["discovery"] = value
            if self._snapshot_service.projection_needs_background(Path(value)):
                return self._queue_projection_change(cell, source=Path(value))
            try:
                prepared = self._snapshot_service.prepare_projection(Path(value))
                self._apply_projection_data(plot_cell, prepared, paths)
            except ValueError as error:
                self._show_status(str(error))
                return False
        elif kind in ("slicer", "appearance", "filter", "transform", "discovery"):
            # Metadata selection and frozen coordinate loading belong off the GUI thread.
            state = copy.deepcopy(plot_cell.render_state)
            captured = copy.copy(plot_cell)
            captured.render_state = state
            revision = self._transform_coordinator.submit(lambda cancelled:
                self._snapshot_service.prepare_component(captured, kind, value, cancelled=cancelled))
            self._pending_transform = {"revision": revision, "cell": cell, "target": plot_cell,
                                       "state": state, "preset": path, "component": kind}
            self._show_status(f"Applying {kind} settings…")
            return True
        else:
            try:
                prepared = self._snapshot_service.prepare_component(plot_cell, kind, value)
            except ValueError as error:
                self._show_status(str(error))
                return False
            self._apply_prepared_snapshot(plot_cell, prepared)
        self._finish_loaded_plot(cell)
        self._redraw_figure()
        self._show_status('')
        self._notify_component_edit(plot_cell, kind)
        return True

    def _notify_component_edit(self, plot_cell, kind):
        key = {"filter": "filters"}.get(kind, kind)
        keys = [key, "preset_paths", "component_sources"]
        if kind in ("appearance", "filter"):
            keys.append("preset_metadata")
        if kind == "slicer":
            keys.append("slicer_selection")
        if kind == "discovery":
            keys.append("transform")
        self._notify_plot_edit({"kind": "render_state", "values": {
            key: copy.deepcopy(plot_cell.render_state.get(key)) for key in keys}})

    def _finish_transform_activity(self):
        activity, self._transform_activity = self._transform_activity, None
        if activity is not None:
            activity.finish()

    def _cancel_transform(self):
        self._transform_coordinator.cancel_pending()
        self._pending_transform = None
        self._finish_transform_activity()

    def _start_figure_transform(self, cell, path):
        return self._queue_projection_change(cell, path)

    def _queue_projection_change(self, cell, preset=None, source=None):
        self._cancel_snapshot_jobs(cell)
        self._cancel_transform()
        target = self._composition.plot_cells.get(cell)
        if target is None:
            return False
        state = copy.deepcopy(target.render_state)
        paths = self._selected_preset_paths(target)
        if source is not None:
            paths['discovery'] = str(source)
        service = self._transform_service
        revision = self._transform_coordinator.submit(
            lambda cancelled: service.prepare(state, paths, preset, cancelled=cancelled))
        self._pending_transform = {'revision': revision, 'cell': cell, 'target': target,
                                   'state': state, 'preset': preset, 'source': source}
        if self._activity_manager is not None:
            self._transform_activity = self._activity_manager.progress('Preparing figure coordinates…')
        self._show_status('Preparing figure coordinates…')
        return True

    @QtCore.Slot(int, object)
    def _figure_transform_ready(self, revision, prepared):
        pending = self._pending_transform
        if pending is None or pending['revision'] != revision or not isinstance(prepared, PlotCell):
            return
        self._pending_transform = None
        self._finish_transform_activity()
        cell, target = pending['cell'], pending['target']
        if self._disposed or self._composition.plot_cells.get(cell) is not target or target.render_state != pending['state']:
            return
        prepared.snapshot_label = target.snapshot_label
        self._apply_prepared_snapshot(target, prepared)
        if pending.get("source") is not None:
            target.render_state.setdefault("component_sources", {})["discovery"] = "preset"
        self._finish_loaded_plot(cell)
        self._redraw_figure()
        if pending.get("component"):
            self._show_status('')
            self._notify_component_edit(target, pending["component"])
            self._show_preset_controls_for_cell(cell)
            return
        self._show_status('Applied transformation.' if pending['preset'] else 'Restored Original projection coordinates.')
        self._notify_plot_edit({'kind': 'render_state', 'values': {
            'transform': copy.deepcopy(target.render_state.get('transform')),
            'preset_paths': copy.deepcopy(target.render_state['preset_paths']),
            'component_sources': copy.deepcopy(target.render_state.get('component_sources', {})),
        }})

    @QtCore.Slot(int, str)
    def _figure_transform_failed(self, revision: int, message: str) -> None:
        pending = self._pending_transform
        if pending is None or int(pending.get("revision", -1)) != revision:
            return
        self._pending_transform = None
        if self._transform_activity is not None:
            self._transform_activity.retain_failed(f"Transformation failed: {message}")
        self._finish_transform_activity()
        self._show_status(f"Transformation failed: {message}")
        cell = pending.get("cell")
        if isinstance(cell, tuple):
            self._show_preset_controls_for_cell(cell)

    @QtCore.Slot(int)
    def _figure_transform_cancelled(self, revision: int) -> None:
        pending = self._pending_transform
        if pending is not None and int(pending.get("revision", -1)) == revision:
            self._pending_transform = None
            self._finish_transform_activity()

    def _selected_preset_paths(self, plot_cell: Any) -> dict[str, str | None]:
        state = self._safe_dict(plot_cell.render_state)
        paths = self._safe_dict(state.get("preset_paths"))
        return {
            "snapshot": str(plot_cell.snapshot_path) if plot_cell.snapshot_path else self._optional_path_text(paths.get("snapshot")),
            "discovery": self._optional_path_text(paths.get("discovery")),
            "transform": self._optional_path_text(paths.get("transform")),
            "camera": self._optional_path_text(paths.get("camera")),
            "appearance": self._optional_path_text(paths.get("appearance")),
            "filter": self._optional_path_text(paths.get("filter")),
            "slicer": self._optional_path_text(paths.get("slicer")),
        }

    @staticmethod
    def _optional_path_text(value: object) -> str | None:
        text = str(value or "").strip()
        return text or None

    def _snapshot_entries(self) -> list[tuple[str, Path]]:
        return self._preset_entries("snapshots")

    def _preset_entries(self, preset_folder: str) -> list[tuple[str, Path]]:
        if self._project_root is None:
            return []
        root = self._project_root / "presets" / preset_folder
        if not root.exists():
            return []
        return [(entry.label, entry.path) for entry in PresetRepository(root).list_entries()]

    def _discovery_entries(self) -> list[tuple[str, Path]]:
        if self._project_root is None:
            return []
        root = self._project_root / "discovery"
        if not root.exists():
            return []
        entries: list[tuple[str, Path]] = []
        for path in sorted(root.glob("*.sqlite"), key=lambda item: item.name.lower()):
            entries.append((path.stem, path))
        return entries

    def _render_snapshot(
        self,
        snapshot_path: Path,
        *,
        target: QtWidgets.QFrame | None = None,
        announce: bool = True,
        plot_overrides: dict[str, Any] | None = None,
        label: str | None = None,
        show_activity: bool = True,
    ) -> bool:
        cell_key = self._cell_key_for_target(target or self._plot_area) or (0, 0)
        self._cancel_transform()
        self._cancel_snapshot_jobs(cell_key)
        if self._snapshot_service.needs_background(snapshot_path) or "transform" in (plot_overrides or {}).get("state", {}):
            future = self._work_service.prepare_snapshot(self._snapshot_service, snapshot_path, **({"overrides": copy.deepcopy(plot_overrides)} if plot_overrides is not None else {}))
            self._snapshot_jobs[cell_key] = _PendingPlotLoad(
                future, self._composition.plot_cells[cell_key], snapshot_path,
                copy.deepcopy(plot_overrides), announce, label=label,
            )
            self._snapshot_timer.start()
            self._show_status("Loading snapshot into figure…")
            return True
        if show_activity and self._activity_manager is not None:
            with self._activity_manager.busy("Loading snapshot into figure…"):
                return self._render_snapshot(
                    snapshot_path,
                    target=target,
                    announce=announce,
                    plot_overrides=plot_overrides,
                    label=label,
                    show_activity=False,
                )
        try:
            prepared = self._snapshot_service.prepare(snapshot_path)
        except ValueError as error:
            self._show_status(str(error))
            return False
        cell_key = self._cell_key_for_target(target or self._plot_area)
        if cell_key is None:
            cell_key = (0, 0)
        self._apply_plot_overrides(prepared, plot_overrides)
        if label is not None:
            prepared.snapshot_label = label
        plot_cell = self._composition.plot_cells[cell_key]
        self._apply_prepared_snapshot(plot_cell, prepared)
        self._finish_loaded_plot(cell_key)
        self._redraw_figure(show_activity=show_activity)
        if announce:
            self._show_status(f"Rendered snapshot '{snapshot_path.stem}'.")
        return True

    def _finish_loaded_plot(self, cell) -> None:
        self._sync_parameter_elements()
        self._update_subtitle_text_for_cell(cell)
        # Legacy animations have no stored composition. Their frame must supply
        # its legend mappings and title before final-page dimensions are fixed.
        if self._composition.settings.layout_version < 2:
            from FiguresArea.page_layout import migrate_page_dimensions
            self._composition = migrate_page_dimensions(self._composition)
            self._plot_settings = self._composition.settings

    def _cancel_snapshot_jobs(self, cell=None) -> None:
        for key in list(self._snapshot_jobs):
            if cell is None or cell == key:
                self._snapshot_jobs.pop(key).future.cancel()

    def _apply_projection_data(self, target, prepared, paths) -> None:
        target.reserved_only = False
        target.coordinates, target.metadata_ids, target.metadata = prepared.coordinates, prepared.metadata_ids, prepared.metadata
        paths["transform"] = None
        target.render_state.setdefault("component_sources", {}).update(discovery="preset", transform="none")
        target.render_state.pop("transform", None)
        target.render_state.pop("snapshot_projection", None)
        target.render_state["map_reference_bounds"] = prepared.render_state.get("map_reference_bounds")
        target.render_state["preset_paths"] = paths
        self._reanchor_plot_pins(target)

    def _poll_snapshot_jobs(self) -> None:
        for key, job in list(self._snapshot_jobs.items()):
            if not job.future.done():
                continue
            del self._snapshot_jobs[key]
            if self._disposed or self._composition.plot_cells.get(key) is not job.target:
                continue
            try:
                prepared = job.future.result()
            except Exception as error:
                if key not in self._layout_map.plot_rects_px:
                    self._redraw_figure(show_activity=False)
                self._show_status(f"Could not load plot: {error}")
                continue
            if job.label is not None:
                prepared.snapshot_label = job.label
            if job.projection:
                paths = self._selected_preset_paths(job.target)
                paths.update(snapshot=None, discovery=str(job.path))
                self._apply_projection_data(job.target, prepared, paths)
            else:
                self._apply_prepared_snapshot(job.target, prepared)
            self._finish_loaded_plot(key)
            self._redraw_figure(show_activity=False)
            if job.announce:
                self._show_status(f"Loaded plot '{job.path.stem}'.")
        if not self._snapshot_jobs:
            self._snapshot_timer.stop()

    def _prepare_slicer_animation_plot_cell(
        self,
        frame: SlicerAnimationFrame,
        base_snapshot_path: Path,
    ) -> PlotCell:
        overrides = copy.deepcopy(frame.plot_overrides)
        state = {"slicer_selection": {"column": frame.column, "values": list(frame.active_values)}}
        if isinstance(overrides.get('state'), dict):
            state.update(overrides['state'])
        overrides['state'] = state
        prepared = self._snapshot_service.prepare_with_overrides(base_snapshot_path, overrides)
        prepared.snapshot_label = frame.label
        return prepared

    @staticmethod
    def _apply_prepared_snapshot(target: PlotCell, source: PlotCell) -> None:
        target.reserved_only = False
        target.snapshot_path = source.snapshot_path
        target.snapshot_label = source.snapshot_label
        target.coordinates = source.coordinates
        target.metadata_ids = source.metadata_ids
        target.metadata = source.metadata
        target.render_state = dict(source.render_state)
        # Replacing data must also replace its identity. Direct frame exports
        # do not pass through snapshot_composition's normal invalidation step.
        target.data_ref = source.data_ref
        target.data_key = source.data_key
        target.data_sources = source.data_sources
        target.point_count = source.point_count

    def _apply_plot_overrides(self, plot_cell, overrides):
        FigureTransformService(self._snapshot_service, cache=self._cache_budgets.transforms).apply_overrides(plot_cell, overrides)

    def _cell_key_for_target(self, target: QtWidgets.QFrame) -> tuple[int, int] | None:
        for cell_key, cell in self._plot_cells.items():
            if target is cell.drop_target or target is cell.block:
                return cell_key
        return self._drop_targets.get(target)

    def _show_plot_cell_context_menu(self, widget: QtWidgets.QWidget, event: QtCore.QEvent) -> None:
        cell = self._context_menu_targets.get(widget)
        if cell is None:
            return
        menu = self._build_plot_cell_context_menu(cell)
        self._popup_context_menu(menu, widget, event)

    def _build_plot_cell_context_menu(self, cell: tuple[int, int]) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self._widget)
        clear_action = menu.addAction("Clear Plot")
        clear_action.triggered.connect(lambda checked=False, c=cell: self._clear_plot_cell(c))
        return menu

    def _show_pin_context_menu(
        self,
        widget: QtWidgets.QWidget,
        event: QtCore.QEvent,
        cell: tuple[int, int],
        annotation_id: str,
    ) -> None:
        menu = self._build_pin_context_menu(cell, annotation_id)
        self._popup_context_menu(menu, widget, event)

    def _build_pin_context_menu(self, cell: tuple[int, int], annotation_id: str) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self._widget)
        remove_action = menu.addAction("Remove Pin")
        remove_action.triggered.connect(
            lambda checked=False, c=cell, a=annotation_id: self._remove_plot_pin(c, a)
        )
        return menu

    def _remove_plot_pin(self, cell: tuple[int, int], annotation_id: str) -> bool:
        plot_cell = self._composition.plot_cells.get(cell)
        if plot_cell is None:
            return False
        pinboard = self._safe_dict(plot_cell.render_state.get("pinboard"))
        annotations = pinboard.get("annotations")
        if not isinstance(annotations, list):
            return False
        kept_annotations = [
            annotation
            for annotation in annotations
            if not isinstance(annotation, dict) or str(annotation.get("annotation_id") or "") != annotation_id
        ]
        if len(kept_annotations) == len(annotations):
            return False
        pinboard["annotations"] = kept_annotations
        plot_cell.render_state["pinboard"] = pinboard
        self._set_pin_hover_rect(None)
        self._redraw_figure()
        self._show_status('')
        self._notify_plot_edit(
            {
                "kind": "pin",
                "annotation_id": annotation_id,
                "values": {"removed": True},
            }
        )
        return True

    def _clear_plot_cell(self, cell: tuple[int, int]) -> bool:
        self._cancel_snapshot_jobs(cell)
        self._cancel_transform()
        self._pending_transform = None
        plot_cell = self._composition.plot_cells.get(cell)
        if plot_cell is None:
            return False
        plot_cell.snapshot_path = None
        plot_cell.snapshot_label = None
        plot_cell.coordinates = []
        plot_cell.metadata_ids = []
        plot_cell.metadata = {}
        plot_cell.data_ref = None
        plot_cell.point_count = 0
        plot_cell.render_state.clear()
        self._update_subtitle_text_for_cell(cell)
        self._redraw_figure()
        self._show_status(f"Cleared plot area at row {cell[0]}, column {cell[1]}.")
        return True

    def _update_subtitle_text_for_cell(
        self,
        cell: tuple[int, int],
        *,
        composition: FigureComposition | None = None,
    ) -> None:
        target = composition or self._composition
        element = target.figure_elements.get(f"plot_title_settings_{cell[0]}_{cell[1]}")
        if element is not None and element.auto_text:
            element.text = self._default_subtitle_text(cell, composition=target)

    def _default_subtitle_text(
        self,
        cell: tuple[int, int],
        *,
        composition: FigureComposition | None = None,
    ) -> str:
        plot_cell = (composition or self._composition).plot_cells.get(cell)
        if plot_cell is not None and plot_cell.snapshot_label:
            return plot_cell.snapshot_label
        return f"Plot {cell[0] + 1}, {cell[1] + 1}"

    def _add_figure_element(
        self,
        kind: FigureElementKind,
        direction: FigureElementDirection,
        source_cell: tuple[int, int] | None,
    ) -> FigureElement:
        if kind == "main_title":
            source_cell = None
            existing = self._existing_main_title(direction)
            if existing is not None:
                self._select_element(existing.element_id)
                self._show_status(f"Selected existing main title on {direction}.")
                return existing
        elif source_cell not in self._plot_cells:
            raise KeyError(f"Unknown source plot cell: {source_cell}")
        element_id = self._composition.next_element_id(kind)
        element = FigureElement(
            element_id=element_id,
            kind=kind,
            direction=direction,
            source_cell=source_cell,
            text=self._default_element_text(kind),
            caption_generated=kind == "caption",
            font_size=14.0 if kind == "main_title" else 10.0,
            order=len(self._composition.figure_elements),
        )
        self._composition.figure_elements[element_id] = element
        if source_cell is not None:
            self._composition.plot_cells[source_cell].reserved_only = False
            self._composition.plot_cells[source_cell].element_ids.append(element_id)
        self._redraw_figure()
        self._select_element(element_id)
        if self._element_can_edit_text(element):
            self._edit_figure_element_text(element_id)
        self._show_status(f"Added {kind.replace('_', ' ')} to {direction}.")
        return element

    def _existing_main_title(self, direction: str) -> FigureElement | None:
        for element in self._composition.figure_elements.values():
            if element.kind == "main_title" and element.direction == direction and element.source_cell is None:
                return element
        return None

    def _sync_element_overlay_geometry(self) -> None:
        for element_id, element in self._composition.figure_elements.items():
            if not element.visible:
                continue
            zone = self._element_widgets.get(element_id)
            if zone is None:
                zone = QtWidgets.QFrame(self._overlay)
                zone.setObjectName(f"figure_element_{element_id}")
                zone.setProperty("figureElementId", element_id)
                zone.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
                zone.setStyleSheet("background: transparent;")
                zone.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.DefaultContextMenu)
                zone.installEventFilter(self)
                self._element_context_menu_targets[zone] = element_id
                self._element_widgets[element_id] = zone
            rect = QtCore.QRect(*self._overlay_rect_from_canvas_rect(self._layout_map.element_rects_px.get(element_id, (0, 0, 1, 1))))
            if zone.geometry() != rect or zone.isHidden():
                zone.setGeometry(rect)
                zone.show()
                zone.raise_()
        for element_id, zone in list(self._element_widgets.items()):
            element = self._composition.figure_elements.get(element_id)
            if element is not None and element.visible and element_id in self._layout_map.element_rects_px:
                continue
            self._element_context_menu_targets.pop(zone, None)
            self._element_widgets.pop(element_id, None)
            zone.setParent(None)
            zone.deleteLater()

    def _show_element_context_menu(self, widget: QtWidgets.QWidget, event: QtCore.QEvent) -> None:
        element_id = self._element_context_menu_targets.get(widget)
        if element_id is None:
            return
        self._select_element(element_id)
        menu = self._build_element_context_menu(widget, element_id)
        if menu is None:
            return
        self._popup_context_menu(menu, widget, event)

    def _build_element_context_menu(self, parent: QtWidgets.QWidget, element_id: str) -> QtWidgets.QMenu | None:
        element = self._composition.figure_elements.get(element_id)
        if element is None:
            return None
        menu = QtWidgets.QMenu(self._widget)
        if self._element_can_edit_text(element):
            edit_action = menu.addAction(f"Edit {self._element_menu_label(element).title()}…")
            edit_action.triggered.connect(lambda checked=False, e=element_id: self._edit_figure_element_text(e))
            menu.addSeparator()
        remove_action = menu.addAction(f"Remove {self._element_menu_label(element).title()}")
        remove_action.triggered.connect(lambda checked=False, e=element_id: self._remove_figure_element(e))
        return menu

    def _popup_context_menu(self, menu: QtWidgets.QMenu, widget: QtWidgets.QWidget, event: QtCore.QEvent) -> None:
        self._active_context_menu = menu
        menu.aboutToHide.connect(self._clear_active_context_menu)
        global_position = event.globalPos() if hasattr(event, "globalPos") else widget.mapToGlobal(QtCore.QPoint(0, widget.height()))
        menu.popup(global_position)

    def _clear_active_context_menu(self) -> None:
        self._active_context_menu = None

    def _edit_figure_element_text(self, element_id: str) -> bool:
        element = self._composition.figure_elements.get(element_id)
        if element is None or not self._element_can_edit_text(element):
            return False
        if element.kind == "caption":
            return self._edit_caption_element_text(element_id)
        if element.kind == 'legend' and element.legend_type == 'scale':
            from FiguresArea.legend_data import scales_for_element
            from FiguresArea.legend_groups import legend_cells
            scales = scales_for_element(element, self._composition)
            if not scales:
                return False
            index = 0
            if len(scales) > 1:
                choices = [f"{index + 1}: {scale['column']} ({scale['channel']})"
                           for index, scale in enumerate(scales)]
                choice, accepted = QtWidgets.QInputDialog.getItem(
                    self._widget, 'Edit color scale', 'Scale:', choices, 0, False)
                if not accepted:
                    return False
                index = choices.index(choice)
            scale = scales[index]
            text, accepted = QtWidgets.QInputDialog.getText(
                self._widget, 'Edit color scale', 'Axis label:',
                QtWidgets.QLineEdit.EchoMode.Normal, scale['axis_label'])
            if not accepted:
                return False
            for _, cell in legend_cells(element, self._composition):
                cell.render_state.setdefault('figure_scale_labels', {})[scale['label_key']] = str(text)
            self._redraw_figure()
            self._select_element(element_id)
            return True
        text, accepted = QtWidgets.QInputDialog.getText(
            self._widget,
            f"Edit {self._element_menu_label(element)}",
            f"{self._element_menu_label(element).capitalize()} text:",
            QtWidgets.QLineEdit.EchoMode.Normal,
            element.text,
        )
        if not accepted:
            return False
        element.text = str(text)
        if element.kind == "plot_title":
            element.auto_text = False
        self._redraw_figure()
        self._select_element(element_id)
        self._show_status('')
        return True

    def _snapshot_methods_caption(self, source_cell=None) -> str:
        return PlotTabController._figure_caption_report(self, source_cell).caption_text()

    def _figure_caption_report(self, source_cell=None):
        from dataclasses import replace
        from shared.methods_report import MethodsReport
        from FiguresArea.caption_service import figure_caption_report, panel_references
        sources, warnings = [], []
        cells = self._composition.plot_cells
        selected = [cells[source_cell]] if source_cell in cells else list(cells.values())
        for cell in selected:
            payload = cell.render_state.get("methods_report")
            if not payload and cell.snapshot_path and self._project is not None:
                from DiscoveryArea.snapshot_provenance import SnapshotMethodsService
                try:
                    payload = SnapshotMethodsService().load(self._project, Path(cell.snapshot_path)).to_payload()
                    cell.render_state["methods_report"] = payload
                except (OSError, ValueError) as exc:
                    warnings.append(f"{cell.snapshot_label or 'Plot'}: {exc}")
                    continue
            if not payload:
                if not cell.reserved_only:
                    warnings.append(f"No saved methods are available for {cell.snapshot_label or 'a plot'}.")
                continue
            try:
                sources.append((cell, MethodsReport.from_payload(payload)))
            except (TypeError, ValueError):
                warnings.append(f"Saved methods could not be read for {cell.snapshot_label or 'a plot'}.")
        references = panel_references(cells, letters=self._composition.settings.panel_labels_show)
        if source_cell in references:
            references = {source_cell: references[source_cell]}
        report = figure_caption_report(sources, references=references)
        return replace(report, warnings=tuple(dict.fromkeys([*report.warnings, *warnings])))

    def _edit_caption_element_text(self, element_id: str) -> bool:
        element = self._composition.figure_elements.get(element_id)
        if element is None:
            return False
        dialog = load_ui("FiguresArea", "ui/caption_text_dialog.ui", None)
        if not isinstance(dialog, QtWidgets.QDialog):
            return False
        dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        editor = require_child(dialog, QtWidgets.QTextEdit, "text_caption_editor")
        bold_button = require_child(dialog, QtWidgets.QToolButton, "button_caption_bold")
        italic_button = require_child(dialog, QtWidgets.QToolButton, "button_caption_italic")
        underline_button = require_child(dialog, QtWidgets.QToolButton, "button_caption_underline")
        if element.rich_text:
            editor.setHtml(element.rich_text)
        else:
            editor.setPlainText(element.text)

        def merge_format(text_format: QtGui.QTextCharFormat) -> None:
            cursor = editor.textCursor()
            if not cursor.hasSelection():
                cursor.select(QtGui.QTextCursor.SelectionType.WordUnderCursor)
            cursor.mergeCharFormat(text_format)
            editor.mergeCurrentCharFormat(text_format)

        def set_bold(enabled: bool) -> None:
            text_format = QtGui.QTextCharFormat()
            text_format.setFontWeight(QtGui.QFont.Weight.Bold if enabled else QtGui.QFont.Weight.Normal)
            merge_format(text_format)

        def set_italic(enabled: bool) -> None:
            text_format = QtGui.QTextCharFormat()
            text_format.setFontItalic(enabled)
            merge_format(text_format)

        def set_underline(enabled: bool) -> None:
            text_format = QtGui.QTextCharFormat()
            text_format.setFontUnderline(enabled)
            merge_format(text_format)

        insert_button = require_child(dialog, QtWidgets.QPushButton, "button_insert_snapshot_caption")
        report = self._figure_caption_report(element.source_cell)
        caption = report.caption_text()
        generated_text = caption if element.caption_generated else None
        generated_html = editor.toHtml() if element.caption_generated else None
        notes = require_child(dialog, QtWidgets.QLabel, "label_caption_notes")
        notes.setText("\n".join(report.warnings))
        notes.setVisible(bool(report.warnings))
        insert_button.setEnabled(bool(caption))

        def insert_methods() -> None:
            nonlocal generated_text, generated_html
            editor.setPlainText(caption)
            generated_text = caption
            generated_html = editor.toHtml()

        connections = [(bold_button.toggled, set_bold), (italic_button.toggled, set_italic),
                       (underline_button.toggled, set_underline), (insert_button.clicked, insert_methods)]
        for signal, slot in connections:
            signal.connect(slot)
        try:
            accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        finally:
            for signal, slot in connections:
                signal.disconnect(slot)
        if not accepted:
            return False
        element.text = ' '.join(editor.toPlainText().split())
        element.caption_generated = (generated_text is not None and element.text == generated_text
                                     and editor.toHtml() == generated_html)
        element.rich_text = None if element.caption_generated else editor.toHtml()
        self._redraw_figure()
        self._select_element(element_id)
        self._show_status('')
        return True

    def _remove_figure_element(self, element_id: str) -> bool:
        element = self._composition.figure_elements.pop(element_id, None)
        zone = self._element_widgets.pop(element_id, None)
        if zone is not None:
            self._element_context_menu_targets.pop(zone, None)
            zone.setParent(None)
            zone.deleteLater()
        if element is not None and element.source_cell is not None:
            cell = self._composition.plot_cells.get(element.source_cell)
            if cell is not None and element_id in cell.element_ids:
                cell.element_ids.remove(element_id)
        if self._composition.selected_element_id == element_id:
            self._composition.selected_element_id = None
        self._redraw_figure()
        return element is not None

    def _remove_elements_for_plot_cell(self, cell: tuple[int, int]) -> None:
        plot_cell = self._composition.plot_cells.get(cell)
        if plot_cell is None:
            return
        for element_id in list(plot_cell.element_ids):
            self._remove_figure_element(element_id)

    def _select_element(self, element_id: str) -> None:
        self._composition.selected_element_id = element_id
        element = self._composition.figure_elements.get(element_id)
        if element is not None and self._selection_callback is not None:
            kind = "subplot_caption" if element.kind == "caption" and element.source_cell is not None else element.kind
            self._selection_callback(kind)

    def _select_plot_cell(self, cell: tuple[int, int]) -> None:
        if cell in self._plot_cells and self._selection_callback is not None:
            self._selection_callback("figure")

    def _overlay_rect_from_canvas_rect(self, rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        x, y, width, height = rect
        left, top = self._layout_map.preview_rect_px[:2] if self._layout_map.preview_rect_px else (0, 0)
        x, y = x - left, y - top
        scale = max(float(self._preview_scale), self._minimum_preview_scale)
        return (
            int(round(x * scale)) + self._CONTROL_MARGIN,
            int(round(y * scale)) + self._CONTROL_MARGIN,
            max(int(round(width * scale)), 1),
            max(int(round(height * scale)), 1),
        )

    def _handle_pin_interaction_event(self, widget: QtWidgets.QWidget, event: QtCore.QEvent) -> bool:
        if self._pin_drag is not None:
            return self._handle_pin_drag_event(widget, event)
        if self._preview_pending:
            # Keep preset controls usable, but do not edit pins using geometry
            # from the previous camera/layout while its replacement is pending.
            return False
        if event.type() not in {
            QtCore.QEvent.Type.ContextMenu,
            QtCore.QEvent.Type.MouseMove,
            QtCore.QEvent.Type.MouseButtonPress,
            QtCore.QEvent.Type.MouseButtonRelease,
        }:
            return False
        if isinstance(event, QtGui.QContextMenuEvent):
            overlay_pos = widget.mapTo(self._overlay, event.pos())
            hit = self._pin_hit_at_overlay_pos(overlay_pos)
            if hit is None:
                return False
            self._show_pin_context_menu(widget, event, hit[0], hit[1])
            return True
        if not isinstance(event, QtGui.QMouseEvent):
            return False
        overlay_pos = widget.mapTo(self._overlay, event.position().toPoint())
        hit = self._pin_hit_at_overlay_pos(overlay_pos)
        if event.type() == QtCore.QEvent.Type.MouseMove:
            widget.setCursor(QtCore.Qt.CursorShape.SizeAllCursor if hit is not None else QtCore.Qt.CursorShape.ArrowCursor)
            self._set_pin_hover_rect(hit[2] if hit is not None else None)
            return False
        if event.type() == QtCore.QEvent.Type.MouseButtonPress and event.button() == QtCore.Qt.MouseButton.LeftButton and hit is not None:
            if self._selection_callback is not None:
                self._selection_callback("pin")
            self._start_pin_drag(hit[0], hit[1], hit[2], overlay_pos)
            return True
        return False

    def _handle_pin_drag_event(self, widget: QtWidgets.QWidget, event: QtCore.QEvent) -> bool:
        if self._pin_drag is None:
            return False
        if event.type() not in {QtCore.QEvent.Type.MouseMove, QtCore.QEvent.Type.MouseButtonRelease}:
            return False
        if not isinstance(event, QtGui.QMouseEvent):
            return False
        overlay_pos = widget.mapTo(self._overlay, event.position().toPoint())
        delta = overlay_pos - self._pin_drag.start_overlay_pos
        if self._pin_drag_frame is not None:
            self._pin_drag_frame.setGeometry(self._pin_drag.start_rect.translated(delta))
            self._pin_drag_frame.raise_()
        if event.type() == QtCore.QEvent.Type.MouseButtonRelease and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._finish_pin_drag(delta)
        return True

    def _pin_hit_at_overlay_pos(self, overlay_pos: QtCore.QPoint) -> tuple[tuple[int, int], str, QtCore.QRect] | None:
        for cell, annotations in sorted(self._layout_map.pin_rects_px.items(), reverse=True):
            for annotation_id, rect in reversed(list(annotations.items())):
                overlay_rect = QtCore.QRect(*self._overlay_rect_from_canvas_rect(rect))
                if overlay_rect.contains(overlay_pos):
                    return cell, annotation_id, overlay_rect
        return None

    def _set_pin_hover_rect(self, rect: QtCore.QRect | None) -> None:
        if rect is None:
            if self._pin_hover_frame is not None:
                self._pin_hover_frame.hide()
            return
        if self._pin_hover_frame is None:
            frame = QtWidgets.QFrame(self._overlay)
            frame.setObjectName("pin_hover_rect")
            frame.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            frame.setStyleSheet("background: rgba(47, 111, 237, 18); border: 1px solid palette(highlight);")
            self._pin_hover_frame = frame
        self._pin_hover_frame.setGeometry(rect)
        self._pin_hover_frame.show()
        self._pin_hover_frame.raise_()

    def _start_pin_drag(
        self,
        cell: tuple[int, int],
        annotation_id: str,
        rect: QtCore.QRect,
        overlay_pos: QtCore.QPoint,
    ) -> None:
        geometry = self._layout_map.pin_geometries.get(cell, {}).get(annotation_id)
        if geometry is None:
            return
        mouse_data = self._overlay_pos_to_data(cell, overlay_pos, geometry.xlim, geometry.ylim)
        if mouse_data is None:
            return
        self._pin_drag = _PinDragState(
            cell=cell,
            annotation_id=annotation_id,
            start_overlay_pos=QtCore.QPoint(overlay_pos),
            start_rect=QtCore.QRect(rect),
            start_mouse_data=mouse_data,
            start_box_anchor_data=geometry.box_anchor_data,
            point_data=geometry.point_data,
        )
        self._set_pin_hover_rect(None)
        frame = QtWidgets.QFrame(self._overlay)
        frame.setObjectName("pin_drag_preview_rect")
        frame.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        frame.setStyleSheet("background: rgba(47, 111, 237, 24); border: 1px dashed palette(highlight);")
        frame.setGeometry(rect)
        frame.show()
        frame.raise_()
        self._pin_drag_frame = frame
        self._overlay.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        self._overlay.grabMouse()

    def _finish_pin_drag(self, overlay_delta: QtCore.QPoint) -> None:
        drag = self._pin_drag
        if drag is None:
            return
        try:
            release_overlay_pos = drag.start_overlay_pos + overlay_delta
            geometry = self._layout_map.pin_geometries.get(drag.cell, {}).get(drag.annotation_id)
            if geometry is None:
                return
            release_data = self._overlay_pos_to_data(drag.cell, release_overlay_pos, geometry.xlim, geometry.ylim)
            if release_data is None:
                return
            box_anchor = (
                float(drag.start_box_anchor_data[0]) + (float(release_data[0]) - float(drag.start_mouse_data[0])),
                float(drag.start_box_anchor_data[1]) + (float(release_data[1]) - float(drag.start_mouse_data[1])),
            )
            if self._set_pin_box_anchor(drag.cell, drag.annotation_id, box_anchor, point_data=drag.point_data):
                plot_cell = self._composition.plot_cells.get(drag.cell)
                pinboard = (
                    self._safe_dict(plot_cell.render_state.get("pinboard"))
                    if plot_cell is not None
                    else {}
                )
                annotation = next(
                    (
                        item
                        for item in pinboard.get("annotations", [])
                        if isinstance(item, dict)
                        and str(item.get("annotation_id") or "")
                        == drag.annotation_id
                    ),
                    {},
                )
                self._redraw_figure()
                self._show_status('')
                self._notify_plot_edit(
                    {
                        "kind": "pin",
                        "annotation_id": drag.annotation_id,
                        "values": {
                            "box_anchor": list(annotation.get("box_anchor", [])),
                            "screen_offset": list(annotation.get("screen_offset", [])),
                        },
                    }
                )
        finally:
            if self._pin_drag_frame is not None:
                self._pin_drag_frame.setParent(None)
                self._pin_drag_frame.deleteLater()
                self._pin_drag_frame = None
            self._pin_drag = None
            self._overlay.releaseMouse()
            self._overlay.unsetCursor()

    def _notify_plot_edit(self, edit: dict[str, Any]) -> None:
        if self._plot_edit_callback is not None:
            self._plot_edit_callback(copy.deepcopy(edit))

    def _overlay_pos_to_data(
        self,
        cell: tuple[int, int],
        overlay_pos: QtCore.QPoint,
        xlim: tuple[float, float],
        ylim: tuple[float, float],
    ) -> tuple[float, float] | None:
        plot_rect = self._layout_map.plot_rects_px.get(cell)
        if plot_rect is None:
            return None
        scale = max(float(self._preview_scale), self._minimum_preview_scale)
        left, top = self._layout_map.preview_rect_px[:2] if self._layout_map.preview_rect_px else (0, 0)
        canvas_x = (float(overlay_pos.x()) - self._CONTROL_MARGIN) / scale + left
        canvas_y = (float(overlay_pos.y()) - self._CONTROL_MARGIN) / scale + top
        plot_x, plot_y, plot_width, plot_height = plot_rect
        if plot_width <= 0 or plot_height <= 0:
            return None
        x_fraction = (canvas_x - float(plot_x)) / float(plot_width)
        y_fraction = (canvas_y - float(plot_y)) / float(plot_height)
        data_x = float(xlim[0]) + (x_fraction * (float(xlim[1]) - float(xlim[0])))
        data_y = float(ylim[1]) - (y_fraction * (float(ylim[1]) - float(ylim[0])))
        if not all(math.isfinite(value) for value in (data_x, data_y)):
            return None
        return data_x, data_y

    def _set_pin_box_anchor(
        self,
        cell: tuple[int, int],
        annotation_id: str,
        box_anchor: tuple[float, float],
        *,
        point_data: tuple[float, float],
    ) -> bool:
        plot_cell = self._composition.plot_cells.get(cell)
        if plot_cell is None:
            return False
        pinboard = self._safe_dict(plot_cell.render_state.get("pinboard"))
        annotations = pinboard.get("annotations")
        if not isinstance(annotations, list):
            return False
        for annotation in annotations:
            if not isinstance(annotation, dict):
                continue
            if str(annotation.get("annotation_id") or "") != annotation_id:
                continue
            annotation["box_anchor"] = [float(box_anchor[0]), float(box_anchor[1])]
            annotation["screen_offset"] = self._screen_offset_for_box_anchor(cell, point_data, box_anchor)
            return True
        return False

    def _screen_offset_for_box_anchor(
        self,
        cell: tuple[int, int],
        point_data: tuple[float, float],
        box_anchor: tuple[float, float],
    ) -> list[float]:
        point_canvas = self._data_to_canvas_pos(cell, point_data)
        box_canvas = self._data_to_canvas_pos(cell, box_anchor)
        if point_canvas is None or box_canvas is None:
            return [0.0, 0.0]
        return [float(box_canvas[0] - point_canvas[0]), float(box_canvas[1] - point_canvas[1])]

    def _data_to_canvas_pos(self, cell: tuple[int, int], point: tuple[float, float]) -> tuple[float, float] | None:
        geometry = next(iter(self._layout_map.pin_geometries.get(cell, {}).values()), None)
        xlim = geometry.xlim if geometry is not None else None
        ylim = geometry.ylim if geometry is not None else None
        plot_rect = self._layout_map.plot_rects_px.get(cell)
        if xlim is None or ylim is None or plot_rect is None:
            return None
        plot_x, plot_y, plot_width, plot_height = plot_rect
        x_span = float(xlim[1]) - float(xlim[0])
        y_span = float(ylim[1]) - float(ylim[0])
        if abs(x_span) <= 1e-12 or abs(y_span) <= 1e-12:
            return None
        x_fraction = (float(point[0]) - float(xlim[0])) / x_span
        y_fraction = (float(ylim[1]) - float(point[1])) / y_span
        return float(plot_x) + (x_fraction * float(plot_width)), float(plot_y) + (y_fraction * float(plot_height))

    @staticmethod
    def _element_can_edit_text(element: FigureElement) -> bool:
        return element.kind in {"main_title", "plot_title", "caption"} or (
            element.kind == "legend" and element.legend_type == "scale")

    @staticmethod
    def _element_menu_label(element: FigureElement) -> str:
        labels = {
            "main_title": "title",
            "plot_title": "plot subtitle",
            "legend": "legend",
            "caption": "caption",
        }
        return labels[element.kind]

    @staticmethod
    def _default_element_text(kind: str) -> str:
        return {
            "main_title": "Main title",
            "plot_title": "Plot subtitle",
            "legend": "Legend",
            "caption": "Caption",
        }[kind]

    def _snapshot_path_from_mime(self, mime: QtCore.QMimeData) -> Path | None:
        for url in mime.urls():
            if url.isLocalFile():
                candidate = Path(url.toLocalFile())
                if candidate.suffix.lower() == ".json":
                    return candidate
        text = mime.text().strip()
        if text:
            candidate = Path(text)
            if candidate.suffix.lower() == ".json":
                return candidate
        return self._snapshot_path_from_item_model_data(mime)

    @staticmethod
    def _snapshot_path_from_item_model_data(mime: QtCore.QMimeData) -> Path | None:
        payload = mime.data("application/x-qabstractitemmodeldatalist")
        if payload.isEmpty():
            return None
        stream = QtCore.QDataStream(payload, QtCore.QIODevice.OpenModeFlag.ReadOnly)
        while not stream.atEnd():
            stream.readInt32()
            stream.readInt32()
            values = stream.readQVariant()
            if not isinstance(values, dict):
                continue
            raw = values.get(int(QtCore.Qt.ItemDataRole.UserRole))
            if not raw or str(raw) == "empty":
                continue
            candidate = Path(str(raw))
            if candidate.suffix.lower() == ".json":
                return candidate
        return None

    def _apply_original_projection(self, cell):
        return self._queue_projection_change(cell)

    @staticmethod
    def _reanchor_plot_pins(plot_cell):
        reanchor_pins(plot_cell)

    @staticmethod
    def _safe_dict(value: object) -> dict[str, Any]:
        return dict(value) if isinstance(value, dict) else {}

    def _show_status(self, message: str) -> None:
        if self._status_callback is not None:
            self._status_callback(message)
