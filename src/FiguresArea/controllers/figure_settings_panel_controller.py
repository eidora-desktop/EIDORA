from __future__ import annotations

from shared.qt.message_dialogs import show_error
from collections.abc import Callable
from dataclasses import asdict, fields, replace
from pathlib import Path
from typing import Protocol

from PySide6 import QtCore, QtGui, QtWidgets

from shared.qt import name_dialog
from DiscoveryArea.presets_repository import PresetRepository

from shared.qt import file_dialogs

from FiguresArea.domain import FigurePlotSettings
from FiguresArea.measurements import LOCAL_SIZES, FONT_SIZES, PIXEL_SIZES, pixels_per_unit, scaled_sizes
from FiguresArea.controllers.measurement_controls import MeasurementSpinBox
from shared.plot_fonts import BUNDLED_FONT_FAMILIES, initialize_plot_fonts
from shared.qt.panel_controller import UiPanelController
from shared.qt.preset_menu import append_manage_presets_action


_FIGURE_EXPORT_OPTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Portable Document Format", ("pdf",)),
    ("Portable Network Graphics", ("png",)),
    ("JPEG Image", ("jpeg", "jpg")),
    ("WebP Image", ("webp",)),
    ("Scalable Vector Graphics", ("svg",)),
    ("Tagged Image File Format", ("tif", "tiff")),
)


class FigureSettingsTarget(Protocol):
    """Small interface shared by static and animation figure tabs."""

    @property
    def widget(self) -> QtWidgets.QWidget: ...

    def figure_settings(self) -> FigurePlotSettings: ...

    def apply_figure_settings(
        self,
        settings: FigurePlotSettings,
        *,
        progress_callback: Callable[[str, int], None] | None = None,
    ) -> None: ...

    def export_figure(
        self,
        path: Path,
        *,
        progress_callback: Callable[[str, int], None] | None = None,
    ) -> None: ...


# The simplified view hides controls only; their values stay active and editable
# under Advanced. Keep one set of widgets and one settings/persistence path.
_BASIC_SETTINGS = frozenset({
    'point_size_factor_percent', 'point_opacity_percent', 'pin_line_width', 'pin_size_factor_percent', 'pin_content',
    'layout_mode', 'width_mm', 'height_mm', 'rows', 'columns', 'align_plots', 'grid_mode', 'tick_label_size',
    'main_title_show', 'main_title_size', 'subtitle_show', 'subtitle_size', 'panel_labels_show',
    'legend_show', 'legend_scope', 'legend_columns', 'legend_font_size',
    'legend_side', 'legend_scale_side', 'legend_scale_show', 'legend_scale_scope', 'pins_visible',
    'legend_inside', 'legend_scale_inside', 'legend_alignment', 'legend_scale_alignment',
    'main_caption_show', 'main_caption_size', 'subplot_caption_show', 'subplot_caption_size',
})


class _GroupDetailsLink(QtWidgets.QLabel):
    def refresh_text(self):
        palette = self.palette()
        # Native dark palettes can retain the unreadable default blue Link role.
        dark = palette.color(QtGui.QPalette.ColorRole.Window).lightness() < 128
        color = '#8ab4f8' if dark else palette.color(QtGui.QPalette.ColorRole.Link).name()
        text = 'show less' if self.property('expanded') else 'advanced'
        self.setText(f'<a href="toggle" style="color: {color}">{text}</a>')

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.Type.PaletteChange, QtCore.QEvent.Type.StyleChange):
            self.refresh_text()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_text()


class FigureSettingsPanelController(UiPanelController):
    package = "FiguresArea"
    ui_path = "ui/plot_settings_panel.ui"

    def _wire(self) -> None:
        from FiguresArea.controllers.settings_units import SettingsUnits
        self._units = SettingsUnits()
        self._active_plot_tab: FigureSettingsTarget | None = None
        self._changed_setting_keys = set()
        self._measurement_completion = None
        self._measurement_future = None
        self._measurement_target = None
        self._measurement_activity = None
        self._measurement_timer = QtCore.QTimer(self._widget)
        self._measurement_timer.setInterval(25)
        self._measurement_timer.timeout.connect(self._poll_measurements)
        self._available_fonts = BUNDLED_FONT_FAMILIES
        self._figure_setting_widgets: dict[str, QtWidgets.QWidget] = {}
        self._save_preset_callback: Callable[[str, dict], bool] | None = None
        self._load_preset_callback: Callable[[str], dict | None] | None = None
        self._options_menu: QtWidgets.QMenu | None = None
        self._menu_load_recent: QtWidgets.QMenu | None = None
        self._settings_unapplied = False
        self._operation: str | None = None
        self._export_future = None
        self._export_activity = None
        self._export_timer = QtCore.QTimer(self._widget)
        self._export_timer.setInterval(50)
        self._export_timer.timeout.connect(self._poll_export)
        self._wire_page_buttons()
        self._populate_figure_settings_tree()
        self._configure_options_menu()
        apply_button = self._widget.findChild(QtWidgets.QPushButton, "button_apply_figure_settings")
        if apply_button is not None:
            apply_button.setProperty("hasRealAction", True)
            apply_button.clicked.connect(self._apply_figure_settings)
        export_button = self._widget.findChild(QtWidgets.QPushButton, "button_export_figure")
        if export_button is not None:
            export_button.setProperty("hasRealAction", True)
            export_button.clicked.connect(self._export_figure)
        self._wire_dynamic_setting_states()
        self._wire_parameter_change_tracking()
        for kind in ('dimensions', 'fonts'):
            combo = self._figure_setting_widgets['unit_' + kind]
            combo.currentIndexChanged.connect(lambda _index, name=kind:
                self._units.change(name, self._combo_value('unit_' + name), self._figure_setting_widgets, self._output_dpi()))
        self._update_dynamic_setting_states()
        self._wire_group_details()
        from shared.qt.item_views import fit_parameter_tree_rows
        for tree in self._widget.findChildren(QtWidgets.QTreeWidget):
            fit_parameter_tree_rows(tree)
        self._update_auto_values()

    def _wire_group_details(self) -> None:
        for tree in self._widget.findChildren(QtWidgets.QTreeWidget):
            for index in range(tree.topLevelItemCount()):
                group = tree.topLevelItem(index)
                details = [group.child(row) for row in range(group.childCount())
                           if group.child(row).data(0, QtCore.Qt.ItemDataRole.UserRole) not in _BASIC_SETTINGS]
                if not details:
                    continue
                group.setFirstColumnSpanned(False)
                link = _GroupDetailsLink(tree)
                link.setObjectName('link_details_' + group.text(0).lower().replace(' ', '_'))
                link.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.LinksAccessibleByMouse
                                             | QtCore.Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
                link.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                link.setContentsMargins(0, 0, 6, 0)
                link.setAccessibleName(group.text(0) + ' options')
                tree.setItemWidget(group, 1, link)
                link.linkActivated.connect(lambda _href, rows=details, label=link:
                    self._set_group_details(rows, label, not label.property('expanded')))
                self._set_group_details(details, link, False)
            tree.resizeColumnToContents(0)

    @staticmethod
    def _set_group_details(rows, link, expanded):
        link.setProperty('expanded', expanded)
        link.refresh_text()
        for row in rows:
            row.setHidden(not expanded)
        if expanded:
            rows[0].parent().setExpanded(True)

    def _update_auto_values(self):
        getter = getattr(self._active_plot_tab, 'figure_composition', None)
        if getter is None:
            return
        composition = getter()
        counts = getattr(self._active_plot_tab, 'figure_legend_columns', lambda: {})()
        resolved = sorted(set(counts.values()))
        self._figure_setting_widgets['legend_columns'].setSpecialValueText(
            'Auto → ' + ', '.join(map(str, resolved)) if resolved else 'Auto')
        if composition.settings.layout_mode == 'compact' and 'height_mm' not in self._changed_setting_keys:
            size = getattr(self._active_plot_tab, 'plot_canvas_size_px', lambda: None)()
            if size:
                self._set_widget_value('height_mm', size[1], output_pixels=True)

    def _configure_options_menu(self) -> None:
        button = self._widget.findChild(QtWidgets.QPushButton, "button_figure_settings_options")
        if button is None:
            return
        button.setProperty("hasRealAction", True)
        menu = QtWidgets.QMenu(button)
        self._menu_load_recent = QtWidgets.QMenu("Apply Preset", menu)
        menu.addMenu(self._menu_load_recent)
        menu.addAction("Save as Preset…").triggered.connect(self._save_current_preset)
        button.setMenu(menu)
        self._options_menu = menu
        self.set_recent_preset_labels([])

    def _wire_page_buttons(self) -> None:
        pages = {
            "button_figure_page": "panel_figure_page",
            "button_title_page": "panel_title_page",
            "button_plot_page": "panel_plot_page",
            "button_legend_page": "panel_legend_page",
        }
        for button_name, page_name in pages.items():
            button = self._widget.findChild(QtWidgets.QPushButton, button_name)
            page = self._widget.findChild(QtWidgets.QWidget, page_name)
            if button is None or page is None:
                continue
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, name=page_name: self._show_settings_page(name))
        self._show_settings_page("panel_figure_page")

    def set_active_plot_tab(self, plot_tab: FigureSettingsTarget | None) -> None:
        if self._active_plot_tab is not None:
            signal = getattr(self._active_plot_tab, 'measurements_changed', None)
            if signal is not None:
                signal.disconnect(self._refresh_measurements)
        self._cancel_measurement_edit()
        self._active_plot_tab = plot_tab
        if plot_tab is not None:
            signal = getattr(plot_tab, 'measurements_changed', None)
            if signal is not None:
                signal.connect(self._refresh_measurements)
        if plot_tab is not None:
            self._available_fonts = initialize_plot_fonts()
        self._sync_figure_settings_from_active_tab()
        trees = [
            self._widget.findChild(QtWidgets.QTreeWidget, "tree_figure_parameters"),
            self._widget.findChild(QtWidgets.QTreeWidget, "tree_title_parameters"),
            self._widget.findChild(QtWidgets.QTreeWidget, "tree_legend_parameters"),
            self._widget.findChild(QtWidgets.QTreeWidget, "tree_plot_parameters"),
        ]
        apply_button = self._widget.findChild(QtWidgets.QPushButton, "button_apply_figure_settings")
        enabled = plot_tab is not None
        for tree in trees:
            if tree is not None:
                tree.setEnabled(enabled)
        self._settings_unapplied = False
        self._refresh_action_buttons()

    def set_save_preset_callback(self, callback: Callable[[str, dict], bool] | None) -> None:
        self._save_preset_callback = callback

    def set_load_preset_callback(self, callback: Callable[[str], dict | None] | None) -> None:
        self._load_preset_callback = callback

    def set_recent_preset_labels(self, labels: list[str]) -> None:
        self._preset_labels = list(labels)
        if self._menu_load_recent is None:
            return
        self._menu_load_recent.clear()
        if not labels:
            action = self._menu_load_recent.addAction("No Presets Saved")
            action.setEnabled(False)
        for label in labels[:10]:
            action = self._menu_load_recent.addAction(label)
            action.triggered.connect(lambda _checked=False, value=label: self._load_preset_label(value))
        append_manage_presets_action(self._menu_load_recent, self._open_settings)

    def show_page_for_selection(self, selection_kind: str) -> None:
        page_names = {
            "main_title": "panel_title_page",
            "plot": "panel_plot_page",
            "plot_title": "panel_title_page",
            "legend": "panel_legend_page",
            "caption": "panel_title_page",
            "subplot_caption": "panel_title_page",
            "pin": "panel_plot_page",
        }
        page_name = page_names.get(selection_kind, "panel_figure_page")
        self._show_settings_page(page_name)
        groups = {
            "main_title": ("tree_title_parameters", "Figure title"),
            "plot_title": ("tree_title_parameters", "Subplot titles"),
            "caption": ("tree_title_parameters", "Figure caption"),
            "subplot_caption": ("tree_title_parameters", "Subplot captions"),
            "pin": ("tree_plot_parameters", "Pins"),
        }
        if selection_kind not in groups:
            return
        tree_name, group_name = groups[selection_kind]
        tree = self._widget.findChild(QtWidgets.QTreeWidget, tree_name)
        if tree is None:
            return
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            if group.text(0) == group_name:
                group.setExpanded(True)
                tree.scrollToItem(group, QtWidgets.QAbstractItemView.ScrollHint.PositionAtTop)
                break

    def _show_settings_page(self, page_name: str) -> None:
        stack = self._widget.findChild(QtWidgets.QStackedWidget, "stack_figure_settings_pages")
        page = self._widget.findChild(QtWidgets.QWidget, page_name)
        if stack is not None and page is not None:
            stack.setCurrentWidget(page)
        button_names = {
            "panel_figure_page": "button_figure_page",
            "panel_title_page": "button_title_page",
            "panel_plot_page": "button_plot_page",
            "panel_legend_page": "button_legend_page",
        }
        for button_name in button_names.values():
            button = self._widget.findChild(QtWidgets.QPushButton, button_name)
            if button is not None:
                button.setChecked(button_name == button_names[page_name])

    def _populate_figure_settings_tree(self) -> None:
        tree = self._widget.findChild(QtWidgets.QTreeWidget, "tree_figure_parameters")
        if tree is None:
            return
        tree.clear()
        tree.setColumnCount(2)
        tree.setHeaderLabels(["Parameter", "Value"])
        self._figure_setting_widgets.clear()

        figure_item = self._add_group_item(tree, "Main Figure")
        self._add_combo_box(tree, figure_item, 'layout_mode', 'layout', [
            ('comparison', 'Comparison'), ('compact', 'Compact (auto height)'),
            ('custom', 'Custom (saved layout)')])
        self._figure_setting_widgets['layout_mode'].setToolTip(
            'Comparison uses a fixed page size. Compact calculates the page height. '
            'Custom retains the earlier layout behavior.')
        self._add_double_spin(tree, figure_item, "width_mm", "final width", suffix=" px", minimum=1.0, maximum=24000.0)
        self._add_double_spin(tree, figure_item, "height_mm", "final height", suffix=" px", minimum=1.0, maximum=24000.0)
        for key in ("width_mm", "height_mm"):
            self._figure_setting_widgets[key].setToolTip(
                "Exact exported figure size, including margins, titles, captions and legends"
            )
        self._add_check_box(tree, figure_item, "aspect_ratio", "stretch fit")
        self._figure_setting_widgets["aspect_ratio"].setToolTip(
            "Turn off to preserve plot proportions"
        )
        self._add_double_spin(tree, figure_item, "margin_mm", "margin", suffix=" px", minimum=0.0, maximum=1000.0, step=0.1)

        units_item = figure_item
        self._add_combo_box(tree, units_item, 'unit_dimensions', 'dimension units', [('px', 'px'), ('mm', 'mm'), ('in', 'in')])
        self._add_combo_box(tree, units_item, 'unit_fonts', 'text units', [('px', 'px'), ('pt', 'pt')])

        subplot_item = self._add_group_item(tree, "Subplots")
        self._add_spin(tree, subplot_item, "rows", "rows", minimum=1, maximum=24)
        self._add_spin(tree, subplot_item, "columns", "columns", minimum=1, maximum=24)
        for key in ("rows", "columns"):
            self._figure_setting_widgets[key].setToolTip("Reserve all grid cells, including empty ones, inside the final figure")
        self._add_double_spin(tree, subplot_item, "subplot_margin_mm", "spacing", suffix=" px", minimum=0.0, maximum=1000.0, step=0.1)
        self._add_check_box(tree, subplot_item, 'align_plots', 'align plots')
        self._figure_setting_widgets['align_plots'].setToolTip(
            'Reserve common space for outside legends and labels so plot boxes align. '
            'Use stretch fit for equal plot dimensions.')

        plot_item = self._add_group_item(tree, "Axes")
        self._add_double_spin(tree, plot_item, "axis_box_line_width", "box width", minimum=0.0, maximum=1000.0, step=0.1)
        self._add_combo_box(
            tree,
            plot_item,
            "grid_mode",
            "grid mode",
            [("off", "none"), ("lines", "guidelines"), ("map", "map")],
        )
        self._add_double_spin(tree, plot_item, "grid_line_width", "grid width", minimum=0.0, maximum=1000.0, step=0.1)
        self._add_double_spin(tree, plot_item, "grid_cell_size", "grid cell size", minimum=1.0, maximum=100.0, step=0.1)
        self._figure_setting_widgets["grid_cell_size"].setToolTip(
            "Number of cells along the full projection's longest side. Higher values make finer cells. "
            "The same value keeps cell references consistent across zoom levels and figure sizes."
        )
        self._add_spin(tree, plot_item, "tick_label_size", "label size", minimum=1, maximum=200)
        self._add_double_spin(tree, plot_item, "tick_label_margin_pt", "label margin", suffix=" px", minimum=0.0, maximum=200.0, step=0.1)

        self._populate_title_settings_tree()
        self._populate_legend_settings_tree()
        self._populate_marker_settings_tree()
        self._populate_caption_settings_tree()

        tree.expandAll()
        tree.resizeColumnToContents(0)

    def _populate_legend_settings_tree(self) -> None:
        tree = self._widget.findChild(QtWidgets.QTreeWidget, "tree_legend_parameters")
        if tree is None:
            return
        tree.clear()
        tree.setColumnCount(2)
        tree.setHeaderLabels(["Parameter", "Value"])
        shared = self._add_group_item(tree, "Legend")
        legend_item = self._add_group_item(tree, "Categories")
        self._add_check_box(tree, legend_item, "legend_show", "show")
        self._add_combo_box(
            tree,
            legend_item,
            "legend_scope",
            "scope",
            [("auto", "Auto"), ("per_plot", "Per plot"), ("global", "Shared")],
        )
        self._add_combo_box(
            tree, legend_item, "legend_side", "side",
            [("auto", "Auto"), ("left", "left"), ("right", "right"), ("top", "above"), ("bottom", "below")],
        )
        self._add_combo_box(
            tree, legend_item, "legend_alignment", "alignment",
            [("start", "top"), ("center", "middle"), ("end", "bottom")],
        )
        self._add_check_box(tree, legend_item, 'legend_inside', 'inside plot')
        self._figure_setting_widgets['legend_inside'].setToolTip(
            'Place the legend inside its plot; shared legends sit inside the whole grid. Margin becomes an inset.')
        self._add_check_box(tree, shared, "legend_include_point_color", "point color")
        self._add_check_box(tree, shared, "legend_include_border_color", "border color")
        self._add_spin(tree, shared, "legend_font_size", "font size", minimum=1, maximum=200)
        self._add_check_box(tree, shared, "legend_frame", "frame")
        self._add_combo_box(tree, shared, 'legend_order', 'stack order', [
            ('categories_first', 'Categories first'), ('scales_first', 'Color scales first')])
        self._add_double_spin(tree, legend_item, "legend_margin_mm", "margin", suffix=" px", minimum=0.0, maximum=1000.0, step=0.1)
        categorical = legend_item
        self._add_double_spin(tree, categorical, "legend_marker_size", "marker size", minimum=0.1, maximum=200.0, step=0.5)
        self._add_spin(tree, categorical, "legend_columns", "columns", minimum=0, maximum=24)
        self._figure_setting_widgets['legend_columns'].setSpecialValueText('Auto')
        self._figure_setting_widgets['legend_columns'].setToolTip(
            'Auto chooses columns for the available space. A number keeps that column count, up to the number of entries.')
        gradient = self._add_group_item(tree, "Color scales")
        self._add_check_box(tree, gradient, "legend_scale_show", "show")
        self._add_combo_box(tree, gradient, "legend_scale_scope", "scope", [("auto", "Auto"), ("per_plot", "Per plot"), ("global", "Shared")])
        self._add_combo_box(tree, gradient, "legend_scale_side", "side", [("auto", "Auto"), ("left", "left"), ("right", "right"), ("top", "above"), ("bottom", "below")])
        self._add_combo_box(tree, gradient, "legend_scale_alignment", "alignment", [("start", "top"), ("center", "middle"), ("end", "bottom")])
        self._add_check_box(tree, gradient, 'legend_scale_inside', 'inside plot')
        self._figure_setting_widgets['legend_scale_inside'].setToolTip(
            'Place the color scale inside its plot; shared scales sit inside the whole grid. Margin becomes an inset.')
        self._add_double_spin(tree, gradient, "legend_scale_margin_mm", "margin", suffix=" px", minimum=0, maximum=1000)
        self._add_double_spin(tree, gradient, "legend_gradient_length_percent", "length", suffix=" %", minimum=0, maximum=100)
        self._figure_setting_widgets['legend_gradient_length_percent'].setSpecialValueText('Auto')
        self._figure_setting_widgets['legend_gradient_length_percent'].setToolTip(
            'Auto fits the available legend area. 100% follows the plot edge; shared legends follow the grid edge.')
        self._add_double_spin(tree, gradient, "legend_gradient_thickness", "thickness", suffix=" px", minimum=1, maximum=200)
        self._add_check_box(tree, gradient, "legend_gradient_show_label", "show axis label")
        self._add_spin(tree, gradient, "legend_gradient_tick_count", "tick count", minimum=0, maximum=20)
        self._figure_setting_widgets["legend_gradient_tick_count"].setSpecialValueText("Auto")
        self._figure_setting_widgets["legend_gradient_tick_count"].setToolTip(
            "Auto uses 2–5 ticks according to the scale length and label size. A number keeps your tick count.")
        self._add_check_box(tree, gradient, "legend_gradient_show_tick_labels", "show tick labels")
        tree.expandAll()
        tree.resizeColumnToContents(0)

    def _populate_marker_settings_tree(self) -> None:
        tree = self._widget.findChild(QtWidgets.QTreeWidget, "tree_plot_parameters")
        tree.clear()
        tree.setColumnCount(2)
        tree.setHeaderLabels(["Parameter", "Value"])
        points_item = self._add_group_item(tree, "Points")
        self._add_double_spin(tree, points_item, 'point_opacity_percent', 'opacity',
                              suffix=' %', minimum=1, maximum=100, step=1)
        self._figure_setting_widgets['point_opacity_percent'].setDecimals(0)
        self._figure_setting_widgets['point_opacity_percent'].setToolTip(
            'Starts from snapshot opacity. Mixed means snapshots differ. Editing applies one opacity to all plots.')
        self._add_double_spin(
            tree,
            points_item,
            "point_size_factor_percent",
            "point scale",
            suffix=" %",
            minimum=-95.0,
            maximum=500.0,
            step=5.0,
        )

        pins_item = self._add_group_item(tree, "Pins")
        self._add_check_box(tree, pins_item, "pins_visible", "show")
        self._add_double_spin(
            tree,
            pins_item,
            "pin_size_factor_percent",
            "size",
            suffix=" %",
            minimum=-95.0,
            maximum=500.0,
            step=5.0,
        )
        self._add_combo_box(tree, pins_item, "pin_content", "content", [
            ("thumbnail", "Thumbnail only"), ("text", "Text only"), ("both", "Both"),
        ])
        self._add_double_spin(tree, pins_item, "pin_line_width", "line width", minimum=0.0, maximum=100.0, step=0.1)
        tree.expandAll()

    def _populate_caption_settings_tree(self) -> None:
        tree = self._widget.findChild(QtWidgets.QTreeWidget, "tree_title_parameters")
        main_caption_item = self._add_group_item(tree, "Figure caption")
        self._add_check_box(tree, main_caption_item, "main_caption_show", "show")
        self._add_combo_box(
            tree,
            main_caption_item,
            "main_caption_font",
            "font",
            self._font_items(),
        )
        self._add_spin(tree, main_caption_item, "main_caption_size", "size", minimum=1, maximum=200)
        self._add_check_box(tree, main_caption_item, "main_caption_justify", "justify")
        self._add_double_spin(tree, main_caption_item, "main_caption_line_spacing", "line spacing", minimum=0.1, maximum=10.0, step=0.1)

        subplot_caption_item = self._add_group_item(tree, "Subplot captions")
        self._add_check_box(tree, subplot_caption_item, "subplot_caption_show", "show")
        self._add_combo_box(
            tree,
            subplot_caption_item,
            "subplot_caption_alignment",
            "alignment",
            [("left", "left"), ("center", "center"), ("right", "right"), ("justify", "justify")],
        )
        self._add_combo_box(
            tree,
            subplot_caption_item,
            "subplot_caption_font",
            "font",
            self._font_items(),
        )
        self._add_spin(tree, subplot_caption_item, "subplot_caption_size", "size", minimum=1, maximum=200)
        self._add_double_spin(tree, subplot_caption_item, "subplot_caption_line_spacing", "line spacing", minimum=0.1, maximum=10.0, step=0.1)
        self._add_double_spin(tree, subplot_caption_item, "caption_margin_mm", "margin", suffix=" px", minimum=0.0, maximum=1000.0, step=0.1)
        tree.expandAll()
        tree.resizeColumnToContents(0)
        self._sync_figure_settings_from_active_tab()

    def _populate_title_settings_tree(self) -> None:
        tree = self._widget.findChild(QtWidgets.QTreeWidget, "tree_title_parameters")
        if tree is None:
            return
        tree.clear()
        tree.setColumnCount(2)
        tree.setHeaderLabels(["Parameter", "Value"])

        main_title_item = self._add_group_item(tree, "Figure title")
        self._add_check_box(tree, main_title_item, "main_title_show", "show")
        self._add_combo_box(
            tree,
            main_title_item,
            "main_title_location",
            "location",
            [("top", "top"), ("bottom", "bottom"), ("left", "left"), ("right", "right")],
        )
        self._add_combo_box(
            tree,
            main_title_item,
            "main_title_alignment",
            "alignment",
            [("left", "left"), ("center", "center"), ("right", "right")],
        )
        self._add_double_spin(tree, main_title_item, "main_title_margin_mm", "margin", suffix=" px", minimum=-1000.0, maximum=1000.0, step=0.1)
        self._add_combo_box(
            tree,
            main_title_item,
            "main_title_font",
            "font",
            self._font_items(),
        )
        self._add_spin(tree, main_title_item, "main_title_size", "size", minimum=1, maximum=200)

        subtitle_item = self._add_group_item(tree, "Subplot titles")
        self._add_check_box(tree, subtitle_item, "subtitle_show", "show")
        self._add_combo_box(
            tree,
            subtitle_item,
            "subtitle_location",
            "location",
            [("top", "top"), ("bottom", "bottom"), ("left", "left"), ("right", "right")],
        )
        self._add_combo_box(
            tree,
            subtitle_item,
            "subtitle_alignment",
            "alignment",
            [("left", "left"), ("center", "center"), ("right", "right")],
        )
        self._add_double_spin(tree, subtitle_item, "subtitle_margin_mm", "margin", suffix=" px", minimum=-1000.0, maximum=1000.0, step=0.1)
        self._add_combo_box(
            tree,
            subtitle_item,
            "subtitle_font",
            "font",
            self._font_items(),
        )
        self._add_spin(tree, subtitle_item, "subtitle_size", "size", minimum=1, maximum=200)

        labels_item = self._add_group_item(tree, "Panel Labels")
        self._add_check_box(tree, labels_item, "panel_labels_show", "show")
        self._figure_setting_widgets['panel_labels_show'].setToolTip(
            'Label subplots in reading order. Generated captions use these letters; '
            'turn off to use row,column references instead.')
        self._add_spin(tree, labels_item, 'panel_label_size', 'text size', minimum=1, maximum=200)
        self._add_combo_box(tree, labels_item, 'panel_label_font', 'font', self._font_items())

        tree.expandAll()
        tree.resizeColumnToContents(0)

    @staticmethod
    def _add_group_item(tree: QtWidgets.QTreeWidget, label: str) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem(tree, [label, ""])
        item.setFirstColumnSpanned(True)
        item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsSelectable)
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        return item

    def _add_double_spin(
        self,
        tree: QtWidgets.QTreeWidget,
        parent: QtWidgets.QTreeWidgetItem,
        key: str,
        label: str,
        *,
        suffix: str = "",
        minimum: float,
        maximum: float,
        step: float = 1.0,
    ) -> None:
        item = QtWidgets.QTreeWidgetItem(parent, [label, ""])
        spin = MeasurementSpinBox(tree) if key in LOCAL_SIZES or key == 'point_opacity_percent' else QtWidgets.QDoubleSpinBox(tree)
        spin.setObjectName(f"spin_figure_{key}")
        spin.setRange(minimum, maximum)
        spin.setDecimals(0 if key in PIXEL_SIZES else 2)
        spin.setSingleStep(1 if key in PIXEL_SIZES else step)
        if key in PIXEL_SIZES and minimum > 0:
            spin.setMinimum(1)
        if not suffix and (key in FONT_SIZES or key in {'axis_box_line_width', 'grid_line_width', 'legend_marker_size', 'pin_line_width'}):
            suffix = ' px'
        spin.setSuffix(suffix)
        if key in LOCAL_SIZES:
            spin.setToolTip("Set the exported size for this layout. Layout changes update this value.")
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, key)
        tree.setItemWidget(item, 1, spin)
        self._figure_setting_widgets[key] = spin

    def _add_spin(
        self,
        tree: QtWidgets.QTreeWidget,
        parent: QtWidgets.QTreeWidgetItem,
        key: str,
        label: str,
        *,
        suffix: str = "",
        minimum: int,
        maximum: int,
    ) -> None:
        if key in FONT_SIZES:
            self._add_double_spin(tree, parent, key, label, suffix=' px', minimum=1.0, maximum=maximum, step=0.5)
            return
        item = QtWidgets.QTreeWidgetItem(parent, [label, ""])
        spin = QtWidgets.QSpinBox(tree)
        spin.setObjectName(f"spin_figure_{key}")
        spin.setRange(minimum, maximum)
        spin.setSingleStep(1)
        spin.setSuffix(suffix)
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, key)
        tree.setItemWidget(item, 1, spin)
        self._figure_setting_widgets[key] = spin

    def _add_check_box(
        self,
        tree: QtWidgets.QTreeWidget,
        parent: QtWidgets.QTreeWidgetItem,
        key: str,
        label: str,
    ) -> None:
        item = QtWidgets.QTreeWidgetItem(parent, [label, ""])
        checkbox = QtWidgets.QCheckBox(tree)
        from shared.qt.item_views import configure_parameter_checkbox
        configure_parameter_checkbox(checkbox)
        checkbox.setObjectName(f"checkbox_figure_{key}")
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, key)
        tree.setItemWidget(item, 1, checkbox)
        self._figure_setting_widgets[key] = checkbox

    def _add_combo_box(
        self,
        tree: QtWidgets.QTreeWidget,
        parent: QtWidgets.QTreeWidgetItem,
        key: str,
        label: str,
        items: list[tuple[str, str]],
    ) -> None:
        item = QtWidgets.QTreeWidgetItem(parent, [label, ""])
        combo = QtWidgets.QComboBox(tree)
        combo.setObjectName(f"combo_figure_{key}")
        if key.endswith("_font"):
            combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.currentIndexChanged.connect(lambda _index, control=combo: self._update_font_tooltip(control))
        for value, text in items:
            combo.addItem(text, value)
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, key)
        tree.setItemWidget(item, 1, combo)
        self._figure_setting_widgets[key] = combo

    def _sync_figure_settings_from_active_tab(self) -> None:
        self._changed_setting_keys.clear()
        if self._active_plot_tab is None:
            settings = FigurePlotSettings()
        else:
            settings = self._active_plot_tab.figure_settings()
        self._set_widget_value("width_mm", settings.width_mm)
        self._set_widget_value("layout_mode", settings.layout_mode)
        self._set_widget_value("height_mm", settings.height_mm)
        self._set_widget_value("aspect_ratio", settings.aspect_ratio == "fit")
        self._set_widget_value("rows", settings.rows)
        self._set_widget_value("columns", settings.columns)
        self._set_widget_value('align_plots', settings.align_plots)
        self._set_widget_value("margin_mm", settings.margin_mm)
        self._set_widget_value("axis_box_line_width", settings.axis_box_line_width)
        self._set_widget_value("grid_mode", settings.grid_mode)
        self._set_widget_value("grid_line_width", settings.grid_line_width)
        self._set_widget_value("subplot_margin_mm", settings.subplot_margin_mm)
        self._set_widget_value("main_title_show", settings.main_title_show)
        self._set_widget_value("main_title_location", settings.main_title_location)
        self._set_widget_value("main_title_alignment", settings.main_title_alignment)
        self._set_widget_value("main_title_margin_mm", settings.main_title_margin_mm)
        self._set_widget_value("main_title_font", settings.main_title_font)
        self._set_widget_value("main_title_size", settings.main_title_size)
        self._set_widget_value("panel_labels_show", settings.panel_labels_show)
        self._set_widget_value("panel_label_size", settings.panel_label_size)
        self._set_widget_value("panel_label_font", settings.panel_label_font)
        self._set_widget_value("subtitle_show", settings.subtitle_show)
        self._set_widget_value("subtitle_location", settings.subtitle_location)
        self._set_widget_value("subtitle_alignment", settings.subtitle_alignment)
        self._set_widget_value("subtitle_margin_mm", settings.subtitle_margin_mm)
        self._set_widget_value("subtitle_font", settings.subtitle_font)
        self._set_widget_value("subtitle_size", settings.subtitle_size)
        self._set_widget_value("legend_show", settings.legend_show)
        self._set_widget_value("legend_scope", settings.legend_scope)
        self._set_widget_value('legend_inside', settings.legend_inside)
        legend_side, legend_alignment = settings.legend_placement
        self._set_widget_value("legend_side", settings.legend_side if settings.legend_side == "auto" else legend_side)
        self._set_widget_value("legend_alignment", legend_alignment)
        self._set_widget_value("legend_include_point_color", settings.legend_include_point_color)
        self._set_widget_value("legend_include_border_color", settings.legend_include_border_color)
        self._set_widget_value("legend_font_size", settings.legend_font_size)
        self._set_widget_value("legend_marker_size", settings.legend_marker_size)
        self._set_widget_value("legend_columns", settings.legend_columns)
        self._set_widget_value("legend_scale_show", settings.legend_scale_show)
        self._set_widget_value("legend_scale_scope", settings.legend_scale_scope)
        self._set_widget_value('legend_scale_inside', settings.legend_scale_inside)
        self._set_widget_value("legend_scale_side", settings.legend_scale_side)
        self._set_widget_value("legend_scale_alignment", settings.legend_scale_alignment)
        self._set_widget_value("legend_scale_margin_mm", settings.legend_scale_margin_mm)
        self._set_widget_value("legend_order", settings.legend_order)
        self._set_widget_value("legend_frame", settings.legend_frame)
        self._set_widget_value("legend_gradient_length_percent", settings.legend_gradient_length_percent)
        self._set_widget_value("legend_gradient_thickness", settings.legend_gradient_thickness)
        self._set_widget_value("legend_gradient_show_label", settings.legend_gradient_show_label)
        self._set_widget_value("legend_gradient_tick_count", settings.legend_gradient_tick_count)
        self._set_widget_value("legend_gradient_show_tick_labels", settings.legend_gradient_show_tick_labels)
        self._set_widget_value("legend_margin_mm", settings.legend_margin_mm)
        self._set_widget_value("pins_visible", settings.pins_visible)
        self._set_widget_value("pin_size_factor_percent", settings.pin_size_factor_percent)
        self._set_widget_value("pin_content", settings.pin_content)
        self._set_widget_value("pin_line_width", settings.pin_line_width)
        self._set_widget_value("main_caption_show", settings.main_caption_show)
        self._set_widget_value("main_caption_font", settings.main_caption_font)
        self._set_widget_value("main_caption_size", settings.main_caption_size)
        self._set_widget_value("main_caption_justify", settings.main_caption_justify)
        self._set_widget_value("main_caption_line_spacing", settings.main_caption_line_spacing)
        self._set_widget_value("subplot_caption_show", settings.subplot_caption_show)
        self._set_widget_value("subplot_caption_alignment", settings.subplot_caption_alignment)
        self._set_widget_value("subplot_caption_font", settings.subplot_caption_font)
        self._set_widget_value("subplot_caption_size", settings.subplot_caption_size)
        self._set_widget_value("subplot_caption_line_spacing", settings.subplot_caption_line_spacing)
        self._set_widget_value("caption_margin_mm", settings.caption_margin_mm)
        self._set_widget_value("grid_cell_size", settings.grid_cell_size)
        self._set_widget_value("tick_label_size", settings.tick_label_size)
        self._set_widget_value("tick_label_margin_pt", settings.tick_label_margin_pt)
        self._set_widget_value("point_size_factor_percent", settings.point_size_factor_percent)
        self._update_dynamic_setting_states()
        self._refresh_measurements()
        self._settings_unapplied = False
        self._refresh_action_buttons()

    def _set_widget_value(self, key: str, value: object, *, output_pixels: bool = False) -> None:
        widget = self._figure_setting_widgets.get(key)
        if widget is None:
            return
        previous = widget.blockSignals(True)
        try:
            if key in PIXEL_SIZES and not output_pixels:
                settings = self._active_plot_tab.figure_settings() if self._active_plot_tab is not None else FigurePlotSettings()
                value = float(value) * pixels_per_unit(settings, key)
                if key in {'width_mm', 'height_mm'}:
                    # Match the raster buffer for older fractional-pixel pages.
                    import math
                    value = math.floor(value + 1e-9)
                if key in FONT_SIZES:
                    import math
                    widget.setMinimum(math.ceil(pixels_per_unit(settings, key)) / self._units.factor(key, self._output_dpi()))
                widget.setMaximum(max(widget.maximum(), value / self._units.factor(key, self._output_dpi())))
            if isinstance(widget, QtWidgets.QDoubleSpinBox):
                widget.setValue(float(value) / self._units.factor(key, self._output_dpi()))
            elif isinstance(widget, QtWidgets.QSpinBox):
                widget.setValue(int(value))
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QtWidgets.QComboBox):
                if key.endswith("_font"):
                    widget.clear()
                    for family in self._available_fonts:
                        widget.addItem(family, family)
                    missing = str(value) not in self._available_fonts
                    if missing:
                        widget.addItem(f"{value} (unavailable)", value)
                index = widget.findData(value)
                widget.setCurrentIndex(index if index >= 0 else 0)
                if key.endswith("_font"):
                    self._update_font_tooltip(widget)
        finally:
            widget.blockSignals(previous)

    def _refresh_measurements(self):
        getter = getattr(self._active_plot_tab, 'figure_measurements', None)
        measurements = getter() if getter is not None else {}
        settings = self._active_plot_tab.figure_settings() if self._active_plot_tab is not None else FigurePlotSettings()
        if 'point_opacity_percent' not in self._changed_setting_keys:
            getter = getattr(self._active_plot_tab, 'figure_composition', None)
            composition = getter() if getter is not None else None
            values = []
            if settings.point_opacity_percent > 0:
                values = [settings.point_opacity_percent]
            elif composition is not None:
                values = [float(cell.render_state.get('appearance', {}).get('point', {}).get('opacity', 1.)) * 100
                          for cell in composition.plot_cells.values() if not cell.reserved_only]
            widget = self._figure_setting_widgets['point_opacity_percent']
            blocked = widget.blockSignals(True)
            widget.set_measurement(values[0] if values else 100., mixed=len({round(v) for v in values}) > 1)
            widget.blockSignals(blocked)
        # Adjacent insertion and completed legacy migration can change settings
        # outside this panel. Refresh only controls without a pending user edit.
        for key in {'rows', 'columns', 'width_mm', 'height_mm'} - self._changed_setting_keys:
            self._set_widget_value(key, getattr(settings, key))
        self._update_dynamic_setting_states()
        self._update_auto_values()
        for key in scaled_sizes(settings) - self._changed_setting_keys:
            widget = self._figure_setting_widgets.get(key)
            values = [value[key] for value in measurements.values() if key in value]
            if key == 'caption_margin_mm' and settings.main_caption_show:
                values.append(settings.caption_margin_mm * pixels_per_unit(settings, key))
            if isinstance(widget, MeasurementSpinBox) and values:
                values = [value / self._units.factor(key, self._output_dpi()) for value in values]
                rounded = {round(value, widget.decimals()) for value in values}
                blocked = widget.blockSignals(True)
                widget.setRange(min(widget.minimum(), min(values)), max(widget.maximum(), max(values)))
                widget.set_measurement(values[0], mixed=len(rounded) > 1)
                widget.blockSignals(blocked)

    def _cancel_measurement_edit(self):
        self._measurement_timer.stop()
        if self._measurement_future is not None:
            self._measurement_future.cancel()
        self._measurement_future = None
        self._measurement_target = None
        self._measurement_completion = None
        if self._measurement_activity is not None:
            self._measurement_activity.finish()
            self._measurement_activity = None
        if getattr(self, '_operation', None) == 'apply':
            self._operation = None

    def _poll_measurements(self):
        future = self._measurement_future
        if future is None or not future.done():
            return
        target = self._measurement_target
        completion = None
        try:
            result = future.result()
            if target is not self._active_plot_tab or getattr(target, 'measurement_revision', None) != self._measurement_revision:
                self._show_status('The figure changed while applying measurements. Apply again to use the current layout.')
                return
            target.apply_measurement_overrides(result)
            self._sync_figure_settings_from_active_tab()
            completion = self._measurement_completion
        except Exception as error:
            self._show_status(f'Could not apply measurements: {error}')
        finally:
            self._cancel_measurement_edit()
            self._refresh_measurements()
            self._refresh_action_buttons()
        if completion is not None:
            completion()

    def _update_font_tooltip(self, combo: QtWidgets.QComboBox) -> None:
        family = combo.currentData()
        combo.setToolTip(
            f"{family} is unavailable. Rendering uses DejaVu Sans; the saved font choice is preserved."
            if family and family not in self._available_fonts else ""
        )

    def _apply_figure_settings(self, *, measurement_values=None) -> bool:
        if self._active_plot_tab is None:
            return False
        self._operation = "apply"
        self._refresh_action_buttons()
        activity = (
            self._activity_manager.progress(
                "Applying figure settings…", value=0, total=100
            )
            if self._activity_manager is not None
            else None
        )

        def report_progress(message: str, value: int) -> None:
            if activity is not None:
                activity.update(message=message, value=value, total=100)

        try:
            settings = self._settings_from_widget_values()
            if activity is None:
                self._active_plot_tab.apply_figure_settings(settings)
            else:
                self._active_plot_tab.apply_figure_settings(
                    settings, progress_callback=report_progress
                )
            local = scaled_sizes(settings)
            edits = {key: self._double_value(key) for key in self._changed_setting_keys & local}
            if measurement_values is not None:
                edits.update({key: value for key, value in measurement_values.items() if key in local})
            if edits and hasattr(self._active_plot_tab, 'prepare_measurement_edit'):
                self._measurement_target = self._active_plot_tab
                self._measurement_revision = getattr(self._measurement_target, 'measurement_revision', None)
                self._measurement_future = self._measurement_target.prepare_measurement_edit(edits)
                self._measurement_activity = activity
                self._measurement_timer.start()
            else:
                self._sync_figure_settings_from_active_tab()
            return True
        finally:
            if self._measurement_future is None:
                if activity is not None:
                    activity.finish()
                self._operation = None
            self._refresh_action_buttons()

    def _settings_from_widget_values(self) -> FigurePlotSettings:
        current = self._active_plot_tab.figure_settings() if self._active_plot_tab is not None else FigurePlotSettings()
        proposed = replace(
            current,
            layout_mode=self._combo_value("layout_mode"),
            width_mm=self._double_value("width_mm"),
            height_mm=self._double_value("height_mm"),
            aspect_ratio="fit" if self._checked_value("aspect_ratio") else "snapshot",
            rows=self._int_value("rows"),
            columns=self._int_value("columns"),
            align_plots=self._checked_value('align_plots'),
            margin_mm=self._double_value("margin_mm"),
            export_dpi=current.export_dpi,
            axis_box_line_width=self._double_value("axis_box_line_width"),
            show_axis=self._double_value("axis_box_line_width") > 0.0,
            grid_mode=self._combo_value("grid_mode"),
            grid_line_width=self._double_value("grid_line_width"),
            subplot_margin_mm=self._double_value("subplot_margin_mm"),
            main_title_show=self._checked_value("main_title_show"),
            main_title_location=self._combo_value("main_title_location"),
            main_title_alignment=self._combo_value("main_title_alignment"),
            main_title_margin_mm=self._double_value("main_title_margin_mm"),
            main_title_font=self._combo_value("main_title_font"),
            main_title_size=self._int_value("main_title_size"),
            panel_labels_show=self._checked_value("panel_labels_show"),
            panel_label_size=self._int_value("panel_label_size"),
            panel_label_font=self._combo_value("panel_label_font"),
            subtitle_show=self._checked_value("subtitle_show"),
            subtitle_location=self._combo_value("subtitle_location"),
            subtitle_alignment=self._combo_value("subtitle_alignment"),
            subtitle_margin_mm=self._double_value("subtitle_margin_mm"),
            subtitle_font=self._combo_value("subtitle_font"),
            subtitle_size=self._int_value("subtitle_size"),
            legend_show=self._checked_value("legend_show"),
            legend_scope=self._combo_value("legend_scope"),
            legend_inside=self._checked_value('legend_inside'),
            legend_side=self._combo_value("legend_side"),
            legend_alignment=self._combo_value("legend_alignment"),
            legend_include_point_color=self._checked_value("legend_include_point_color"),
            legend_include_border_color=self._checked_value("legend_include_border_color"),
            legend_font_size=self._int_value("legend_font_size"),
            legend_marker_size=self._double_value("legend_marker_size"),
            legend_columns=self._int_value("legend_columns"),
            legend_scale_show=self._checked_value("legend_scale_show"),
            legend_scale_scope=self._combo_value("legend_scale_scope"),
            legend_scale_inside=self._checked_value('legend_scale_inside'),
            legend_scale_side=self._combo_value("legend_scale_side"),
            legend_scale_alignment=self._combo_value("legend_scale_alignment"),
            legend_scale_margin_mm=self._double_value("legend_scale_margin_mm"),
            legend_order=self._combo_value("legend_order"),
            legend_frame=self._checked_value("legend_frame"),
            legend_gradient_length_percent=self._double_value("legend_gradient_length_percent"),
            legend_gradient_thickness=self._double_value("legend_gradient_thickness"),
            legend_gradient_show_label=self._checked_value("legend_gradient_show_label"),
            legend_gradient_tick_count=self._int_value("legend_gradient_tick_count"),
            legend_gradient_show_tick_labels=self._checked_value("legend_gradient_show_tick_labels"),
            legend_margin_mm=self._double_value("legend_margin_mm"),
            pins_visible=self._checked_value("pins_visible"),
            pin_size_factor_percent=self._double_value("pin_size_factor_percent"),
            pin_content=self._combo_value("pin_content"),
            pin_line_width=self._double_value("pin_line_width"),
            main_caption_show=self._checked_value("main_caption_show"),
            main_caption_font=self._combo_value("main_caption_font"),
            main_caption_size=self._int_value("main_caption_size"),
            main_caption_justify=self._checked_value("main_caption_justify"),
            main_caption_line_spacing=self._double_value("main_caption_line_spacing"),
            subplot_caption_show=self._checked_value("subplot_caption_show"),
            subplot_caption_alignment=self._combo_value("subplot_caption_alignment"),
            subplot_caption_font=self._combo_value("subplot_caption_font"),
            subplot_caption_size=self._int_value("subplot_caption_size"),
            subplot_caption_line_spacing=self._double_value("subplot_caption_line_spacing"),
            caption_margin_mm=self._double_value("caption_margin_mm"),
            grid_cell_size=self._double_value("grid_cell_size"),
            tick_label_size=self._int_value("tick_label_size"),
            tick_label_margin_pt=self._double_value("tick_label_margin_pt"),
            point_size_factor_percent=self._double_value("point_size_factor_percent"),
            point_opacity_percent=self._double_value('point_opacity_percent'),
        )

        local = scaled_sizes(proposed) if hasattr(self._active_plot_tab, 'prepare_measurement_edit') else set()
        # The editor rounds for display only. Untouched values retain all their
        # saved precision, including measurements temporarily shown as Mixed.
        values = {field.name: (getattr(proposed, field.name) / pixels_per_unit(current, field.name)
                               if field.name in PIXEL_SIZES else getattr(proposed, field.name))
                  for field in fields(proposed)
                  if field.name in self._changed_setting_keys and field.name not in local}
        if 'axis_box_line_width' in values:
            values['show_axis'] = values['axis_box_line_width'] > 0
        if 'caption_margin_mm' in self._changed_setting_keys:
            values['caption_margin_mm'] = proposed.caption_margin_mm / pixels_per_unit(current, 'caption_margin_mm')
        return replace(current, **values)

    def figure_settings_preset_payload(self) -> dict:
        settings = self._settings_from_widget_values()
        payload = {"plot_settings": asdict(settings)}
        getter = getattr(self._active_plot_tab, 'figure_size_overrides', None)
        if getter is not None:
            payload['plot_sizes'] = getter()
            edits = {key: self._double_value(key) for key in self._changed_setting_keys & scaled_sizes(settings)}
            if edits:
                payload['measurements'] = {'values': edits, 'units': 'px'}
        return payload

    def apply_figure_settings_preset_payload(self, payload: dict) -> bool:
        if self._active_plot_tab is None or not isinstance(payload, dict):
            return False
        settings_payload = payload.get("plot_settings") if isinstance(payload.get("plot_settings"), dict) else payload
        if not isinstance(settings_payload, dict):
            return False
        field_names = {field.name for field in fields(FigurePlotSettings)}
        values = {key: value for key, value in settings_payload.items() if key in field_names}
        if not values:
            return False
        from FiguresArea.repository import FigureTabsRepository
        values.setdefault("layout_version", 1)
        settings = FigureTabsRepository.settings_from_payload(
            {**asdict(self._active_plot_tab.figure_settings()), **values}, figure_kind="plot",
        )
        self._active_plot_tab.apply_figure_settings(settings)
        restore = getattr(self._active_plot_tab, 'restore_size_overrides', None)
        if restore is not None:
            restore(payload.get('plot_sizes'))
        self._sync_figure_settings_from_active_tab()
        measurements = payload.get('measurements')
        if isinstance(measurements, dict) and hasattr(self._active_plot_tab, 'prepare_measurement_edit'):
            from FiguresArea.measurements import validated_sizes
            converted = {}
            for key, value in validated_sizes(measurements.get('values')).items():
                if measurements.get('units') != 'px':
                    # Earlier presets recorded mm/pt, including pin widths in pt.
                    value *= (max(settings.export_dpi, 36) / 72.0 if key == 'pin_line_width'
                              else pixels_per_unit(settings, key))
                converted[key] = value
                self._set_widget_value(key, value, output_pixels=True)
                self._changed_setting_keys.add(key)
            self._apply_figure_settings(measurement_values=converted)
        return True

    def _save_current_preset(self) -> None:
        if self._save_preset_callback is None or self._active_plot_tab is None:
            return
        label, ok = name_dialog.prompt_name(
            "Save Figure Settings Preset",
            accept_text='Save',
            existing_names=lambda: self._preset_labels,
            normalize=PresetRepository.label_key,
        )
        if not ok:
            return
        name = str(label).strip()
        if not name:
            return
        payload = self.figure_settings_preset_payload()
        payload["name"] = name
        if self._save_preset_callback(name, payload):
            self._show_status(f"Saved figure settings preset: {name}")

    def _load_preset_label(self, label: str) -> None:
        if self._load_preset_callback is None:
            return
        payload = self._load_preset_callback(label)
        if self.apply_figure_settings_preset_payload(payload or {}):
            self._show_status(f"Loaded figure settings preset: {label}")

    def _export_figure(self) -> None:
        if self._active_plot_tab is not None and hasattr(self._active_plot_tab, 'prepare_measurement_edit'):
            if self._changed_setting_keys & scaled_sizes(self._settings_from_widget_values()):
                self._measurement_completion = self._export_figure
                self._apply_figure_settings()
                return
        if self._active_plot_tab is None:
            QtWidgets.QMessageBox.information(
                self._widget,
                "No active figure",
                "Select a figure tab before exporting.",
            )
            return
        interactive_export = getattr(
            self._active_plot_tab, "export_interactively", None
        )
        if callable(interactive_export):
            self._operation = "export"
            self._refresh_action_buttons()
            try:
                interactive_export()
            except Exception as exc:  # noqa: BLE001 - keep export failures in the UI
                show_error(
                    self._widget,
                    "Export failed",
                    f"Could not open animation export:\n{exc}",
                )
            finally:
                self._operation = None
                self._refresh_action_buttons()
            return
        self._operation = "export"
        self._refresh_action_buttons()
        destination = self._ask_export_destination()
        if destination is None:
            self._operation = None
            self._refresh_action_buttons()
            return
        activity = (
            self._activity_manager.progress(
                "Preparing figure export…", value=0, total=100
            )
            if self._activity_manager is not None
            else None
        )

        def report_progress(message: str, value: int) -> None:
            if activity is not None:
                activity.update(message=message, value=value, total=100)

        requires_apply = self._settings_unapplied
        try:
            if requires_apply:
                settings = self._settings_from_widget_values()
                if activity is None:
                    self._active_plot_tab.apply_figure_settings(settings)
                else:
                    self._active_plot_tab.apply_figure_settings(
                        settings,
                        progress_callback=lambda message, value: report_progress(
                            message, round(value * 0.45)
                        ),
                    )
                self._sync_figure_settings_from_active_tab()
            export_async = getattr(self._active_plot_tab, "export_figure_async", None)
            if callable(export_async):
                self._export_future = export_async(destination)
                if self._export_future is not None:
                    self._export_activity = activity
                    if activity is not None:
                        activity.update(message="Exporting figure…", value=0, total=0)
                    self._export_timer.start()
                    return
            if activity is None:
                self._active_plot_tab.export_figure(destination)
            else:
                export_progress = report_progress
                if requires_apply:
                    export_progress = lambda message, value: report_progress(
                        message, 45 + round(value * 0.55)
                    )
                self._active_plot_tab.export_figure(
                    destination,
                    progress_callback=export_progress,
                )
        except Exception as exc:
            if activity is not None:
                activity.retain_failed(f"Figure export failed: {exc}")
            show_error(
                self._widget,
                "Export failed",
                f"Could not export figure:\n{exc}",
            )
            return
        else:
            self._show_status(f"Exported figure to {destination}")
        finally:
            if self._export_future is None:
                if activity is not None:
                    activity.finish()
                self._operation = None
                self._refresh_action_buttons()

    def _poll_export(self) -> None:
        if self._export_future is None or not self._export_future.done():
            return
        future, self._export_future = self._export_future, None
        activity, self._export_activity = self._export_activity, None
        self._export_timer.stop()
        try:
            result = future.result()
            self._show_status(f"Exported figure to {result['export']}")
        except Exception as error:
            if activity is not None:
                activity.retain_failed(f"Figure export failed: {error}")
            self._show_status(f"Figure export failed: {error}")
        finally:
            if activity is not None:
                activity.finish()
            self._operation = None
            self._refresh_action_buttons()

    def shutdown(self) -> None:
        self._cancel_measurement_edit()
        self._export_timer.stop()
        if self._export_future is not None:
            self._export_future.cancel()
            self._export_future = None
        if self._export_activity is not None:
            self._export_activity.finish()
            self._export_activity = None

    def _wire_parameter_change_tracking(self) -> None:
        for key, widget in self._figure_setting_widgets.items():
            if key.startswith('unit_'):
                continue
            changed = lambda *_args, name=key: self._mark_settings_unapplied(name)
            if isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
                widget.valueChanged.connect(changed)
                if isinstance(widget, MeasurementSpinBox):
                    widget.mixedEdited.connect(changed)
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.toggled.connect(changed)
            elif isinstance(widget, QtWidgets.QComboBox):
                widget.currentIndexChanged.connect(changed)

    def _mark_settings_unapplied(self, key: str) -> None:
        self._changed_setting_keys.add(key)
        self._update_auto_values()
        if self._active_plot_tab is not None:
            self._settings_unapplied = True
            self._refresh_action_buttons()

    def _refresh_action_buttons(self) -> None:
        has_plot = self._active_plot_tab is not None
        for name in ('tree_figure_parameters', 'tree_title_parameters', 'tree_legend_parameters', 'tree_plot_parameters'):
            tree = self._widget.findChild(QtWidgets.QTreeWidget, name)
            if tree is not None:
                tree.setEnabled(has_plot and self._operation is None)
        apply_button = self._widget.findChild(
            QtWidgets.QPushButton, "button_apply_figure_settings"
        )
        if apply_button is not None:
            apply_button.setText("apply")
            apply_button.setEnabled(
                has_plot and self._settings_unapplied and self._operation is None
            )
        export_button = self._widget.findChild(
            QtWidgets.QPushButton, "button_export_figure"
        )
        if export_button is not None:
            export_button.setText("export")
            export_button.setEnabled(has_plot and self._operation is None)

    def _ask_export_destination(self) -> Path | None:
        custom_options = getattr(self._active_plot_tab, "export_file_options", None)
        options = (
            custom_options()
            if callable(custom_options)
            else self._matplotlib_export_options()
        )
        if not options:
            show_error(
                self._widget,
                "Export unavailable",
                "Matplotlib did not report any export formats.",
            )
            return None

        documents_dir = QtCore.QStandardPaths.writableLocation(
            QtCore.QStandardPaths.StandardLocation.DocumentsLocation
        )
        if not documents_dir:
            documents_dir = QtCore.QDir.homePath()
        custom_default = getattr(self._active_plot_tab, "default_export_format", None)
        default_format = (
            str(custom_default()).lower().lstrip(".")
            if callable(custom_default)
            else self._default_export_format(options)
        )
        suggested_name = f"{self._suggested_export_stem()}.{default_format}"
        filter_string = ";;".join(label for label, _formats in options)
        default_filter = self._filter_for_format(options, default_format) or options[0][0]
        selected_path, selected_filter = file_dialogs.get_save_file_name(
            self._widget,
            "Export Figure",
            str(Path(documents_dir) / suggested_name),
            filter_string,
            default_filter,
        )
        if not selected_path:
            return None

        target = Path(selected_path)
        if not target.suffix:
            selected_formats = self._formats_for_filter(options, selected_filter)
            target = target.with_suffix(f".{selected_formats[0] if selected_formats else default_format}")
        return target

    @staticmethod
    def _matplotlib_export_options() -> list[tuple[str, list[str]]]:
        initialize_plot_fonts()
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas

        supported = {
            str(file_format).lower().lstrip(".")
            for file_format in FigureCanvas.get_supported_filetypes()
        }
        options: list[tuple[str, list[str]]] = []
        for description, formats in _FIGURE_EXPORT_OPTIONS:
            available = [file_format for file_format in formats if file_format in supported]
            if not available:
                continue
            patterns = " ".join(f"*.{file_format}" for file_format in available)
            options.append((f"{description} ({patterns})", available))
        return options

    @staticmethod
    def _default_export_format(options: list[tuple[str, list[str]]]) -> str:
        if any("pdf" in formats for _label, formats in options):
            return "pdf"
        initialize_plot_fonts()
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas

        default = str(FigureCanvas.get_default_filetype() or "").lower().lstrip(".")
        if any(default in formats for _label, formats in options):
            return default
        return options[0][1][0]

    @staticmethod
    def _filter_for_format(options: list[tuple[str, list[str]]], file_format: str) -> str | None:
        return next((label for label, formats in options if file_format in formats), None)

    @staticmethod
    def _formats_for_filter(options: list[tuple[str, list[str]]], selected_filter: str) -> list[str]:
        return next((formats for label, formats in options if label == selected_filter), [])

    def _suggested_export_stem(self) -> str:
        if self._active_plot_tab is None:
            return "figure_export"
        title = str(self._active_plot_tab.widget.property("figureTitle") or "").strip()
        if not title:
            return "figure_export"
        for character in '<>:"/\\|?*':
            title = title.replace(character, "_")
        return title or "figure_export"

    def _output_dpi(self):
        return max(self._active_plot_tab.figure_settings().export_dpi, 36) if self._active_plot_tab is not None else 144

    def _double_value(self, key: str) -> float:
        widget = self._figure_setting_widgets[key]
        return float(widget.value()) * self._units.factor(key, self._output_dpi()) if isinstance(widget, QtWidgets.QDoubleSpinBox) else 0.0

    def _int_value(self, key: str) -> int:
        widget = self._figure_setting_widgets[key]
        return self._double_value(key) if key in FONT_SIZES else (int(widget.value()) if isinstance(widget, QtWidgets.QSpinBox) else 0)

    def _checked_value(self, key: str) -> bool:
        widget = self._figure_setting_widgets[key]
        return bool(widget.isChecked()) if isinstance(widget, QtWidgets.QCheckBox) else False

    def _combo_value(self, key: str) -> str:
        widget = self._figure_setting_widgets[key]
        return str(widget.currentData()) if isinstance(widget, QtWidgets.QComboBox) else ""

    def _wire_dynamic_setting_states(self) -> None:
        for key in ("rows", "columns"):
            widget = self._figure_setting_widgets.get(key)
            if isinstance(widget, QtWidgets.QSpinBox):
                widget.valueChanged.connect(self._update_dynamic_setting_states)
        for key in ("main_title_show", "subtitle_show", "legend_show", "main_caption_show", "subplot_caption_show"):
            widget = self._figure_setting_widgets.get(key)
            if isinstance(widget, QtWidgets.QCheckBox):
                widget.toggled.connect(self._update_dynamic_setting_states)
        for key in ("layout_mode", "grid_mode", "legend_side", "legend_scale_side"):
            widget = self._figure_setting_widgets.get(key)
            if isinstance(widget, QtWidgets.QComboBox):
                widget.currentIndexChanged.connect(self._update_dynamic_setting_states)

    def _update_dynamic_setting_states(self) -> None:
        self._set_setting_enabled("height_mm", self._combo_value_or_default("layout_mode", "custom") != "compact")
        rows = self._int_value_or_default("rows", 1)
        columns = self._int_value_or_default("columns", 1)
        self._set_setting_enabled("subplot_margin_mm", rows > 1 or columns > 1)
        self._set_setting_enabled('align_plots', rows > 1 or columns > 1)
        grid_mode = self._combo_value_or_default("grid_mode", "off")
        grid_enabled = grid_mode in {"lines", "map"}
        map_enabled = grid_mode == "map"
        for key in ("grid_line_width", "grid_cell_size"):
            self._set_setting_enabled(key, grid_enabled)
        for key in ("tick_label_size", "tick_label_margin_pt"):
            self._set_setting_enabled(key, map_enabled)
        main_title_enabled = self._checked_value_or_default("main_title_show", False)
        for key in ("main_title_location", "main_title_alignment", "main_title_margin_mm", "main_title_font", "main_title_size"):
            self._set_setting_enabled(key, main_title_enabled)
        subtitle_enabled = self._checked_value_or_default("subtitle_show", False)
        for key in ("subtitle_location", "subtitle_alignment", "subtitle_margin_mm", "subtitle_font", "subtitle_size"):
            self._set_setting_enabled(key, subtitle_enabled)
        alignment = self._figure_setting_widgets["legend_alignment"]
        side = self._combo_value("legend_side")
        side = "bottom" if side == "auto" else side
        labels = ("left", "center", "right") if side in {"top", "bottom"} else ("top", "middle", "bottom")
        for index, label in enumerate(labels):
            alignment.setItemText(index, label)
        legend_enabled = self._checked_value_or_default("legend_show", False)
        for key in (
            "legend_scope",
            "legend_side",
            "legend_inside",
            "legend_alignment",
            "legend_include_point_color",
            "legend_include_border_color",
            "legend_font_size",
            "legend_marker_size",
            "legend_columns",
            "legend_frame",
            "legend_gradient_length_percent",
            "legend_gradient_thickness",
            "legend_gradient_show_label",
            "legend_gradient_tick_count",
            "legend_gradient_show_tick_labels",
            "legend_margin_mm",
        ):
            self._set_setting_enabled(key, legend_enabled)
        scale_enabled = self._checked_value_or_default("legend_scale_show", False)
        for key in self._figure_setting_widgets:
            if key.startswith(('legend_scale_', 'legend_gradient_')) and key != 'legend_scale_show':
                self._set_setting_enabled(key, scale_enabled)
        for key in ('legend_font_size', 'legend_frame', 'legend_include_point_color', 'legend_include_border_color'):
            self._set_setting_enabled(key, legend_enabled or scale_enabled)
        alignment = self._figure_setting_widgets['legend_scale_alignment']
        labels = ('left', 'center', 'right') if self._combo_value('legend_scale_side') in {'top', 'bottom'} else ('top', 'middle', 'bottom')
        for index, label in enumerate(labels):
            alignment.setItemText(index, label)
        main_caption_enabled = self._checked_value_or_default("main_caption_show", False)
        for key in ("main_caption_font", "main_caption_size", "main_caption_justify", "main_caption_line_spacing"):
            self._set_setting_enabled(key, main_caption_enabled)
        subplot_caption_enabled = self._checked_value_or_default("subplot_caption_show", False)
        for key in ("subplot_caption_alignment", "subplot_caption_font", "subplot_caption_size", "subplot_caption_line_spacing", "caption_margin_mm"):
            self._set_setting_enabled(key, subplot_caption_enabled)

    def _set_setting_enabled(self, key: str, enabled: bool) -> None:
        widget = self._figure_setting_widgets.get(key)
        if widget is not None:
            widget.setEnabled(enabled)

    def _int_value_or_default(self, key: str, default: int) -> int:
        widget = self._figure_setting_widgets.get(key)
        return int(widget.value()) if isinstance(widget, QtWidgets.QSpinBox) else default

    def _checked_value_or_default(self, key: str, default: bool) -> bool:
        widget = self._figure_setting_widgets.get(key)
        return bool(widget.isChecked()) if isinstance(widget, QtWidgets.QCheckBox) else default

    def _combo_value_or_default(self, key: str, default: str) -> str:
        widget = self._figure_setting_widgets.get(key)
        return str(widget.currentData()) if isinstance(widget, QtWidgets.QComboBox) else default

    def _font_items(self) -> list[tuple[str, str]]:
        return [(family, family) for family in self._available_fonts]
