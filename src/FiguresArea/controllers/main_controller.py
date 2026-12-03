from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtWidgets

from shared.qt import name_dialog

from FiguresArea.controllers.figure_settings_panel_controller import FigureSettingsPanelController
from FiguresArea.controllers.preview_memory import PreviewMemoryBudget
from FiguresArea.controllers.saved_tabs_controller import SavedFigureTabsController
from FiguresArea.cache_budget import FigureCacheBudgets
from FiguresArea.controllers.snapshot_sources_panel_controller import SnapshotSourcesPanelController
from FiguresArea.repository import FigureTabsRepository
from FiguresArea.composition_service import snapshot_composition
from FiguresArea.work_service import FigureWorkService
from DiscoveryArea.presets_repository import PresetRepository
from shared.qt.icons import apply_icon_color
from shared.qt.ui_loader import load_ui
from shared.qt.project_save_state import ProjectSaveState
from shared.qt.widgets import add_widget_to_container, connect_placeholder_buttons, delete_removed_widgets, require_child

if TYPE_CHECKING:
    from FiguresArea.controllers.plot_tab_controller import PlotTabController
    from FiguresArea.controllers.snapshot_animation_tab_controller import AnimationTabController
    from project.domain import Project
    from shared.qt.activity import ActivityManager
    from shared.qt.panel_controller import UiPanelController


class FiguresAreaController:
    """UI binder for the figures area."""

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        status_callback: Callable[[str], None] | None = None,
        activity_manager: ActivityManager | None = None,
    ) -> None:
        self._widget = load_ui("FiguresArea", "ui/figures_area.ui", parent)
        self.save_state = ProjectSaveState(self._widget)
        self._project: Project | None = None
        self._status_callback = status_callback
        self._activity_manager = activity_manager
        self._panels: list[UiPanelController] = []
        self._figure_settings_panel: FigureSettingsPanelController | None = None
        self._plot_tabs: dict[
            QtWidgets.QWidget, PlotTabController | AnimationTabController
        ] = {}
        self._restoring_project_state = False
        self._restored_project_root: Path | None = None
        self._work_service: FigureWorkService | None = None
        self._retired_services: dict[Path, FigureWorkService] = {}
        self._preview_memory = PreviewMemoryBudget()
        self._cache_budgets = FigureCacheBudgets()
        self._save_future = None
        self._save_revision = 0
        self._submitted_save_revision = 0
        self._load_future = None
        self._pending_slicer_animations = []
        self._disposed = False
        self._state_save_timer = QtCore.QTimer(self._widget)
        self._state_save_timer.setSingleShot(True)
        self._state_save_timer.setInterval(250)
        self._state_save_timer.timeout.connect(lambda: self._save_project_tab_state(wait=False))
        self._save_poll_timer = QtCore.QTimer(self._widget)
        self._save_poll_timer.setInterval(100)
        self._save_poll_timer.timeout.connect(self._check_save_result)
        self._load_poll_timer = QtCore.QTimer(self._widget)
        self._load_poll_timer.setInterval(50)
        self._load_poll_timer.timeout.connect(self._check_load_result)
        self._saved_tabs = SavedFigureTabsController(
            require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures"),
            self._build_saved_tab, self._show_status,
        )
        self._load_panels()
        connect_placeholder_buttons(self._widget, self._placeholder_action)
        self._configure_figure_tabs()
        self._configure_plot_option_buttons()

    @property
    def widget(self) -> QtWidgets.QWidget:
        return self._widget

    def set_project(self, project: Project | None) -> None:
        if self._activity_manager is not None:
            with self._activity_manager.busy("Refreshing figures…"):
                self._set_project(project)
            return
        self._set_project(project)

    def _set_project(self, project: Project | None) -> None:
        incoming_root = project.root if project is not None else None
        previous_root = self._project.root if self._project is not None else None
        if self._project is not None and self._project.root != incoming_root:
            self.flush_pending_saves()
        project_changed = self._project is None or self._project.root != incoming_root
        self._project = project
        if project_changed:
            self.save_state.clear()
            self._state_save_timer.stop()
            self._pending_slicer_animations.clear()
            # The retiring service owns its final write. A new project's
            # autosave must never cancel that queued write.
            self._save_future = None
            self._save_poll_timer.stop()
            self._load_poll_timer.stop()
            if self._load_future is not None:
                self._load_future.cancel()
                self._load_future = None
            self._clear_figure_tabs()
            if self._work_service is not None:
                self._work_service.shutdown(wait=False)
                self._retired_services[previous_root] = self._work_service
            self._retired_services = {
                root: service for root, service in self._retired_services.items() if not service.retired
            }
            self._cache_budgets.clear()
            self._work_service = FigureWorkService(
                project.paths.state, cleanup_on_close=True,
                predecessor=self._retired_services.get(incoming_root),
            ) if project is not None else None
            self._restored_project_root = None
        for plot_tab in self._plot_tabs.values():
            plot_tab.set_project(project)
        for panel in self._panels:
            panel.set_project(project)
        self._refresh_figure_settings_preset_menu()
        label = self._widget.findChild(QtWidgets.QLabel, "label_project_status")
        if label is not None:
            label.setText(project.name if project is not None else "No project loaded")

    def storage_completion_waiter(self):
        """Capture retired writers for a storage worker after closing the project."""
        services = tuple(self._retired_services.values())
        def wait():
            for service in services:
                service.shutdown(wait=True)
        return wait

    def shutdown(self) -> None:
        if self._disposed:
            return
        self.flush_pending_saves()
        self._disposed = True
        self._saved_tabs.clear()
        self._save_poll_timer.stop()
        self._load_poll_timer.stop()
        for plot in self._plot_tabs.values():
            shutdown = getattr(plot, "shutdown", None)
            if callable(shutdown):
                shutdown()
        for panel in self._panels:
            panel.shutdown()
        if self._work_service is not None:
            self._work_service.shutdown(wait=False)
        self._cache_budgets.clear()

    def activate(self) -> None:
        self._ensure_project_state_loaded()
        self._sync_settings_panel_with_current_tab()

    def set_snapshots_changed_callback(self, callback) -> None:
        for panel in self._panels:
            if isinstance(panel, SnapshotSourcesPanelController):
                panel.set_snapshots_changed_callback(callback)

    def refresh_snapshots(self) -> None:
        activity = (
            self._activity_manager.busy("Refreshing snapshots…")
            if self._activity_manager is not None
            else None
        )
        try:
            for panel in self._panels:
                if isinstance(panel, SnapshotSourcesPanelController):
                    panel.refresh_snapshots(show_activity=False)
        finally:
            if activity is not None:
                activity.finish()

    def set_open_settings_callback(self, callback: Callable[[str], None]) -> None:
        for panel in self._panels:
            panel.set_open_settings_callback(callback)

    def _load_panels(self) -> None:
        panel_specs = [
            ("panel_snapshots_host", SnapshotSourcesPanelController),
            ("panel_figure_settings_host", FigureSettingsPanelController),
        ]
        for container_name, controller_type in panel_specs:
            container = require_child(self._widget, QtWidgets.QWidget, container_name)
            panel = controller_type(
                parent=self._widget,
                status_callback=self._show_status,
                activity_manager=self._activity_manager,
            )
            add_widget_to_container(container, panel.widget)
            self._panels.append(panel)
            if isinstance(panel, FigureSettingsPanelController):
                self._figure_settings_panel = panel
                panel.set_save_preset_callback(self._save_figure_settings_preset)
                panel.set_load_preset_callback(self._load_figure_settings_preset_by_label)

    def _placeholder_action(self, label: str) -> None:
        self._show_status(f"Figures action '{label}' is not implemented yet.")

    def _configure_figure_tabs(self) -> None:
        tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
        tabs.setTabsClosable(True)
        tabs.tabCloseRequested.connect(self._delete_figure_tab)
        tabs.tabBarDoubleClicked.connect(self._rename_figure_tab)
        tabs.tabBar().setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        tabs.tabBar().customContextMenuRequested.connect(self._show_figure_tab_menu)
        tabs.currentChanged.connect(lambda _index: self._sync_settings_panel_with_current_tab())
        tabs.currentChanged.connect(lambda _index: self._schedule_project_tab_state_save())
        self._hide_add_tab_close_button(tabs)

    def _configure_plot_option_buttons(self) -> None:
        specs = [
            ("button_create_journal_plot", "journal", "journal", "Journal / publication"),
            (
                "button_create_presentation_plot",
                "presentation",
                "presentation",
                "Web / presentation",
            ),
            (
                "button_create_animation_plot",
                "animation",
                "animation",
                "Animation",
            ),
        ]
        for button_name, icon_name, figure_kind, title_prefix in specs:
            button = require_child(self._widget, QtWidgets.QToolButton, button_name)
            try:
                button.clicked.disconnect()
            except RuntimeError:
                pass
            button.setProperty("iconName", icon_name)
            button.setIconSize(QtCore.QSize(64, 64))
            button.setStyleSheet("QToolButton { text-align: center; padding: 8px; }")
            button.clicked.connect(
                lambda _checked=False, kind=figure_kind, prefix=title_prefix: self._create_figure_tab(kind, prefix)
            )
        apply_icon_color(self._widget)

    def create_slicer_animation(self, snapshot_path, preset_path, payload, values) -> None:
        if self._project is None or self._disposed:
            return
        self._pending_slicer_animations.append((snapshot_path, preset_path, payload, values))
        self._ensure_project_state_loaded()
        self._create_pending_slicer_animations()

    def _create_pending_slicer_animations(self) -> None:
        if (self._project is None or self._disposed or self._load_future is not None
                or self._restored_project_root != self._project.root):
            return
        pending, self._pending_slicer_animations = self._pending_slicer_animations, []
        for snapshot_path, preset_path, payload, values in pending:
            from FiguresArea.animation_service import AnimationSequenceService

            try:
                frames = AnimationSequenceService.build_slicer_frames(
                    preset_path=str(preset_path), preset_label=snapshot_path.stem,
                    preset_payload=payload, available_values=values,
                )
                if not frames:
                    raise ValueError("The Slicer generated no animation frames.")
            except ValueError as exc:
                self._show_status(f"Could not create animation: {exc}")
                continue
            tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
            title = f"Animation {self._next_figure_number(tabs)}"
            animation = self._add_figure_tab("animation", title)
            animation.set_slicer_frames(
                frames, snapshot_path, interval_ms=round(float(payload.get("auto_roll_seconds", 0.3)) * 1000)
            )

    def _create_figure_tab(self, figure_kind: str, title_prefix: str) -> None:
        self._ensure_project_state_loaded()
        if self._load_future is not None:
            self._show_status("Saved figures are still loading…")
            return
        if self._project is not None and self._restored_project_root != self._project.root:
            return
        tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
        title = f"{title_prefix} {self._next_figure_number(tabs)}"
        self._add_figure_tab(figure_kind, title)
        self._show_status(f"Created {title}.")

    def _build_figure_tab(self, figure_kind, title, settings=None, composition=None,
                         *, parent=None, defer_render=False):
        from FiguresArea.controllers.plot_tab_controller import PlotTabController
        from FiguresArea.controllers.snapshot_animation_tab_controller import AnimationTabController

        normalized_kind = "animation" if figure_kind == "snapshot_animation" else figure_kind
        controller_type = (
            AnimationTabController
            if normalized_kind == "animation"
            else PlotTabController
        )
        controller_kwargs = {
            "project": self._project,
            "project_root": self._project.root if self._project is not None else None,
            "parent": parent,
            "status_callback": self._show_status,
            "selection_callback": self._show_figure_settings_for_selection,
            "state_changed_callback": self._schedule_project_tab_state_save,
            "activity_manager": self._activity_manager,
            "work_service": self._work_service,
            "preview_memory": self._preview_memory,
            "cache_budgets": self._cache_budgets,
            "defer_render": defer_render,
        }
        if controller_type is PlotTabController:
            controller_kwargs["figure_kind"] = normalized_kind
        plot = controller_type(**controller_kwargs)
        try:
            restored_composition = None
            if isinstance(plot, PlotTabController):
                restored_composition = FigureTabsRepository.composition_from_payload(
                    composition, settings=FigureTabsRepository.settings_from_payload(settings, figure_kind=normalized_kind),
                )
            if restored_composition is not None:
                plot.apply_figure_composition(restored_composition)
            elif settings is not None:
                plot.apply_figure_settings(
                    FigureTabsRepository.settings_from_payload(
                        settings, figure_kind=normalized_kind
                    )
                )
            if isinstance(plot, AnimationTabController) and isinstance(settings, dict):
                animation_payload = settings.get("animation", settings.get("snapshot_animation"))
                if isinstance(animation_payload, dict):
                    plot.apply_animation_state_payload(animation_payload)

        except Exception:
            plot.shutdown()
            plot.widget.deleteLater()
            raise
        page = plot.widget
        plot.setParent(page)
        page.setObjectName(f"page_figure_{normalized_kind}_{len(self._plot_tabs) + 1}")
        page.setProperty("figureKind", normalized_kind)
        page.setProperty("figureTitle", title)

        return plot

    def _add_figure_tab(self, figure_kind, title, settings=None, composition=None):
        tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
        add_page = require_child(self._widget, QtWidgets.QWidget, "page_add_figure")
        add_index = tabs.indexOf(add_page)
        plot = self._build_figure_tab(figure_kind, title, settings, composition, parent=tabs)
        self._plot_tabs[plot.widget] = plot
        index = tabs.insertTab(add_index, plot.widget, title)
        tabs.setCurrentIndex(index)
        self._hide_add_tab_close_button(tabs)
        self._sync_settings_panel_with_current_tab()
        self._save_project_tab_state(wait=False)
        return plot

    def _build_saved_tab(self, page, record):
        plot = None
        self._restoring_project_state = True
        try:
            try:
                plot = self._build_figure_tab(
                    record["kind"], str(page.property("figureTitle")),
                    record["settings"], record.get("composition"), parent=page, defer_render=True,
                )
            finally:
                self._restoring_project_state = False
            add_widget_to_container(page, plot.widget)
            self._plot_tabs[page] = plot
            self._sync_settings_panel_with_current_tab()
            require_child(page, QtWidgets.QWidget, "panel_figure_loading").hide()
        except Exception:
            self._plot_tabs.pop(page, None)
            if plot is not None:
                self._figure_settings_panel.set_active_plot_tab(None)
                plot.shutdown()
                plot.widget.hide()
                plot.widget.deleteLater()
            raise

    def _is_figure_page(self, page):
        return page in self._plot_tabs or page in self._saved_tabs.records

    def _show_figure_tab_menu(self, position: QtCore.QPoint) -> None:
        tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
        tab_bar = tabs.tabBar()
        page = tabs.widget(tab_bar.tabAt(position))
        if not self._is_figure_page(page):
            return
        menu = QtWidgets.QMenu()
        rename_action = menu.addAction("Rename…")
        chosen = menu.exec(tab_bar.mapToGlobal(position))
        if chosen is rename_action and not self._disposed and self._is_figure_page(page):
            self._rename_figure_tab(tabs.indexOf(page))

    def _rename_figure_tab(self, index: int) -> None:
        tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
        page = tabs.widget(index)
        if self._disposed or not self._is_figure_page(page):
            return
        title, accepted = name_dialog.prompt_name(
            "Rename Figure",
            text=tabs.tabText(index),
            accept_text="Rename",
            existing_names=[
                tabs.tabText(i) for i in range(tabs.count())
                if tabs.widget(i) is not page and self._is_figure_page(tabs.widget(i))
            ],
        )
        if not accepted:
            return
        if self._disposed or not self._is_figure_page(page):
            return
        title = title.strip()
        if not title:
            self._show_status('Enter a figure name.')
            return
        index = tabs.indexOf(page)
        if title == tabs.tabText(index):
            return
        tabs.setTabText(index, title)
        page.setProperty("figureTitle", title)
        plot = self._plot_tabs.get(page)
        if plot is not None:
            plot.widget.setProperty("figureTitle", title)
        self._hide_add_tab_close_button(tabs)
        self._save_project_tab_state(wait=False)

    def _confirm_delete_figure(self, title: str) -> bool:
        dialog = QtWidgets.QMessageBox()
        dialog.setWindowTitle("Delete Figure")
        dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        dialog.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        dialog.setText(f'Delete “{title}” from this project?')
        dialog.setInformativeText(
            "This permanently deletes the figure and its saved settings. This cannot be undone.\n\n"
            "Source snapshots, project data and exported files will be kept."
        )
        delete_button = dialog.addButton("Delete Figure", QtWidgets.QMessageBox.ButtonRole.DestructiveRole)
        cancel_button = dialog.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(cancel_button)
        dialog.setEscapeButton(cancel_button)
        dialog.exec()
        return dialog.clickedButton() is delete_button

    def _delete_figure_tab(self, index: int) -> None:
        tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
        if index < 0 or index >= tabs.count():
            return
        page = tabs.widget(index)
        if page is None or page.objectName() == "page_add_figure":
            self._hide_add_tab_close_button(tabs)
            return
        if not self._confirm_delete_figure(tabs.tabText(index)):
            return
        # The modal event loop may have processed a project change or shutdown.
        if self._disposed or not self._is_figure_page(page):
            return
        index = tabs.indexOf(page)
        self._remove_tab_page(tabs, index, page)
        self._saved_tabs.discard(page)
        plot = self._plot_tabs.pop(page, None)
        shutdown = getattr(plot, "shutdown", None)
        if callable(shutdown):
            shutdown()
        delete_removed_widgets(tabs, [page])
        self._hide_add_tab_close_button(tabs)
        self._sync_settings_panel_with_current_tab()
        self._save_project_tab_state(wait=False)

    @staticmethod
    def _remove_tab_page(tabs: QtWidgets.QTabWidget, index: int, page: QtWidgets.QWidget) -> None:
        bar = tabs.tabBar()
        buttons = [bar.tabButton(index, side) for side in QtWidgets.QTabBar.ButtonPosition]
        tabs.removeTab(index)
        # The bar schedules its close buttons for deletion. Move their PySide
        # ownership to the retiring page before those deferred deletes run.
        for button in buttons:
            if button is not None:
                button.setParent(page)

    def _clear_figure_tabs(self) -> None:
        tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
        pages = list(dict.fromkeys([*self._plot_tabs, *self._saved_tabs.records]))
        self._saved_tabs.clear()
        for page in pages:
            plot = self._plot_tabs.get(page)
            shutdown = getattr(plot, "shutdown", None)
            if callable(shutdown):
                shutdown()
            index = tabs.indexOf(page)
            if index >= 0:
                self._remove_tab_page(tabs, index, page)
        self._plot_tabs.clear()
        delete_removed_widgets(tabs, pages)
        self._hide_add_tab_close_button(tabs)

    def _save_project_tab_state(self, *, wait: bool = True) -> None:
        self._state_save_timer.stop()
        if (
            self._disposed or self._project is None
            or self._restoring_project_state
            or self._restored_project_root != self._project.root
        ):
            return
        self._save_revision += 1
        self.save_state.begin("Figures")
        try:
            tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
            payload: list[dict[str, object]] = []
            current_index: int | None = None
            for index in range(tabs.count()):
                page = tabs.widget(index)
                if not self._is_figure_page(page):
                    continue
                if page is tabs.currentWidget():
                    current_index = len(payload)
                record = self._figure_tab_record(tabs, index)
                if record is not None:
                    payload.append(record)
            if self._save_future is not None:
                self._save_future.cancel()
            self._save_future = self._work_service.save(payload, current_index)
            self._submitted_save_revision = self._save_revision
            if wait:
                self._save_future.result()
                self._save_future = None
                self.save_state.saved("Figures")
            else:
                self._save_poll_timer.start()
        except Exception as error:
            self.save_state.failed("Figures", error)
            self._show_status('Could not save figure tabs.')

    def _check_save_result(self) -> None:
        if self._save_future is None:
            self._save_poll_timer.stop()
        elif self._save_future.done():
            future, self._save_future = self._save_future, None
            self._save_poll_timer.stop()
            try:
                future.result()
            except Exception as error:
                self.save_state.failed("Figures", error)
                self._show_status(f"Failed to save figure tabs: {error}")
            else:
                if self._submitted_save_revision == self._save_revision:
                    self.save_state.saved("Figures")

    def flush_pending_saves(self) -> None:
        self._check_save_result()
        if self._state_save_timer.isActive() or (
            self.save_state.pending and self._save_future is None
        ):
            self._save_project_tab_state(wait=False)

    def discard_pending_saves(self) -> None:
        self.stop_pending_autosaves()
        self._save_poll_timer.stop()
        if self._save_future is not None:
            self._save_future.cancel()
            self._save_future = None
        self.save_state.clear()

    def stop_pending_autosaves(self) -> None:
        self._state_save_timer.stop()

    def _figure_tab_record(
        self, tabs: QtWidgets.QTabWidget, index: int
    ) -> dict[str, object] | None:
        page = tabs.widget(index)
        plot = self._plot_tabs.get(page)
        if plot is None:
            record = self._saved_tabs.records.get(page)
            return {**record, "title": tabs.tabText(index)} if record is not None else None
        from FiguresArea.controllers.plot_tab_controller import PlotTabController
        from FiguresArea.controllers.snapshot_animation_tab_controller import AnimationTabController

        settings = FigureTabsRepository.settings_payload(plot.figure_settings())
        if isinstance(plot, AnimationTabController):
            settings["animation"] = plot.animation_state_payload()
        record: dict[str, object] = {
            "kind": str(page.property("figureKind")),
            "title": tabs.tabText(index),
            "settings": settings,
        }
        if isinstance(plot, PlotTabController):
            record["composition"] = snapshot_composition(plot.figure_composition())
        return record

    def _schedule_project_tab_state_save(self) -> None:
        if (
            self._project is None
            or self._restoring_project_state
            or self._restored_project_root != self._project.root
        ):
            return
        self._save_revision += 1
        self.save_state.begin("Figures")
        self._state_save_timer.start()

    def _ensure_project_state_loaded(self) -> None:
        if self._project is None or self._restored_project_root == self._project.root or self._load_future is not None:
            return
        self._clear_figure_tabs()
        manifest = self._project.paths.state / "figures_area_state.json"
        try:
            size = manifest.stat().st_size
        except FileNotFoundError:
            size = 0
        except OSError as error:
            self._show_status(f"Failed to load saved figures: {error}")
            return
        if size > 128 * 1024 or self._project.root in self._retired_services:
            self._load_future = self._work_service.load()
            self._load_poll_timer.start()
            self._show_status("Loading saved figures…")
            return
        if self._restore_project_tab_state():
            self._restored_project_root = self._project.root
            # Restoration normalizes legacy records, including unopened tabs.
            self.save_state.begin("Figures")

    def _check_load_result(self) -> None:
        if self._load_future is None or not self._load_future.done():
            return
        future, self._load_future = self._load_future, None
        self._load_poll_timer.stop()
        try:
            loaded = future.result()
        except Exception as error:
            self._show_status(f"Failed to load saved figures: {error}")
            return
        if not self._disposed and self._project is not None:
            if self._restore_project_tab_state(loaded):
                self._restored_project_root = self._project.root
                self.save_state.begin("Figures")
                self._create_pending_slicer_animations()

    def _restore_project_tab_state(self, loaded=None) -> bool:
        if self._project is None:
            return False
        try:
            records, current_index = loaded if loaded is not None else FigureTabsRepository(self._project.paths.state).load()
        except (OSError, ValueError) as error:
            self._show_status(f"Failed to restore figure tabs: {error}")
            return False
        self._restoring_project_state = True
        try:
            pages = [self._saved_tabs.add(record, self._work_service) for record in records]
            tabs = require_child(self._widget, QtWidgets.QTabWidget, "tabs_figures")
            if pages:
                selected = current_index if current_index is not None and 0 <= current_index < len(pages) else len(pages) - 1
                tabs.setCurrentWidget(pages[selected])
            self._hide_add_tab_close_button(tabs)
        finally:
            self._restoring_project_state = False
        self._sync_settings_panel_with_current_tab()
        return True

    @staticmethod
    def _hide_add_tab_close_button(tabs: QtWidgets.QTabWidget) -> None:
        tab_bar = tabs.tabBar()
        for index in range(tabs.count()):
            for side in (QtWidgets.QTabBar.ButtonPosition.LeftSide, QtWidgets.QTabBar.ButtonPosition.RightSide):
                if tabs.widget(index).objectName() == "page_add_figure":
                    tab_bar.setTabButton(index, side, None)
                else:
                    button = tab_bar.tabButton(index, side)
                    if button is not None:
                        button.setToolTip("Delete this figure")
                        button.setAccessibleName(f"Delete Figure: {tabs.tabText(index)}")

    def _next_figure_number(self, tabs: QtWidgets.QTabWidget) -> int:
        count = 0
        for index in range(tabs.count()):
            if tabs.widget(index).objectName() != "page_add_figure":
                count += 1
        number = count + 1
        while any(tabs.tabText(index).endswith(f" {number}") for index in range(tabs.count())):
            number += 1
        return number

    def _show_status(self, message: str) -> None:
        if self._status_callback is not None:
            self._status_callback(message)

    def _show_figure_settings_for_selection(self, selection_kind: str) -> None:
        if self._figure_settings_panel is not None:
            self._figure_settings_panel.show_page_for_selection(selection_kind)

    def _sync_settings_panel_with_current_tab(self) -> None:
        if self._figure_settings_panel is None:
            return
        tabs = self._widget.findChild(QtWidgets.QTabWidget, "tabs_figures")
        page = tabs.currentWidget() if tabs is not None else None
        plot_tab = self._plot_tabs.get(page) if page is not None else None
        if not self._restoring_project_state:
            self._saved_tabs.select(page if plot_tab is None else None)
            for candidate in self._plot_tabs.values():
                method = getattr(candidate, "activate" if candidate is plot_tab else "deactivate", None)
                if callable(method):
                    method()
        figure_kind = str(page.property("figureKind") or "") if page is not None else ""
        if figure_kind in {"animation", "journal", "presentation"}:
            self._figure_settings_panel.set_active_plot_tab(plot_tab)
        else:
            self._figure_settings_panel.set_active_plot_tab(None)
        self._refresh_figure_settings_preset_menu()

    def _refresh_figure_settings_preset_menu(self) -> None:
        if self._figure_settings_panel is None:
            return
        self._figure_settings_panel.set_recent_preset_labels(
            [entry.label for entry in self._figure_settings_preset_entries()]
        )

    def refresh_preset_menus(self) -> None:
        self._refresh_figure_settings_preset_menu()
        for plot in self._plot_tabs.values():
            plot.refresh_preset_menus()

    def required_preset_paths(self):
        from FiguresArea.animation_service import AnimationSequenceService
        from project.portable_paths import ProjectPaths

        # Loaded slicer frames already own their selections. Protect incomplete
        # saved records until they can be inspected without dropping their source.
        paths = []
        if self._project is not None:
            portable = ProjectPaths(self._project.root)
            for record in self._saved_tabs.records.values():
                settings = record.get("settings") or {}
                animation = settings.get("animation", settings.get("snapshot_animation", {}))
                for frame in animation.get("frames", []):
                    if AnimationSequenceService.has_captured_slicer_selection(frame):
                        continue
                    path = frame.get("slicer_preset_path", frame.get("slicer_path"))
                    if path:
                        paths.append(portable.decode(path))
        return tuple(paths)

    def _save_figure_settings_preset(self, label: str, payload: dict) -> bool:
        if self._project is None:
            return False
        try:
            PresetRepository(self._figure_settings_preset_root()).save_payload(
                label,
                payload,
                allow_overwrite=True,
            )
        except (OSError, ValueError):
            self._show_status('Could not save the figure settings preset.')
            return False
        self._refresh_figure_settings_preset_menu()
        return True

    def _load_figure_settings_preset_by_label(self, label: str) -> dict | None:
        if self._project is None:
            return None
        repository = PresetRepository(self._figure_settings_preset_root())
        for entry in repository.list_entries():
            if entry.label == label:
                return repository.load_payload_from_path(entry.path)
        return None

    def _figure_settings_preset_entries(self) -> list:
        if self._project is None:
            return []
        try:
            return PresetRepository(self._figure_settings_preset_root()).list_entries()
        except OSError:
            return []

    def _figure_settings_preset_root(self) -> Path:
        if self._project is None:
            return Path()
        return self._project.paths.figure_plot_settings_presets
