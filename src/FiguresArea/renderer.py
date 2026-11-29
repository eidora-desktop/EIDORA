from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import tempfile
from typing import Any

import numpy as np

from DiscoveryArea.filters import (
    build_mask,
    filter_matching_from_state_payload,
    filters_from_state_payload,
    required_filter_columns,
)

from shared.plot_fonts import initialize_plot_fonts

initialize_plot_fonts()

from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib import font_manager
from matplotlib import image as mpimg
from matplotlib.backends.backend_agg import FigureCanvasAgg, RendererAgg
from matplotlib.legend import Legend
from matplotlib.lines import Line2D
from matplotlib.offsetbox import AnnotationBbox, HPacker, OffsetImage, TextArea, VPacker
from matplotlib.ticker import FixedFormatter, FixedLocator, NullFormatter
from matplotlib.textpath import TextToPath

from FiguresArea.appearance_units import diameter_pixels_to_matplotlib_area, pixels_to_points, signed_percent_to_scale
from FiguresArea.compact_metadata import CompactMetadata
from FiguresArea.measurements import output_measurements, plot_element, rounded_figure, whole_pixels
from FiguresArea.domain import FigureComposition, FigureElement, FigurePlotSettings, PlotCell


@dataclass(frozen=True)
class FigurePinGeometry:
    annotation_id: str
    cell: tuple[int, int]
    point_data: tuple[float, float]
    box_anchor_data: tuple[float, float]
    bbox_px: tuple[int, int, int, int]
    connector_start_px: tuple[float, float]
    connector_end_px: tuple[float, float]
    connector_color: Any
    connector_width: float
    xlim: tuple[float, float]
    ylim: tuple[float, float]


@dataclass(frozen=True)
class FigureLayoutMap:
    canvas_size_px: tuple[int, int]
    plot_rects_px: dict[tuple[int, int], tuple[int, int, int, int]] = field(default_factory=dict)
    element_rects_px: dict[str, tuple[int, int, int, int]] = field(default_factory=dict)
    pin_rects_px: dict[tuple[int, int], dict[str, tuple[int, int, int, int]]] = field(default_factory=dict)
    pin_anchor_points_px: dict[tuple[int, int], dict[str, tuple[float, float]]] = field(default_factory=dict)
    pin_box_anchor_points_px: dict[tuple[int, int], dict[str, tuple[float, float]]] = field(default_factory=dict)
    pin_geometries: dict[tuple[int, int], dict[str, FigurePinGeometry]] = field(default_factory=dict)
    plot_measurements: dict[tuple[int, int], dict[str, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class FigureRenderResult:
    figure: Figure
    layout_map: FigureLayoutMap


@dataclass(frozen=True)
class _CaptionRun:
    text: str
    bold: bool = False
    italic: bool = False


@dataclass(frozen=True)
class _LegendEntry:
    group: str
    label: str
    face_color: Any
    edge_color: Any
    marker: str
    edge_width: float = 0.0


class FigureMatplotlibRenderer:
    """Compile a FiguresArea composition into one authoritative Matplotlib figure."""

    _ELEMENT_BAND_MM = 12.0

    def __init__(self, *, point_cache=None, reuse_page: bool = False, partial_draw: bool = True) -> None:
        # Preview-only cache. Exports always construct ordinary vector artists.
        self._point_cache = point_cache
        from FiguresArea.data_repository import FigureDataCache
        self._data_cache = FigureDataCache()
        self._dataset_summaries = OrderedDict()
        self._reuse_page = reuse_page
        self._preview_figure = None
        self._preview_layout = None
        self._preview_cells = {}
        self._preview_pins = {}
        from FiguresArea.partial_page import PartialPage
        self._partial_page = PartialPage() if reuse_page and partial_draw else None
        self._preview_draw_keys = {}

    def discard_preview(self) -> None:
        """Retire the sole retained page, including partially built requests."""
        if self._preview_figure is not None:
            self._preview_figure.clear()
        self._preview_figure = None
        self._preview_layout = None
        self._preview_cells.clear()
        self._preview_pins.clear()
        self._preview_draw_keys.clear()
        if self._partial_page is not None:
            self._partial_page.clear()

    def draw_preview(self, result):
        figure = result.figure
        if self._partial_page is None:
            figure.canvas.draw()
            return {'partial': False, 'groups': len(figure.axes) + len(figure.texts) + len(figure.legends),
                    'pixels': math.prod(result.layout_map.canvas_size_px)}
        groups = []
        for axes in figure.axes:
            cell = self._axes_cell_from_label(axes.get_label())
            signature = self._preview_cells.get(cell)
            groups.append((('plot', cell), signature if signature is not None else object(), axes))
        for artist in list(figure.texts) + list(figure.legends):
            key = artist.get_gid()
            groups.append((('element', key), self._preview_draw_keys.get(key, object()), artist))
        return self._partial_page.draw(figure, self._preview_layout, groups)

    def finish_preview(self) -> None:
        """Keep artists/pixels, but release per-draw decoded data and callbacks."""
        if self._preview_figure is not None and self._point_cache is not None:
            for axes in self._preview_figure.axes:
                self._point_cache.release_data(axes)

    @staticmethod
    def _preview_cell_key(cell, settings):
        identity = cell.data_ref or cell.data_key
        if not identity and not len(cell.coordinates) and not cell.point_count:
            identity = "empty-cell"
        if not identity:
            return None  # Mutable/unidentified data must be rendered again.
        thumbnails = []
        pinboard = FigureMatplotlibRenderer._safe_dict(cell.render_state.get("pinboard"))
        annotations = pinboard.get("annotations")
        for pin in annotations if isinstance(annotations, list) else []:
            if not isinstance(pin, dict):
                continue
            path = str(pin.get("thumbnail_path") or "").strip()
            if path:
                try:
                    stat = Path(path).stat()
                    thumbnails.append((path, stat.st_mtime_ns, stat.st_size))
                except OSError:
                    thumbnails.append((path, None, None))
        return (identity, settings, json.dumps(cell.render_state, sort_keys=True), tuple(thumbnails))

    def export(
        self,
        composition: FigureComposition,
        path: Path,
        *,
        progress_callback: Callable[[str, int], None] | None = None,
    ) -> None:
        if self._reuse_page or self._point_cache is not None:
            # Preview artists contain Agg regions; exports must be fresh vectors.
            FigureMatplotlibRenderer().export(composition, path, progress_callback=progress_callback)
            return
        if progress_callback is not None:
            progress_callback("Building figure for export…", 10)
        figure = self.build(composition).figure
        try:
            if progress_callback is not None:
                progress_callback("Writing figure export…", 55)
            # Keep a previous export intact until the new file is fully written.
            with tempfile.TemporaryDirectory(prefix=".eidora-export-", dir=path.parent) as directory:
                staged = Path(directory) / path.name
                figure.savefig(str(staged), dpi=max(int(composition.settings.export_dpi), 36))
                if staged.suffix.lower() == '.svg':
                    # Preserve vector coordinates, but expose the same output
                    # pixel dimensions as the editor and raster exports.
                    svg = staged.read_text(encoding='utf-8')
                    for name, size in (('width', figure.bbox.width), ('height', figure.bbox.height)):
                        pattern = rf'(<svg\b[^>]*\b{name}=")[^"]*'
                        svg = re.sub(pattern, lambda match: match[1] + f'{int(size)}px', svg, count=1)
                    staged.write_text(svg, encoding='utf-8')
                if progress_callback is not None:
                    progress_callback("Finalizing figure export…", 95)
                staged.replace(path)
        finally:
            figure.clear()
            self._data_cache.trim()
        if progress_callback is not None:
            progress_callback("Figure export complete", 100)

    def build(self, composition: FigureComposition) -> FigureRenderResult:
        composition = rounded_figure(composition)
        settings = composition.settings
        self._preview_draw_keys = {}
        cells = composition.plot_cells or {(0, 0): PlotCell(row=0, column=0)}
        # Shared for the lifetime of this figure, including deferred Agg draws.
        render_data = {}
        dpi = max(int(settings.export_dpi), 36)
        figure = self._preview_figure if self._reuse_page else None
        if figure is None:
            figure = Figure(figsize=(1 / dpi, 1 / dpi), dpi=dpi)
            FigureCanvasAgg(figure)
            if self._reuse_page:
                self._preview_figure = figure
        else:
            for artist in list(figure.texts) + list(figure.legends) + list(figure.artists):
                artist.remove()
            figure.set_dpi(dpi)
        from FiguresArea.page_layout import measure_page
        page = measure_page(self, composition, figure)
        if page.figure_elements is not None:
            composition = replace(composition, figure_elements=page.figure_elements)
        figure_width_in, figure_height_in = page.width, page.height
        legends = page.legends
        cells = {key: cells.get(key, PlotCell(*key)) for key in page.plots}
        layout_key = (dpi, page.width, page.height, tuple((key, rect[:4], cells[key].reserved_only) for key, rect in page.plots.items()))
        reuse_axes = self._reuse_page and layout_key == self._preview_layout
        if self._reuse_page and not reuse_axes:
            for axes in list(figure.axes):
                figure.delaxes(axes)
            self._preview_cells.clear()
            self._preview_pins.clear()
        old_axes = {self._axes_cell_from_label(axes.get_label()): axes for axes in figure.axes}
        next_cells = {}
        retained_pins = {}
        from FiguresArea.measurements import page_inches_for_pixels
        figure.set_size_inches(page_inches_for_pixels(figure_width_in, dpi),
                               page_inches_for_pixels(figure_height_in, dpi))
        figure.subplots_adjust(left=0, right=1, top=1, bottom=0, wspace=0, hspace=0)
        canvas_width_px = max(int(figure.bbox.width), 1)
        canvas_height_px = max(int(figure.bbox.height), 1)
        plot_rects: dict[tuple[int, int], tuple[int, int, int, int]] = {}
        pin_specs: dict[tuple[int, int], dict[str, dict[str, Any]]] = {}
        for (row, column), cell in sorted(cells.items()):
            left_in, bottom_in, width_in, height_in, plot_settings = page.plots[row, column]
            rect = [left_in / figure_width_in, bottom_in / figure_height_in,
                    width_in / figure_width_in, height_in / figure_height_in]
            if not cell.reserved_only:
                key = self._preview_cell_key(cell, plot_settings) if self._reuse_page else None
                axes = old_axes.get((row, column)) if reuse_axes else None
                unchanged = axes is not None and key is not None and key == self._preview_cells.get((row, column))
                if unchanged:
                    if self._point_cache is not None:
                        self._point_cache.bind_data(axes, self._point_collections_factory(axes, cell, plot_settings, render_data))
                    if (row, column) in self._preview_pins:
                        retained_pins[(row, column)] = self._preview_pins[(row, column)]
                else:
                    if axes is None:
                        axes = figure.add_axes(rect)
                    else:
                        axes.clear()
                    axes.set_label(f"plot:{row},{column}")
                    cell_pin_specs = self._render_plot_cell(axes, cell, plot_settings, render_data=render_data)
                    if cell_pin_specs:
                        pin_specs[(row, column)] = cell_pin_specs
                next_cells[(row, column)] = key
            left_px = int(round(rect[0] * canvas_width_px))
            right_px = int(round((rect[0] + rect[2]) * canvas_width_px))
            bottom_px = int(round(rect[1] * canvas_height_px))
            top_px = int(round((rect[1] + rect[3]) * canvas_height_px))
            plot_rects[(row, column)] = (
                left_px,
                canvas_height_px - top_px,
                max(right_px - left_px, 1),
                max(top_px - bottom_px, 1),
            )
        element_rects = self._render_elements(
            figure,
            composition,
            plot_rects,
            canvas_size_px=(canvas_width_px, canvas_height_px),
            plot_settings={key: value[4] for key, value in page.plots.items()},
        )
        for element_id, (element, legend, width_in, height_in) in legends.items():
            x, y = page.legend_origins[element_id]
            if self._partial_page is not None:
                legend.set_gid(element.element_id)
                effective_settings = page.plots[element.source_cell][4] if element.source_cell is not None else settings
                self._preview_draw_keys[element_id] = repr((effective_settings, element, self._legend_entries_for_element(element, composition)))
            legend.set_bbox_to_anchor((x / figure_width_in, y / figure_height_in), transform=figure.transFigure)
            element_rects[element_id] = (
                round(x * dpi), round((figure_height_in - y - height_in) * dpi),
                math.ceil(width_in * dpi), math.ceil(height_in * dpi),
            )
        pin_geometries = self._pin_geometries_from_artists(
            figure,
            pin_specs,
            canvas_size_px=(canvas_width_px, canvas_height_px),
        )
        self._render_pin_connectors_from_geometry(figure, pin_geometries)
        pin_geometries.update(retained_pins)
        if self._reuse_page:
            self._preview_layout = layout_key
            self._preview_cells = next_cells
            self._preview_pins = pin_geometries
        pin_rects = {
            cell: {annotation_id: geometry.bbox_px for annotation_id, geometry in annotations.items()}
            for cell, annotations in pin_geometries.items()
        }
        pin_anchor_points = {
            cell: {annotation_id: geometry.connector_start_px for annotation_id, geometry in annotations.items()}
            for cell, annotations in pin_geometries.items()
        }
        pin_box_anchor_points = {
            cell: {
                annotation_id: self._data_point_to_canvas_px(figure, geometry.box_anchor_data, geometry.cell, plot_rects)
                for annotation_id, geometry in annotations.items()
            }
            for cell, annotations in pin_geometries.items()
        }
        return FigureRenderResult(
            figure=figure,
            layout_map=FigureLayoutMap(
                canvas_size_px=(canvas_width_px, canvas_height_px),
                plot_rects_px=plot_rects,
                element_rects_px=element_rects,
                pin_rects_px=pin_rects,
                pin_anchor_points_px=pin_anchor_points,
                pin_box_anchor_points_px=pin_box_anchor_points,
                pin_geometries=pin_geometries,
                plot_measurements={key: output_measurements(rect[4], rounded=settings.layout_version >= 2)
                                   for key, rect in page.plots.items()},
            ),
        )

    def _dataset_summary(self, cell, render_data):
        if cell.data_ref:
            cell.data_key = cell.data_ref
        requested_ids = set()
        annotations = self._safe_dict(cell.render_state.get("pinboard")).get("annotations")
        for annotation in annotations if isinstance(annotations, list) else []:
            if isinstance(annotation, dict):
                try:
                    requested_ids.add(int(annotation.get("metadata_id")))
                except (TypeError, ValueError):
                    pass
        identity = cell.data_ref or cell.data_key
        key = (identity, tuple(sorted(requested_ids)))
        summary = self._dataset_summaries.pop(key, None) if identity else None
        if summary is None:
            self._data_cache.hydrate(cell, render_data=render_data)
            coordinates = np.asarray(cell.coordinates, dtype=np.float64)
            limits = (self._axis_limits(coordinates[:, 0]), self._axis_limits(coordinates[:, 1])) if len(coordinates) else None
            valid_ids = requested_ids.intersection(map(int, cell.metadata_ids)) if requested_ids else set()
            summary = (limits, valid_ids)
        if identity:
            self._dataset_summaries[key] = summary
            while len(self._dataset_summaries) > 256:
                self._dataset_summaries.popitem(last=False)
        return summary

    def _render_plot_cell(self, axes, cell, settings, *, render_data=None):
        if render_data is None:
            render_data = {}
        limits, pin_ids = self._dataset_summary(cell, render_data)
        if limits is not None:
            camera = self._safe_dict(cell.render_state.get("camera"))
            axes.set_xlim(*self._camera_or_axis_limits(camera, "x", limits[0]))
            axes.set_ylim(*self._camera_or_axis_limits(camera, "y", limits[1]))
            create_collections = self._point_collections_factory(axes, cell, settings, render_data)
            if self._point_cache is None:
                create_collections()
            else:
                self._point_cache.add(axes, cell, settings, create_collections)
        axes.set_aspect("auto")
        axes.margins(0)
        self._apply_grid_mode(axes, settings)
        return self._render_pin_annotations(axes, cell, settings, metadata_ids=pin_ids)

    def _point_collections_factory(self, axes, cell, settings, render_data):
        def create_collections():
            # Called only on a cache miss, including changed overlapping content.
            self._data_cache.hydrate(cell, render_data=render_data)
            coordinates = np.asarray(cell.coordinates, dtype=np.float64)
            return self._render_points(axes, cell, settings, coordinates[:, 0], coordinates[:, 1])
        return create_collections

    def _render_points(self, axes, cell, settings, xs, ys):
        colors = self._point_colors_from_state(cell.render_state, cell.metadata_ids, cell.metadata)
        edge_colors, border_width = self._point_border_from_state(cell.render_state, cell.metadata_ids, cell.metadata, settings, axes.figure.dpi)
        markers = self._point_markers_from_state(cell.render_state, cell.metadata_ids, cell.metadata)
        point_size = self._point_size_from_state(cell.render_state, settings, axes.figure.dpi)
        scale = getattr(settings, "content_scale", 1.0)
        point_size *= scale ** 2
        border_width *= scale
        colors = np.asarray(colors)
        edge_colors = np.asarray(edge_colors)
        collections = []
        if markers is None:
            collections.append(axes.scatter(
                xs,
                ys,
                s=point_size,
                c=colors,
                linewidths=border_width,
                edgecolors=edge_colors if border_width > 0 else "none",
            ))
        else:
            for marker in dict.fromkeys(markers):
                indices = np.asarray(markers) == marker
                collections.append(axes.scatter(
                    xs[indices],
                    ys[indices],
                    s=point_size,
                    c=colors[indices],
                    marker=marker,
                    linewidths=border_width,
                    edgecolors=edge_colors[indices] if border_width > 0 else "none",
                ))
        return collections

    @staticmethod
    def _subplot_margin_inches(settings: FigurePlotSettings) -> float:
        return FigureMatplotlibRenderer._margin_mm_to_inches(getattr(settings, "subplot_margin_mm", 0.0))

    def _apply_grid_mode(self, axes: Any, settings: FigurePlotSettings) -> None:
        scale = getattr(settings, "content_scale", 1.0)
        grid_mode = str(getattr(settings, "grid_mode", "off") or "off").lower()
        if grid_mode not in {"off", "lines", "map"}:
            grid_mode = "off"
        axis_box_line_width = max(float(getattr(settings, "axis_box_line_width", 0.0)), 0.0) * scale
        show_axis_box = axis_box_line_width > 0.0
        grid_line_width = max(float(getattr(settings, "grid_line_width", 0.8)), 0.0) * scale
        if grid_mode == "off":
            axes.set_xticks([])
            axes.set_yticks([])
            axes.grid(False)
            if show_axis_box:
                axes.set_axis_on()
                axes.tick_params(
                    axis="both",
                    which="both",
                    bottom=False,
                    left=False,
                    labelbottom=False,
                    labelleft=False,
                    length=0.0,
                    width=0.0,
                )
            else:
                axes.set_axis_off()
            self._apply_axis_box(axes, visible=show_axis_box, line_width=axis_box_line_width)
            return

        xlim = axes.get_xlim()
        ylim = axes.get_ylim()
        cell_size_mm = self._grid_cell_size_mm(settings)
        tick_label_size = max(float(getattr(settings, "tick_label_size", 10)), 0.000001) * scale
        map_labels = grid_mode == "map"
        for axis, limits, axis_mm, horizontal in (
            (axes.xaxis, xlim, self._mm_to_inches(settings.width_mm) * 25.4, True),
            (axes.yaxis, ylim, self._mm_to_inches(settings.height_mm) * 25.4, False),
        ):
            start, end = limits
            units_per_mm = (end - start) / axis_mm
            cell_count = self._grid_cell_count(axis_mm, cell_size_mm)
            axis.set_major_locator(FixedLocator([
                start + index * cell_size_mm * units_per_mm
                for index in range(1, cell_count)
            ]))
            axis.set_major_formatter(NullFormatter())
            centers = []
            labels = []
            if map_labels:
                for index in range(cell_count):
                    cell_start_mm = index * cell_size_mm
                    visible_size_mm = min(cell_size_mm, axis_mm - cell_start_mm)
                    center_mm = cell_start_mm + visible_size_mm / 2
                    centers.append(start + center_mm * units_per_mm)
                    labels.append(str(index + 1) if horizontal else self._index_to_alpha_label(index))
            axis.set_minor_locator(FixedLocator(centers))
            axis.set_minor_formatter(FixedFormatter(labels) if map_labels else NullFormatter())
        axes.set_xlim(*xlim)
        axes.set_ylim(*ylim)
        axes.autoscale(enable=False)
        axes.set_axis_on()
        axes.set_axisbelow(True)
        self._apply_axis_box(axes, visible=show_axis_box, line_width=axis_box_line_width)
        axes.grid(True, which="major", alpha=0.4, linewidth=grid_line_width)
        tick_label_margin = max(float(getattr(settings, "tick_label_margin_pt", 0.0)), 0.0) * scale
        axes.tick_params(
            axis="both",
            which="major",
            bottom=True,
            left=True,
            labelbottom=False,
            labelleft=False,
            length=0.0,
            width=0.0,
        )
        axes.tick_params(
            axis="both",
            which="minor",
            bottom=True,
            left=True,
            labelbottom=map_labels,
            labelleft=map_labels,
            labelsize=tick_label_size,
            length=0.0,
            width=0.0,
            pad=tick_label_margin,
        )
        for tick_label in axes.get_xticklabels(minor=True):
            tick_label.set_horizontalalignment("center")
            tick_label.set_verticalalignment("top")
        for tick_label in axes.get_yticklabels(minor=True):
            tick_label.set_horizontalalignment("right")
            tick_label.set_verticalalignment("center")

    @staticmethod
    def _apply_axis_box(axes: Any, *, visible: bool, line_width: float) -> None:
        for spine in axes.spines.values():
            spine.set_visible(visible)
            spine.set_linewidth(line_width)

    def _render_elements(
        self,
        figure: Figure,
        composition: FigureComposition,
        plot_rects: dict[tuple[int, int], tuple[int, int, int, int]],
        *,
        canvas_size_px: tuple[int, int],
        plot_settings: dict | None = None,
    ) -> dict[str, tuple[int, int, int, int]]:
        element_rects: dict[str, tuple[int, int, int, int]] = {}
        for element in sorted(composition.figure_elements.values(), key=lambda item: item.order):
            if not element.visible or element.kind == "legend":
                continue
            text_count = len(figure.texts)
            local_settings = (plot_settings or {}).get(element.source_cell, composition.settings)
            element = plot_element(element, local_settings)
            scale = getattr(local_settings, "content_scale", 1.0)
            if composition.settings.layout_version >= 2:
                element = replace(element, font_size=whole_pixels(
                    element.font_size * figure.dpi / 72 * scale, local_settings, 'subtitle_size') * 72 / figure.dpi / scale)
            reference_width = None
            rect = self._element_rect(element, plot_rects, canvas_size_px, local_settings)
            if scale != 1.0 and element.source_cell in plot_rects:
                x, y, width, height = plot_rects[element.source_cell]
                reference_width = (local_settings.width_mm if element.direction in {"top", "bottom"} else local_settings.height_mm) / 25.4 * figure.dpi
                band = self._element_band_px_for_width(element, local_settings, width_px=round(reference_width)) * scale
                margin = self._element_margin_mm(element, local_settings) / 25.4 * figure.dpi * scale
                rect = {"top": (x, y - margin - band, width, band),
                        "bottom": (x, y + height + margin, width, band),
                        "left": (x - margin - band, y, band, height),
                        "right": (x + width + margin, y, band, height)}[element.direction]
                rect = tuple(round(value) for value in rect)
                if element.direction in {"left", "right"}:
                    reference_width = band / scale
                element = replace(element, font_size=element.font_size * scale)
            element_rects[element.element_id] = rect
            center_x, center_y, horizontal_alignment, vertical_alignment = self._text_anchor_for_element(
                element,
                rect,
                canvas_size_px,
            )
            if element.kind == "caption":
                self._render_caption_element(figure, element, rect, canvas_size_px,
                                             wrap_width_px=reference_width, content_scale=scale)
            else:
                figure.text(
                    center_x,
                    center_y,
                    element.text,
                    ha=horizontal_alignment,
                    va=vertical_alignment,
                    fontsize=max(float(element.font_size), 0.000001),
                    fontfamily=element.font_family,
                    rotation=self._text_rotation_for_element(element),
                )
            if self._partial_page is not None:
                for text in figure.texts[text_count:]:
                    text.set_gid(element.element_id)
                self._preview_draw_keys[element.element_id] = repr(element)
        return element_rects

    def _render_caption_element(
        self,
        figure: Figure,
        element: FigureElement,
        rect: tuple[int, int, int, int],
        canvas_size_px: tuple[int, int],
        *,
        wrap_width_px: float | None = None,
        content_scale: float = 1.0,
    ) -> None:
        x, y, width, height = rect
        alignment = str(getattr(element, "alignment", "center") or "center")
        if alignment not in {"left", "center", "right", "justify"}:
            alignment = "center"
        text_alignment = "left" if alignment == "justify" else alignment
        font_size = max(float(element.font_size), 0.000001)
        lines = self._wrapped_caption_text_lines(
            self._caption_plain_text(element),
            width if wrap_width_px is None else round(wrap_width_px),
            font_size / content_scale,
            figure.dpi,
            element.font_family,
        )
        if not lines:
            return
        if alignment == "justify":
            lines = self._justified_caption_text_lines(lines, width, font_size, figure.dpi, element.font_family)
        line_height_px = self._caption_line_height_px_for_font_size(font_size, element, figure.dpi)
        text_height_px = len(lines) * line_height_px
        y_top = y + max((height - text_height_px) / 2.0, 0.0)
        if text_alignment == "left":
            x_anchor = float(x)
        elif text_alignment == "right":
            x_anchor = float(x + width)
        else:
            x_anchor = float(x) + (float(width) / 2.0)
        figure.text(
            x_anchor / canvas_size_px[0],
            1.0 - (y_top / canvas_size_px[1]),
            "\n".join(lines),
            ha=text_alignment,
            va="top",
            multialignment=text_alignment,
            fontsize=font_size,
            fontfamily=element.font_family,
            linespacing=max(float(getattr(element, "line_spacing", 1.25)), 0.1),
            transform=figure.transFigure,
        )

    def _create_legend(
        self, figure: Figure, element: FigureElement, composition: FigureComposition, width_in: float,
    ) -> Legend | None:
        handles, labels = self._legend_handles_for_element(element, composition)
        if not handles:
            return None
        settings = composition.settings
        font_size = max(float(settings.legend_font_size), 0.000001)
        columns = min(max(int(settings.legend_columns), 1), len(labels))
        font_family = font_manager.FontProperties().get_family()[0]
        # Give each column a readable line length, allowing the page to grow when needed.
        label_width = max(width_in * figure.dpi / columns, 8 * font_size * figure.dpi / 72)
        labels = [
            "\n".join(self._wrapped_caption_text_lines(label, label_width, font_size, figure.dpi, font_family))
            if self._caption_text_width_px(label, font_size, figure.dpi, font_family) > label_width
            else label
            for label in labels
        ]
        return figure.legend(
            handles,
            labels,
            loc="lower left",
            frameon=settings.legend_frame,
            fontsize=font_size,
            ncols=columns,
            borderaxespad=0.0,
            handlelength=1.2,
            handletextpad=0.5,
        )

    @staticmethod
    def _layout_legends(
        legends: list[tuple[FigureElement, Legend, float, float]],
        settings: FigurePlotSettings,
        width: float,
        height: float,
        bands: dict[str, float],
        dpi: int,
    ) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
        """Reserve each measured box relative to the lower left of its plot or plot grid."""
        side, alignment = settings.legend_placement
        horizontal_fraction, vertical_fraction = {
            "start": (0.0, 1.0), "center": (0.5, 0.5), "end": (1.0, 0.0),
        }[alignment]
        gap = max(settings.legend_margin_mm, 0.0) / 25.4
        # Keep the frame stroke and rounding inside the exported canvas.
        padding = max(1.0 / dpi, 1.0 / 72.0)
        reserved = bands.copy()
        origins = {}
        for element, _legend, legend_width, legend_height in legends:
            x = (width - legend_width) * horizontal_fraction
            y = (height - legend_height) * vertical_fraction
            if side == "left":
                x = -bands["left"] - gap - legend_width
            elif side == "right":
                x = width + bands["right"] + gap
            elif side == "top":
                y = height + bands["top"] + gap
            else:
                y = -bands["bottom"] - gap - legend_height
            origins[element.element_id] = (x, y)
            reserved["left"] = max(reserved["left"], -x + padding)
            reserved["right"] = max(reserved["right"], x + legend_width - width + padding)
            reserved["bottom"] = max(reserved["bottom"], -y + padding)
            reserved["top"] = max(reserved["top"], y + legend_height - height + padding)
        return reserved, origins

    @staticmethod
    def _caption_plain_text(element: FigureElement) -> str:
        return "".join(run.text for run in FigureMatplotlibRenderer._caption_runs(element)).strip() or str(element.text)

    @staticmethod
    def _caption_runs(element: FigureElement) -> list[_CaptionRun]:
        rich_text = str(getattr(element, "rich_text", "") or "").strip()
        if rich_text:
            parser = _RichTextRunParser(only_body=bool(re.search(r"<body\b", rich_text, flags=re.IGNORECASE)))
            parser.feed(rich_text)
            runs = parser.runs()
            if runs:
                return runs
        return [_CaptionRun(str(element.text))]

    @classmethod
    def _caption_line_count(cls, element: FigureElement, width_px: int, dpi: float, *, font_size: float | None = None) -> int:
        lines = cls._wrapped_caption_text_lines(
            cls._caption_plain_text(element),
            width_px,
            float(element.font_size) if font_size is None else font_size,
            dpi,
            element.font_family,
        )
        return max(len(lines), 1)

    @classmethod
    def _wrapped_caption_text_lines(
        cls,
        text: str,
        width_px: int | float,
        font_size: float,
        dpi: float,
        font_family: str,
    ) -> list[str]:
        max_width = max(float(width_px), 1.0)
        normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        if not normalized.strip():
            return []
        lines: list[str] = []
        for paragraph in normalized.split("\n"):
            words = paragraph.strip().split()
            if not words:
                lines.append("")
                continue
            current = words[0]
            for word in words[1:]:
                candidate = f"{current} {word}"
                if cls._caption_text_width_px(candidate, font_size, dpi, font_family) > max_width:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            lines.append(current)
        return lines

    @staticmethod
    def _caption_text_width_px(text: str, font_size: float, dpi: float, font_family: str) -> float:
        if not text:
            return 0.0
        try:
            prop = font_manager.FontProperties(family=font_family, size=max(float(font_size), 0.000001))
            width_pt, _height_pt, _descent_pt = TextToPath().get_text_width_height_descent(
                str(text),
                prop,
                ismath=False,
            )
            return max((float(width_pt) * max(float(dpi), 1.0)) / 72.0, 0.0)
        except Exception:
            return len(str(text)) * max(float(font_size), 0.000001) * 0.52 * max(float(dpi), 1.0) / 72.0

    @classmethod
    def _justified_caption_text_lines(
        cls,
        lines: list[str],
        width_px: int | float,
        font_size: float,
        dpi: float,
        font_family: str,
    ) -> list[str]:
        justified: list[str] = []
        max_width = max(float(width_px), 1.0)
        space_width = max(cls._caption_text_width_px(" ", font_size, dpi, font_family), 0.1)
        for index, line in enumerate(lines):
            words = line.split()
            if index == len(lines) - 1 or len(words) < 2:
                justified.append(line)
                continue
            current_width = cls._caption_text_width_px(" ".join(words), font_size, dpi, font_family)
            extra_spaces = max(int(round((max_width - current_width) / space_width)), 0)
            gaps = len(words) - 1
            base_extra, remainder = divmod(extra_spaces, gaps)
            pieces: list[str] = []
            for word_index, word in enumerate(words[:-1]):
                pieces.append(word)
                pieces.append(" " * (1 + base_extra + (1 if word_index < remainder else 0)))
            pieces.append(words[-1])
            justified.append("".join(pieces))
        return justified

    @staticmethod
    def _caption_line_height_px_for_font_size(font_size: float, element: FigureElement, dpi: float) -> float:
        line_spacing = max(float(getattr(element, "line_spacing", 1.25)), 0.1)
        return max(float(font_size), 0.000001) * line_spacing * max(float(dpi), 1.0) / 72.0

    @staticmethod
    def _text_anchor_for_element(
        element: FigureElement,
        rect: tuple[int, int, int, int],
        canvas_size_px: tuple[int, int],
    ) -> tuple[float, float, str, str]:
        x, y, width, height = rect
        alignment = str(getattr(element, "alignment", "center") or "center")
        if alignment not in {"left", "center", "right"}:
            alignment = "center"
        padding = 0.0
        if element.direction in {"left", "right"}:
            anchor_y = {
                "left": y + height - padding,
                "center": y + (height / 2.0),
                "right": y + padding,
            }[alignment]
            return (
                (x + (width / 2.0)) / canvas_size_px[0],
                1.0 - (anchor_y / canvas_size_px[1]),
                "center",
                {"left": "bottom", "center": "center", "right": "top"}[alignment],
            )
        anchor_x = {
            "left": x + padding,
            "center": x + (width / 2.0),
            "right": x + width - padding,
        }[alignment]
        return (
            anchor_x / canvas_size_px[0],
            1.0 - ((y + (height / 2.0)) / canvas_size_px[1]),
            alignment,
            "center",
        )

    def _element_rect(
        self,
        element: FigureElement,
        plot_rects: dict[tuple[int, int], tuple[int, int, int, int]],
        canvas_size_px: tuple[int, int],
        settings: FigurePlotSettings,
    ) -> tuple[int, int, int, int]:
        if element.source_cell is None:
            return self._global_element_rect(element, canvas_size_px, settings)
        source_rect = plot_rects[element.source_cell]
        x, y, width, height = source_rect
        band = self._element_band_px_for_width(element, settings, width_px=width if element.direction in {"top", "bottom"} else height)
        margin = self._element_margin_px(element, settings)
        if element.direction == "top":
            return x, max(y - margin - band, 0), width, band
        if element.direction == "bottom":
            return x, min(y + height + margin, canvas_size_px[1] - band), width, band
        if element.direction == "left":
            return max(x - margin - band, 0), y, band, height
        return min(x + width + margin, canvas_size_px[0] - band), y, band, height

    @staticmethod
    def _global_element_rect(
        element: FigureElement,
        canvas_size_px: tuple[int, int],
        settings: FigurePlotSettings,
    ) -> tuple[int, int, int, int]:
        width, height = canvas_size_px
        band = FigureMatplotlibRenderer._element_band_px_for_width(
            element,
            settings,
            width_px=width if element.direction in {"top", "bottom"} else height,
        )
        outer_margin = FigureMatplotlibRenderer._figure_margin_px(settings)
        if element.direction == "top":
            return 0, min(outer_margin, max(height - band, 0)), width, band
        if element.direction == "bottom":
            return 0, max(height - band - outer_margin, 0), width, band
        if element.direction == "left":
            return min(outer_margin, max(width - band, 0)), 0, band, height
        return max(width - band - outer_margin, 0), 0, band, height

    def _reserved_margins_inches(
        self,
        composition: FigureComposition,
        *,
        caption_width_in: float,
    ) -> dict[str, float]:
        margins = {"top": 0.0, "left": 0.0, "right": 0.0, "bottom": 0.0}
        for element in composition.figure_elements.values():
            if not element.visible or element.kind == "legend" or element.source_cell is not None:
                continue
            element_margin_mm = self._element_margin_mm(element, composition.settings)
            margins[element.direction] = max(
                margins[element.direction],
                self._element_band_inches_for_width(
                    element,
                    composition.settings,
                    width_in=caption_width_in,
                )
                + (element_margin_mm / 25.4),
            )
        return margins

    def _cell_element_bands_inches(
        self,
        composition: FigureComposition,
        *,
        caption_width_in: float,
    ) -> dict[str, float]:
        bands = {"top": 0.0, "left": 0.0, "right": 0.0, "bottom": 0.0}
        for element in composition.figure_elements.values():
            if not element.visible or element.kind == "legend" or element.source_cell is None:
                continue
            element_margin_mm = self._element_margin_mm(element, composition.settings)
            bands[element.direction] = max(
                bands[element.direction],
                self._element_band_inches_for_width(
                    element,
                    composition.settings,
                    width_in=caption_width_in,
                )
                + (element_margin_mm / 25.4),
            )
        return bands

    def _axis_decoration_bands_inches(
        self,
        settings: FigurePlotSettings,
    ) -> dict[str, float]:
        grid_mode = str(getattr(settings, "grid_mode", "off") or "off").lower()
        if grid_mode != "map":
            return {"top": 0.0, "left": 0.0, "right": 0.0, "bottom": 0.0}
        tick_label_size = max(float(getattr(settings, "tick_label_size", 10)), 0.000001)
        tick_label_margin = max(float(getattr(settings, "tick_label_margin_pt", 0.0)), 0.0)
        height_mm = self._mm_to_inches(settings.height_mm) * 25.4
        row_count = self._grid_cell_count(height_mm, self._grid_cell_size_mm(settings))
        max_y_chars = len(self._index_to_alpha_label(row_count - 1))
        pad_in = tick_label_margin / 72.0
        safety_in = 2.0 / 72.0
        bottom_in = (tick_label_size / 72.0) + pad_in + safety_in
        left_in = ((tick_label_size * max_y_chars) / 72.0) + pad_in + safety_in
        return {"top": 0.0, "left": left_in, "right": 0.0, "bottom": bottom_in}

    @staticmethod
    def _element_margin_mm(element: FigureElement, settings: FigurePlotSettings) -> float:
        if element.kind == "main_title":
            return float(getattr(settings, "main_title_margin_mm", 0.0))
        if element.kind == "plot_title":
            return float(getattr(settings, "subtitle_margin_mm", 0.0))
        if element.kind == "caption":
            return max(float(getattr(settings, "caption_margin_mm", 0.0)), 0.0)
        return 0.0

    @staticmethod
    def _text_rotation_for_element(element: FigureElement) -> float:
        if element.kind == "plot_title" and element.direction == "right":
            return 270.0
        if element.direction in {"left", "right"}:
            return 90.0
        return 0.0

    @staticmethod
    def _element_margin_px(
        element: FigureElement,
        settings: FigurePlotSettings,
    ) -> int:
        margin_in = FigureMatplotlibRenderer._element_margin_mm(element, settings) / 25.4
        dpi = max(float(settings.export_dpi), 1.0)
        return int(round(margin_in * dpi))

    @staticmethod
    def _element_band_px(element: FigureElement, settings: FigurePlotSettings) -> int:
        dpi = max(float(settings.export_dpi), 1.0)
        return max(int(round(FigureMatplotlibRenderer._element_band_inches(element, settings) * dpi)), 1)

    @staticmethod
    def _element_band_inches(element: FigureElement, settings: FigurePlotSettings) -> float:
        if element.kind in {"main_title", "plot_title"}:
            return max(float(element.font_size), 0.000001) / 72.0
        return FigureMatplotlibRenderer._ELEMENT_BAND_MM / 25.4

    @staticmethod
    def _element_band_px_for_width(
        element: FigureElement,
        settings: FigurePlotSettings,
        *,
        width_px: int,
    ) -> int:
        if element.kind != "caption":
            return FigureMatplotlibRenderer._element_band_px(element, settings)
        dpi = max(float(settings.export_dpi), 1.0)
        base_font_size = max(float(element.font_size), 0.000001)
        base_width_px = max(int(round(float(width_px))), 1)
        line_count = FigureMatplotlibRenderer._caption_line_count(element, base_width_px, dpi, font_size=base_font_size)
        height_px = line_count * FigureMatplotlibRenderer._caption_line_height_px_for_font_size(base_font_size, element, dpi)
        return max(int(math.ceil(height_px)), 1)

    @staticmethod
    def _element_band_inches_for_width(
        element: FigureElement,
        settings: FigurePlotSettings,
        *,
        width_in: float,
    ) -> float:
        if element.kind != "caption":
            return FigureMatplotlibRenderer._element_band_inches(element, settings)
        dpi = max(float(settings.export_dpi), 1.0)
        base_width_in = max(float(width_in), 0.01)
        base_width_px = max(int(round(base_width_in * dpi)), 1)
        base_font_size = max(float(element.font_size), 0.000001)
        line_count = FigureMatplotlibRenderer._caption_line_count(element, base_width_px, dpi, font_size=base_font_size)
        base_height_px = line_count * FigureMatplotlibRenderer._caption_line_height_px_for_font_size(base_font_size, element, dpi)
        return max(base_height_px / dpi, 1.0 / dpi)

    @staticmethod
    def _figure_margin_px(settings: FigurePlotSettings) -> int:
        margin_in = FigureMatplotlibRenderer._margin_mm_to_inches(getattr(settings, "margin_mm", 0.0))
        dpi = max(float(settings.export_dpi), 1.0)
        return max(int(round(margin_in * dpi)), 0)

    @staticmethod
    def _bounds(cells: dict[tuple[int, int], PlotCell]) -> tuple[int, int, int, int]:
        return (
            min(row for row, _column in cells),
            max(row for row, _column in cells),
            min(column for _row, column in cells),
            max(column for _row, column in cells),
        )

    def _legend_handles_for_element(
        self,
        element: FigureElement,
        composition: FigureComposition,
    ) -> tuple[list[Line2D], list[str]]:
        entries = self._legend_entries_for_element(element, composition)
        marker_size = max(float(getattr(composition.settings, "legend_marker_size", 8.0)), 0.000001)
        handles = [
            Line2D(
                [0],
                [0],
                marker=entry.marker,
                linestyle="none",
                label=entry.label,
                markerfacecolor=entry.face_color,
                markeredgecolor=entry.edge_color,
                markeredgewidth=max(float(entry.edge_width), 0.0) * getattr(composition.settings, "content_scale", 1.0),
                markersize=marker_size,
            )
            for entry in entries
        ]
        return handles, [entry.label for entry in entries]

    def _legend_entries_for_element(self, element: FigureElement, composition: FigureComposition) -> list[_LegendEntry]:
        if element.source_cell is None:
            cells = [composition.plot_cells[key] for key in sorted(composition.plot_cells)]
        else:
            cell = composition.plot_cells.get(element.source_cell)
            cells = [] if cell is None else [cell]
        entries: list[_LegendEntry] = []
        for cell in cells:
            entries.extend(self._legend_entries_for_cell(cell, composition.settings))
        deduped: list[_LegendEntry] = []
        seen: set[tuple[str, str, str, str, str]] = set()
        for entry in entries:
            key = (entry.group, entry.label, str(entry.face_color), str(entry.edge_color), entry.marker)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(entry)
        return deduped

    def _legend_entries_for_cell(self, cell: PlotCell, settings: FigurePlotSettings) -> list[_LegendEntry]:
        appearance = self._safe_dict(cell.render_state.get("appearance"))
        entries: list[_LegendEntry] = []
        if getattr(settings, "legend_include_point_color", True):
            entries.extend(self._color_legend_entries(appearance, "point_colors", "point color", fill=True))
        if getattr(settings, "legend_include_border_color", True):
            border = self._safe_dict(appearance.get("border"))
            try:
                edge_width = max(float(border.get("width", 1.0)), 0.6)
            except (TypeError, ValueError):
                edge_width = 1.0
            entries.extend(self._color_legend_entries(appearance, "border", "border color", fill=False, edge_width=edge_width))
        if getattr(settings, "legend_include_shape", True):
            entries.extend(self._shape_legend_entries(appearance))
        return entries

    def _color_legend_entries(
        self,
        appearance: dict[str, Any],
        key: str,
        group: str,
        *,
        fill: bool,
        edge_width: float = 0.0,
    ) -> list[_LegendEntry]:
        style = self._safe_dict(appearance.get(key))
        mapping = self._categorical_mapping_items(style)
        if not mapping:
            return []
        opacity_source = style if key == "border" else self._safe_dict(appearance.get("point"))
        opacity = self._clamped_float(opacity_source.get("opacity", 1.0), 0.0, 1.0, 1.0)
        entries: list[_LegendEntry] = []
        for label, color in mapping:
            rgba = to_rgba(str(color), opacity)
            entries.append(
                _LegendEntry(
                    group=group,
                    label=str(label),
                    face_color=rgba if fill else (1.0, 1.0, 1.0, 0.25),
                    edge_color=rgba,
                    marker="o",
                    edge_width=edge_width,
                )
            )
        return entries

    def _shape_legend_entries(self, appearance: dict[str, Any]) -> list[_LegendEntry]:
        style = self._safe_dict(appearance.get("shape"))
        mapping = self._categorical_mapping_items(style)
        if not mapping:
            return []
        point_color = self._mapped_color(self._safe_dict(appearance.get("point_colors")), None, {}, "#2f6fed")
        opacity = self._clamped_float(self._safe_dict(appearance.get("point")).get("opacity", 1.0), 0.0, 1.0, 1.0)
        face_color = to_rgba(point_color, opacity)
        return [
            _LegendEntry(
                group="shape",
                label=str(label),
                face_color=face_color,
                edge_color=face_color,
                marker=self._matplotlib_marker(shape),
            )
            for label, shape in mapping
        ]

    @staticmethod
    def _categorical_mapping_items(style: dict[str, Any]) -> list[tuple[str, object]]:
        mapping = style.get("mapping")
        if not isinstance(mapping, dict) or not mapping:
            return []
        items = [(str(label), value) for label, value in mapping.items()]
        non_global = [(label, value) for label, value in items if label.lower() != "global"]
        return non_global or items

    @staticmethod
    def _mm_to_inches(value_mm: float) -> float:
        return max(float(value_mm), 0.000001) / 25.4

    @staticmethod
    def _margin_mm_to_inches(value_mm: float) -> float:
        return max(float(value_mm), 0.0) / 25.4

    @staticmethod
    def _grid_cell_count(axis_mm: float, cell_size_mm: float) -> int:
        # Round up only when at least a quarter of the last cell is visible.
        return min(math.floor(axis_mm / cell_size_mm + 0.75 + 1e-9), 2000)

    @staticmethod
    def _grid_cell_size_mm(settings: FigurePlotSettings) -> float:
        size = settings.grid_cell_size_mm
        return min(max(size, 0.001), 100000.0) if math.isfinite(size) else 10.0

    @staticmethod
    def _index_to_alpha_label(index: int) -> str:
        value = int(index)
        if value < 0:
            return "A"
        label = ""
        while True:
            value, remainder = divmod(value, 26)
            label = chr(ord("A") + remainder) + label
            if value == 0:
                break
            value -= 1
        return label

    def _point_size_from_state(self, state: dict[str, Any], settings: FigurePlotSettings, dpi: float) -> float:
        appearance = self._safe_dict(state.get("appearance"))
        point = self._safe_dict(appearance.get("point"))
        scale = signed_percent_to_scale(getattr(settings, "point_size_factor_percent", 0.0))
        try:
            size_px = max(float(point.get("size", settings.point_size)), 0.1)
        except (TypeError, ValueError):
            size_px = max(float(settings.point_size), 0.1)
        return diameter_pixels_to_matplotlib_area(size_px * scale, dpi)

    def _point_border_from_state(
        self,
        state: dict[str, Any],
        metadata_ids: list[int],
        metadata: dict[int, dict[str, str]],
        settings: FigurePlotSettings,
        dpi: float,
    ) -> tuple[list[tuple[float, float, float, float]], float]:
        from matplotlib.colors import to_rgba

        appearance = self._safe_dict(state.get("appearance"))
        border = self._safe_dict(appearance.get("border"))
        scale = signed_percent_to_scale(getattr(settings, "point_size_factor_percent", 0.0))
        try:
            width = pixels_to_points(max(float(border.get("width", 0.0)), 0.0) * scale, dpi)
        except (TypeError, ValueError):
            width = 0.0
        if width == 0.0:
            return [], width
        opacity = self._clamped_float(border.get("opacity", 1.0), 0.0, 1.0, 1.0)
        fallback = "#666666"
        base_color = self._mapped_color(border, metadata_ids[0] if len(metadata_ids) else None, metadata, fallback)
        if isinstance(metadata, CompactMetadata):
            edge_colors = self._compact_colors(border, metadata_ids, metadata, base_color, opacity)
        else:
            edge_colors = [to_rgba(self._mapped_color(border, metadata_id, metadata, base_color), opacity)
                           for metadata_id in metadata_ids]
        return self._apply_filtered_opacity(state, metadata_ids, metadata, edge_colors), width

    def _point_colors_from_state(
        self,
        state: dict[str, Any],
        metadata_ids: list[int],
        metadata: dict[int, dict[str, str]],
    ) -> list[tuple[float, float, float, float]]:
        from matplotlib.colors import to_rgba

        appearance = self._safe_dict(state.get("appearance"))
        point = self._safe_dict(appearance.get("point"))
        point_colors = self._safe_dict(appearance.get("point_colors"))
        opacity = self._clamped_float(point.get("opacity", 1.0), 0.0, 1.0, 1.0)
        base_color = self._mapped_color(point_colors, metadata_ids[0] if len(metadata_ids) else None, metadata, "#2f6fed")
        if isinstance(metadata, CompactMetadata):
            if str(point_colors.get("mode") or "categorical").lower() == "continuous":
                colors = np.tile(to_rgba(base_color, opacity), (len(metadata_ids), 1))
                colors = self._continuous_point_colors(point_colors, metadata_ids, metadata, colors, opacity)
            else:
                colors = self._compact_colors(point_colors, metadata_ids, metadata, base_color, opacity)
        else:
            colors = [to_rgba(base_color, opacity) for _ in metadata_ids]
            if str(point_colors.get("mode") or "categorical").lower() == "continuous":
                colors = self._continuous_point_colors(point_colors, metadata_ids, metadata, colors, opacity)
            else:
                for index, metadata_id in enumerate(metadata_ids):
                    colors[index] = to_rgba(self._mapped_color(point_colors, metadata_id, metadata, base_color), opacity)
        return self._apply_filtered_opacity(state, metadata_ids, metadata, colors)

    def _apply_filtered_opacity(self, state, metadata_ids, metadata, colors):
        filter_mask = self._filter_mask_from_state(state, metadata_ids, metadata)
        if filter_mask is None:
            return colors
        filtered_opacity = self._clamped_float(
            self._safe_dict(state.get("filters")).get("filtered_opacity", 1.0),
            0.0,
            1.0,
            1.0,
        )
        if isinstance(colors, np.ndarray):
            colors[~np.asarray(filter_mask, dtype=bool), 3] *= filtered_opacity
            return colors
        return [
            color if bool(filter_mask[index]) else (color[0], color[1], color[2], color[3] * filtered_opacity)
            for index, color in enumerate(colors)
        ]

    def _compact_colors(self, style, ids, metadata, fallback, opacity):
        column = str(style.get('resolved_column') or style.get('column') or 'Global')
        if column == 'Global':
            color = to_rgba(self._mapped_color(style, None, {}, fallback), opacity)
            return np.tile(color, (len(ids), 1))
        return metadata.map_values(column, ids, lambda value: to_rgba(
            self._mapped_color(style, 0, {0: {column: value}}, fallback), opacity))

    @staticmethod
    def _continuous_point_colors(
        point_colors: dict[str, Any],
        metadata_ids: list[int],
        metadata: dict[int, dict[str, str]],
        fallback_colors: list[tuple[float, float, float, float]],
        opacity: float,
    ) -> list[tuple[float, float, float, float]]:
        """Match Discovery's continuous snapshot gradient for numeric metadata."""
        column = str(point_colors.get("column") or "").strip()
        if not column:
            return fallback_colors
        if isinstance(metadata, CompactMetadata):
            def number(value):
                try:
                    result = float(value)
                    return result if math.isfinite(result) else np.nan
                except (TypeError, ValueError):
                    return np.nan
            values = metadata.map_values(column, metadata_ids, number)
            valid = np.isfinite(values)
            if not valid.any():
                return fallback_colors
            minimum, maximum = np.min(values[valid]), np.max(values[valid])
            ratio = (values[valid] - minimum) / max(maximum - minimum, 1e-9)
            start = np.asarray(to_rgba(str(point_colors.get('gradient_start') or '#3b82f6'), opacity))
            end = np.asarray(to_rgba(str(point_colors.get('gradient_end') or '#ef4444'), opacity))
            colors = np.asarray(fallback_colors).copy()
            colors[valid] = start + ratio[:, None] * (end - start)
            return colors
        values: list[float | None] = []
        for metadata_id in metadata_ids:
            try:
                value = float(metadata.get(metadata_id, {}).get(column, ""))
            except (TypeError, ValueError):
                value = None
            values.append(value if value is not None and math.isfinite(value) else None)
        finite_values = [value for value in values if value is not None]
        if not finite_values:
            return fallback_colors
        minimum, maximum = min(finite_values), max(finite_values)
        span = max(maximum - minimum, 1e-9)
        start = to_rgba(str(point_colors.get("gradient_start") or "#3b82f6"), opacity)
        end = to_rgba(str(point_colors.get("gradient_end") or "#ef4444"), opacity)
        colors = list(fallback_colors)
        for index, value in enumerate(values):
            if value is None:
                continue
            ratio = (value - minimum) / span
            colors[index] = tuple(start[channel] + (ratio * (end[channel] - start[channel])) for channel in range(4))
        return colors

    def _point_markers_from_state(
        self,
        state: dict[str, Any],
        metadata_ids: list[int],
        metadata: dict[int, dict[str, str]],
    ) -> list[str] | None:
        appearance = self._safe_dict(state.get("appearance"))
        shape = self._safe_dict(appearance.get("shape"))
        mapping = shape.get("mapping") if isinstance(shape.get("mapping"), dict) else {}
        if not mapping:
            return None
        column = str(shape.get("column") or "Global")
        default_shape = str(shape.get("default") or "circle")
        if column == "Global":
            marker = self._matplotlib_marker(mapping.get("Global") or mapping.get("global") or default_shape)
            return [marker for _ in metadata_ids]
        if isinstance(metadata, CompactMetadata):
            return metadata.map_values(column, metadata_ids, lambda value: self._matplotlib_marker(
                mapping.get(value) or mapping.get(str(value)) or mapping.get('(missing)') or default_shape))
        markers: list[str] = []
        for metadata_id in metadata_ids:
            value = metadata.get(metadata_id, {}).get(column, "")
            markers.append(self._matplotlib_marker(mapping.get(value) or mapping.get(str(value)) or mapping.get("(missing)") or default_shape))
        return markers

    def _render_pin_annotations(
        self,
        axes: Any,
        cell: PlotCell,
        settings: FigurePlotSettings,
        *, metadata_ids=None,
    ) -> dict[str, dict[str, Any]]:
        pin_specs: dict[str, dict[str, Any]] = {}
        if not bool(getattr(settings, "pins_visible", True)):
            return pin_specs
        options = self._safe_dict(cell.render_state.get("figure_options"))
        if "pins_visible" in options and not bool(options.get("pins_visible")):
            return pin_specs
        pinboard = self._safe_dict(cell.render_state.get("pinboard"))
        annotations = pinboard.get("annotations")
        if not isinstance(annotations, list) or not annotations:
            return pin_specs
        style = self._pin_style_for_settings(self._normalized_pin_style(self._safe_dict(pinboard.get("style"))), settings)
        if metadata_ids is None:
            metadata_ids = {int(value) for value in cell.metadata_ids}
        for annotation in annotations:
            if not isinstance(annotation, dict) or not bool(annotation.get("visible", True)):
                continue
            try:
                metadata_id = int(annotation.get("metadata_id"))
            except (TypeError, ValueError):
                continue
            if metadata_id not in metadata_ids:
                continue
            point = self._point_pair(annotation.get("point"))
            offset = self._point_pair(annotation.get("screen_offset"), fallback=(48.0, -36.0))
            if point is None or offset is None or not all(math.isfinite(value) for value in (*point, *offset)):
                continue
            annotation_id = str(annotation.get("annotation_id") or "").strip()
            offset = tuple(value * getattr(settings, "content_scale", 1.0) for value in offset)
            box_anchor = self._box_anchor_data_for_pin(axes, annotation, point=point, offset=offset)
            if not annotation_id or box_anchor is None:
                continue
            artist = self._render_single_pin_annotation(
                axes,
                annotation,
                point=point,
                box_anchor=box_anchor,
                style=style,
                settings=settings,
            )
            if artist is not None:
                pin_specs[annotation_id] = {
                    "artist": artist,
                    "axes": axes,
                    "annotation": annotation,
                    "point": point,
                    "box_anchor": box_anchor,
                    "style": style,
                    "settings": settings,
                }
        return pin_specs

    def _render_single_pin_annotation(
        self,
        axes: Any,
        annotation: dict[str, Any],
        *,
        point: tuple[float, float],
        box_anchor: tuple[float, float],
        style: dict[str, Any],
        settings: FigurePlotSettings,
    ) -> Any | None:
        dpi = max(float(settings.export_dpi), 1.0)
        box = self._pin_content_box(axes, annotation, style=style, settings=settings)
        offset_points = (0.0, 0.0)
        box_xy = box_anchor
        box_xycoords = "data"
        boxcoords = "offset points"
        box_alignment = (0.0, 1.0)
        connector_visible = bool(style.get("connector_visible", True))
        connector_color = str(style.get("connector_color") or "#333333")
        connector_width = pixels_to_points(self._clamped_float(style.get("connector_width", 1.5), 0.0, 1000000.0, 1.5), dpi) * getattr(settings, "content_scale", 1.0)
        if box is not None:
            box_visible = bool(style.get("box_visible", True))
            box_alpha = self._clamped_float(style.get("box_opacity", 0.96), 0.0, 1.0, 0.96) if box_visible else 0.0
            border_width = (
                pixels_to_points(self._clamped_float(style.get("border_width", 1.0), 0.0, 100.0, 1.0), dpi) * getattr(settings, "content_scale", 1.0)
                if box_visible
                else 0.0
            )
            ab = AnnotationBbox(
                box,
                box_xy,
                xybox=offset_points,
                xycoords=box_xycoords,
                boxcoords=boxcoords,
                box_alignment=box_alignment,
                frameon=box_visible,
                pad=0.35,
                fontsize=10.0 * getattr(settings, "content_scale", 1.0),
                bboxprops={
                    "facecolor": str(style.get("box_color") or "#f0f0f0"),
                    "edgecolor": str(style.get("border_color") or "#666666"),
                    "linewidth": border_width,
                    "alpha": box_alpha,
                }
                if box_visible
                else None,
                annotation_clip=False,
                zorder=20,
            )
            axes.add_artist(ab)
            ab._eidora_connector_visible = connector_visible
            ab._eidora_connector_color = connector_color
            ab._eidora_connector_width = connector_width
            return ab
        elif connector_visible and connector_width > 0:
            annotation_artist = axes.annotate(
                "",
                xy=point,
                xycoords="data",
                xytext=box_anchor,
                textcoords="data",
                annotation_clip=False,
                arrowprops={
                    "arrowstyle": "-",
                    "color": connector_color,
                    "linewidth": connector_width,
                    "shrinkA": 0.0,
                    "shrinkB": 0.0,
                },
                zorder=20,
            )
            return annotation_artist
        return None

    def _pin_content_box(
        self,
        axes: Any,
        annotation: dict[str, Any],
        *,
        style: dict[str, Any],
        settings: FigurePlotSettings,
    ) -> Any | None:
        dpi = max(float(settings.export_dpi), 1.0)
        font_size = self._scaled_pin_font_size(axes, style, settings)
        text = self._pin_text(annotation, style) if bool(style.get("text_visible", True)) else ""
        thumbnail = self._pin_thumbnail_box(axes, annotation, style=style, settings=settings)
        text_box = None
        pieces: list[Any] = []
        if thumbnail is not None:
            pieces.append(thumbnail)
        if text:
            text_box = TextArea(
                text,
                textprops={
                    "fontsize": font_size,
                    "fontfamily": str(style.get("font_family") or "Arial"),
                    "color": str(style.get("text_color") or "#222222"),
                },
            )
            pieces.append(text_box)
        if not pieces:
            return None
        if len(pieces) == 1:
            return pieces[0]
        position = str(style.get("thumbnail_position") or "left").lower()
        gap = pixels_to_points(6.0, dpi) * getattr(settings, "content_scale", 1.0)
        if position == "right":
            return HPacker(children=[text_box, thumbnail], align="top", pad=0, sep=gap)
        if position == "top":
            return VPacker(children=[thumbnail, text_box], align="left", pad=0, sep=gap)
        if position == "bottom":
            return VPacker(children=[text_box, thumbnail], align="left", pad=0, sep=gap)
        return HPacker(children=[thumbnail, text_box], align="top", pad=0, sep=gap)

    def _pin_thumbnail_box(
        self,
        axes: Any,
        annotation: dict[str, Any],
        *,
        style: dict[str, Any],
        settings: FigurePlotSettings,
    ) -> OffsetImage | None:
        if not bool(style.get("thumbnail_visible", False)):
            return None
        path_text = str(annotation.get("thumbnail_path") or "").strip()
        if not path_text:
            return None
        path = Path(path_text)
        if not path.exists():
            return None
        try:
            image = mpimg.imread(path)
        except (OSError, ValueError):
            return None
        thumbnail_size = self._scaled_pin_thumbnail_size_px(axes, style, settings)
        height = float(getattr(image, "shape", [thumbnail_size])[0] or thumbnail_size)
        width = float(getattr(image, "shape", [thumbnail_size, thumbnail_size])[1] or thumbnail_size)
        zoom = min(thumbnail_size / max(height, width, 1.0), getattr(settings, "content_scale", 1.0))
        imagebox = OffsetImage(image, zoom=zoom)
        return imagebox

    def _scaled_pin_thumbnail_size_px(self, axes: Any, style: dict[str, Any], settings: FigurePlotSettings) -> float:
        base_size = self._clamped_float(style.get("thumbnail_size", 96), 1.0, 1000.0, 96.0)
        base_size *= self._clamped_float(style.get("size_scale", 1.0), 0.05, 6.0, 1.0)
        axes_width_px, axes_height_px = self._axes_size_px(axes)
        scale = getattr(settings, "content_scale", 1.0)
        max_size = max(min(axes_width_px, axes_height_px) / scale * 0.32, 1.0)
        return min(base_size, max_size) * scale

    def _scaled_pin_font_size(self, axes: Any, style: dict[str, Any], settings: FigurePlotSettings) -> float:
        base_size = self._clamped_float(style.get("font_size", 11), 1.0, 200.0, 11.0)
        base_size *= self._clamped_float(style.get("size_scale", 1.0), 0.05, 6.0, 1.0)
        axes_width_px, axes_height_px = self._axes_size_px(axes)
        content_scale = getattr(settings, "content_scale", 1.0)
        scale = min(max(min(axes_width_px, axes_height_px) / content_scale / 220.0, 0.55), 1.0)
        return max(base_size * scale, 5.0) * content_scale

    def _pin_geometries_from_artists(
        self,
        figure: Figure,
        pin_specs: dict[tuple[int, int], dict[str, dict[str, Any]]],
        *,
        canvas_size_px: tuple[int, int],
    ) -> dict[tuple[int, int], dict[str, FigurePinGeometry]]:
        if not pin_specs:
            return {}
        canvas = figure.canvas if isinstance(figure.canvas, FigureCanvasAgg) else FigureCanvasAgg(figure)
        # Axes positions are explicit. AnnotationBbox.get_window_extent updates
        # its own layout using font metrics; measuring pins needs no point draw.
        renderer = canvas.get_renderer()
        canvas_width, canvas_height = canvas_size_px
        output: dict[tuple[int, int], dict[str, FigurePinGeometry]] = {}
        for cell, annotations in pin_specs.items():
            cell_geometries: dict[str, FigurePinGeometry] = {}
            for annotation_id, spec in annotations.items():
                artist = spec.get("artist")
                axes = spec.get("axes")
                point = self._point_pair(spec.get("point"))
                box_anchor = self._point_pair(spec.get("box_anchor"))
                if artist is None or axes is None or point is None or box_anchor is None:
                    continue
                try:
                    bbox = artist.get_window_extent(renderer)
                    point_display = axes.transData.transform(point)
                except Exception:
                    continue
                if bbox is None or not all(math.isfinite(float(value)) for value in bbox.bounds):
                    continue
                x0 = max(int(math.floor(float(bbox.x0))), 0)
                y0 = max(int(math.floor(float(canvas_height) - float(bbox.y1))), 0)
                x1 = min(int(math.ceil(float(bbox.x1))), int(canvas_width))
                y1 = min(int(math.ceil(float(canvas_height) - float(bbox.y0))), int(canvas_height))
                width = max(x1 - x0, 1)
                height = max(y1 - y0, 1)
                connector_start = (float(point_display[0]), float(canvas_height) - float(point_display[1]))
                style = self._safe_dict(spec.get("style"))
                settings = spec.get("settings")
                connector_end_display = self._pin_connector_target_display(
                    bounds=bbox,
                    anchor_x=float(point_display[0]),
                    anchor_y=float(point_display[1]),
                    mode=str(style.get("connector_target") or "box"),
                    snap=True,
                    thumb_position=str(style.get("thumbnail_position") or "none"),
                    thumb_size=self._scaled_pin_thumbnail_size_px(axes, style, settings),
                )
                connector_end = (float(connector_end_display[0]), float(canvas_height) - float(connector_end_display[1]))
                try:
                    xlim = tuple(float(value) for value in axes.get_xlim())
                    ylim = tuple(float(value) for value in axes.get_ylim())
                except Exception:
                    xlim = (0.0, 1.0)
                    ylim = (0.0, 1.0)
                cell_geometries[annotation_id] = FigurePinGeometry(
                    annotation_id=annotation_id,
                    cell=cell,
                    point_data=point,
                    box_anchor_data=box_anchor,
                    bbox_px=(x0, y0, width, height),
                    connector_start_px=connector_start,
                    connector_end_px=connector_end,
                    connector_color=str(style.get("connector_color") or "#333333"),
                    connector_width=pixels_to_points(
                        self._clamped_float(style.get("connector_width", 1.5), 0.0, 1000000.0, 1.5),
                        max(float(settings.export_dpi), 1.0),
                    ) * getattr(settings, "content_scale", 1.0),
                    xlim=(float(xlim[0]), float(xlim[1])),
                    ylim=(float(ylim[0]), float(ylim[1])),
                )
            if cell_geometries:
                output[cell] = cell_geometries
        return output

    def _render_pin_connectors_from_geometry(
        self,
        figure: Figure,
        pin_geometries: dict[tuple[int, int], dict[str, FigurePinGeometry]],
    ) -> None:
        axes_by_cell = {
            self._axes_cell_from_label(str(axes.get_label())): axes
            for axes in figure.axes
            if str(axes.get_label()).startswith("plot:")
        }
        for cell, annotations in pin_geometries.items():
            axes = axes_by_cell.get(cell)
            if axes is None:
                continue
            for geometry in annotations.values():
                target_data = axes.transData.inverted().transform(
                    (geometry.connector_end_px[0], figure.bbox.height - geometry.connector_end_px[1])
                )
                axes.add_line(
                    Line2D(
                        [geometry.point_data[0], float(target_data[0])],
                        [geometry.point_data[1], float(target_data[1])],
                        transform=axes.transData,
                        color=geometry.connector_color,
                        linewidth=geometry.connector_width,
                        zorder=19,
                        clip_on=False,
                    )
                )

    @staticmethod
    def _axes_cell_from_label(label: str) -> tuple[int, int] | None:
        if not label.startswith("plot:"):
            return None
        try:
            row, column = label.split(":", 1)[1].split(",", 1)
            return int(row), int(column)
        except (TypeError, ValueError, IndexError):
            return None

    @staticmethod
    def _pin_connector_target_display(
        *,
        bounds: Any,
        anchor_x: float,
        anchor_y: float,
        mode: str,
        snap: bool,
        thumb_position: str,
        thumb_size: float,
    ) -> tuple[float, float]:
        _ = snap
        left = float(getattr(bounds, "x0", 0.0))
        right = float(getattr(bounds, "x1", left))
        bottom = float(getattr(bounds, "y0", 0.0))
        top = float(getattr(bounds, "y1", bottom))
        mid_x = (left + right) * 0.5
        mid_y = (bottom + top) * 0.5
        target_x = mid_x
        target_y = mid_y
        normalized_mode = str(mode or "box").strip().lower()
        normalized_thumb = str(thumb_position or "none").strip().lower()
        if normalized_mode == "thumbnail" and normalized_thumb in {"left", "right", "top", "bottom"}:
            thumb_radius = min(max(float(thumb_size), 1.0) * 0.5, max(right - left, top - bottom) * 0.5)
            if normalized_thumb == "left":
                target_x, target_y = left + thumb_radius, mid_y
            elif normalized_thumb == "right":
                target_x, target_y = right - thumb_radius, mid_y
            elif normalized_thumb == "top":
                target_x, target_y = mid_x, top - thumb_radius
            elif normalized_thumb == "bottom":
                target_x, target_y = mid_x, bottom + thumb_radius
        dx = float(target_x) - float(anchor_x)
        dy = float(target_y) - float(anchor_y)
        if abs(dx) <= 1e-9 and abs(dy) <= 1e-9:
            return float(target_x), float(target_y)
        candidates: list[tuple[float, float, float]] = []
        if abs(dx) > 1e-9:
            for edge_x in (left, right):
                t = (edge_x - float(anchor_x)) / dx
                if t <= 0.0 or t > 1.0:
                    continue
                y_value = float(anchor_y) + (t * dy)
                if bottom - 1e-6 <= y_value <= top + 1e-6:
                    candidates.append((t, edge_x, y_value))
        if abs(dy) > 1e-9:
            for edge_y in (bottom, top):
                t = (edge_y - float(anchor_y)) / dy
                if t <= 0.0 or t > 1.0:
                    continue
                x_value = float(anchor_x) + (t * dx)
                if left - 1e-6 <= x_value <= right + 1e-6:
                    candidates.append((t, x_value, edge_y))
        if candidates:
            _t, hit_x, hit_y = min(candidates, key=lambda item: item[0])
            return float(hit_x), float(hit_y)
        return float(target_x), float(target_y)

    def _box_anchor_data_for_pin(
        self,
        axes: Any,
        annotation: dict[str, Any],
        *,
        point: tuple[float, float],
        offset: tuple[float, float],
    ) -> tuple[float, float] | None:
        box_anchor = self._point_pair(annotation.get("box_anchor"))
        if box_anchor is not None:
            return box_anchor
        point_display = axes.transData.transform(point)
        anchor_display = (float(point_display[0]) + float(offset[0]), float(point_display[1]) - float(offset[1]))
        try:
            anchor_data = axes.transData.inverted().transform(anchor_display)
        except Exception:
            return None
        if not all(math.isfinite(float(value)) for value in anchor_data):
            return None
        return float(anchor_data[0]), float(anchor_data[1])

    @staticmethod
    def _data_point_to_canvas_px(
        figure: Figure,
        point: tuple[float, float],
        cell: tuple[int, int],
        plot_rects: dict[tuple[int, int], tuple[int, int, int, int]],
    ) -> tuple[float, float]:
        axes = next((item for item in figure.axes if item.get_label() == f"plot:{cell[0]},{cell[1]}"), None)
        if axes is None:
            rect = plot_rects.get(cell, (0, 0, 1, 1))
            return float(rect[0]), float(rect[1])
        display = axes.transData.transform(point)
        return float(display[0]), float(figure.bbox.height) - float(display[1])

    @staticmethod
    def _axes_size_px(axes: Any) -> tuple[float, float]:
        bbox = axes.get_position()
        figure = axes.figure
        width_px = max(float(bbox.width) * float(figure.bbox.width), 1.0)
        height_px = max(float(bbox.height) * float(figure.bbox.height), 1.0)
        return width_px, height_px

    @staticmethod
    def _pin_text(annotation: dict[str, Any], style: dict[str, Any]) -> str:
        lines = annotation.get("lines")
        if not isinstance(lines, list):
            lines = []
        show_label = bool(style.get("show_label", True))
        show_value = bool(style.get("show_value", True))
        output: list[str] = []
        for line in lines:
            label, separator, value = str(line).partition("\t")
            if separator:
                pieces: list[str] = []
                if show_label and label:
                    pieces.append(label)
                if show_value and value:
                    pieces.append(value)
                text = " ".join(pieces)
            else:
                text = label if show_value or show_label else ""
            if text:
                output.append(text)
        return "\n".join(output)

    @staticmethod
    def _normalized_pin_style(style: dict[str, Any]) -> dict[str, Any]:
        defaults = {
            "thumbnail_visible": False,
            "box_visible": True,
            "connector_visible": True,
            "text_visible": True,
            "box_color": "#f0f0f0",
            "border_color": "#666666",
            "connector_color": "#333333",
            "text_color": "#222222",
            "box_opacity": 0.96,
            "border_width": 1.0,
            "connector_width": 1.5,
            "font_family": "Arial",
            "font_size": 11,
            "show_label": True,
            "show_value": True,
            "thumbnail_size": 96,
            "thumbnail_position": "left",
        }
        defaults.update(style)
        return defaults

    @staticmethod
    def _pin_style_for_settings(style: dict[str, Any], settings: FigurePlotSettings) -> dict[str, Any]:
        result = dict(style)
        result["size_scale"] = signed_percent_to_scale(getattr(settings, "pin_size_factor_percent", 0.0))
        result["thumbnail_visible"] = bool(getattr(settings, "pin_thumbnail_visible", True))
        result["connector_width"] = getattr(settings, "pin_line_width", result.get("connector_width", 1.5))
        return result

    @staticmethod
    def _point_pair(value: object, *, fallback: tuple[float, float] | None = None) -> tuple[float, float] | None:
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            try:
                return float(value[0]), float(value[1])
            except (TypeError, ValueError):
                return fallback
        return fallback

    @staticmethod
    def _matplotlib_marker(shape: object) -> str:
        return {
            "circle": "o",
            "square": "s",
            "diamond": "D",
            "triangle": "^",
            "pentagon": "p",
            "hexagon": "h",
            "octagon": "8",
        }.get(str(shape or "").strip().lower(), "o")

    def _mapped_color(
        self,
        point_colors: dict[str, Any],
        metadata_id: int | None,
        metadata: dict[int, dict[str, str]],
        fallback: str,
    ) -> str:
        mapping = point_colors.get("mapping") if isinstance(point_colors.get("mapping"), dict) else {}
        column = str(point_colors.get("resolved_column") or point_colors.get("column") or "Global")
        if column == "Global":
            return str(mapping.get("Global") or mapping.get("global") or self._palette_first(point_colors) or fallback)
        if metadata_id is None:
            return fallback
        value = metadata.get(metadata_id, {}).get(column, "")
        if value:
            return str(mapping.get(value) or self._palette_first(point_colors) or fallback)
        return str(mapping.get("(missing)") or self._palette_first(point_colors) or fallback)

    @staticmethod
    def _palette_first(point_colors: dict[str, Any]) -> str | None:
        palette = point_colors.get("palette")
        if isinstance(palette, list) and palette:
            return str(palette[0])
        return None

    def _filter_mask_from_state(
        self,
        state: dict[str, Any],
        metadata_ids: list[int],
        metadata: dict[int, dict[str, str]],
    ) -> list[bool] | None:
        filters = self._safe_dict(state.get("filters"))
        active = filters_from_state_payload(filters)
        columns, numeric_columns = required_filter_columns(active)
        text_values = {
            column: np.asarray(
                metadata.map_values(column, metadata_ids, lambda value: str(value))
                if isinstance(metadata, CompactMetadata) else
                [metadata.get(metadata_id, {}).get(column, "") for metadata_id in metadata_ids],
                dtype=str,
            )
            for column in columns
        }
        numeric_values = {}
        for column in numeric_columns:
            values = np.full(len(metadata_ids), np.nan, dtype=np.float32)
            for index, value in enumerate(text_values[column]):
                try:
                    values[index] = float(value)
                except (TypeError, ValueError):
                    pass
            numeric_values[column] = values
        filter_mask = build_mask(
            active,
            text_values,
            numeric_values,
            np.asarray(metadata_ids, dtype=np.int64),
            filter_matching_from_state_payload(filters),
        )
        mask = filter_mask.tolist() if filter_mask is not None else None
        slicer = self._safe_dict(state.get("slicer_selection"))
        slicer_column = str(slicer.get("column") or "").strip()
        slicer_values = slicer.get("values")
        if slicer_column and isinstance(slicer_values, list):
            active_values = {str(value) for value in slicer_values}
            matched_ids = slicer.get("matched_metadata_ids")
            if isinstance(matched_ids, list):
                slicer_mask = np.isin(metadata_ids, matched_ids).tolist()
            else:
                slicer_mask = (
                    metadata.map_values(slicer_column, metadata_ids, lambda value: value in active_values)
                    if isinstance(metadata, CompactMetadata) else [
                        metadata.get(metadata_id, {}).get(slicer_column, "") in active_values
                        for metadata_id in metadata_ids
                    ]
                )
            mask = (
                slicer_mask
                if mask is None
                else [
                    current and selected
                    for current, selected in zip(mask, slicer_mask, strict=True)
                ]
            )
        return mask

    @staticmethod
    def _axis_limits(values: list[float]) -> tuple[float, float]:
        if not len(values):
            return -0.5, 0.5
        low = float(np.min(values))
        high = float(np.max(values))
        if low == high:
            return low - 0.5, high + 0.5
        return low, high

    def _camera_or_axis_limits(self, camera: dict[str, Any], axis: str, values: list[float]) -> tuple[float, float]:
        try:
            low = float(camera.get(f"{axis}_min"))
            high = float(camera.get(f"{axis}_max"))
        except (TypeError, ValueError):
            return self._axis_limits(values)
        if high <= low:
            return self._axis_limits(values)
        return low, high

    @staticmethod
    def _safe_dict(value: object) -> dict[str, Any]:
        return dict(value) if isinstance(value, dict) else {}

    @staticmethod
    def _clamped_float(value: object, low: float, high: float, fallback: float) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return fallback
        return min(max(number, low), high)


class _RichTextRunParser(HTMLParser):
    _IGNORED_CONTAINER_TAGS = {"style", "script", "head", "title"}
    _IGNORED_EMPTY_TAGS = {"meta", "link"}

    def __init__(self, *, only_body: bool = False) -> None:
        super().__init__()
        self._only_body = only_body
        self._inside_body = not only_body
        self._runs: list[_CaptionRun] = []
        self._style_stack: list[tuple[bool, bool]] = [(False, False)]
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_name = tag.lower()
        if tag_name == "body":
            self._inside_body = True
            self._style_stack.append(self._style_stack[-1])
            return
        if tag_name in self._IGNORED_CONTAINER_TAGS:
            self._ignored_depth += 1
            self._style_stack.append(self._style_stack[-1])
            return
        if tag_name in self._IGNORED_EMPTY_TAGS:
            return
        if self._ignored_depth or not self._inside_body:
            self._style_stack.append(self._style_stack[-1])
            return
        if tag_name == "br":
            self._append_run("\n")
            return
        if tag_name in {"p", "div"}:
            self._append_run("\n")
        bold, italic = self._style_stack[-1]
        if tag_name in {"b", "strong"}:
            bold = True
        if tag_name in {"i", "em"}:
            italic = True
        style = dict(attrs).get("style") or ""
        if re.search(r"font-weight\s*:\s*(bold|[6-9]00)", style, flags=re.IGNORECASE):
            bold = True
        if re.search(r"font-style\s*:\s*(italic|oblique)", style, flags=re.IGNORECASE):
            italic = True
        self._style_stack.append((bold, italic))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_name = tag.lower()
        if self._ignored_depth or not self._inside_body or tag_name in self._IGNORED_EMPTY_TAGS:
            return
        if tag_name == "br":
            self._append_run("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_name = tag.lower()
        if len(self._style_stack) > 1:
            self._style_stack.pop()
        if tag_name == "body":
            self._inside_body = False
            return
        if self._ignored_depth:
            if tag_name in self._IGNORED_CONTAINER_TAGS:
                self._ignored_depth = max(self._ignored_depth - 1, 0)
            return
        if tag_name in {"p", "div"}:
            self._append_run("\n")

    def handle_data(self, data: str) -> None:
        if self._ignored_depth or not self._inside_body:
            return
        self._append_run(data)

    def runs(self) -> list[_CaptionRun]:
        compacted: list[_CaptionRun] = []
        previous_newline = False
        for run in self._runs:
            text = re.sub(r"[ \t\r\f\v]+", " ", run.text)
            if not text:
                continue
            if text == "\n":
                if previous_newline:
                    continue
                previous_newline = True
            else:
                previous_newline = False
            if compacted and compacted[-1].bold == run.bold and compacted[-1].italic == run.italic and compacted[-1].text != "\n" and text != "\n":
                compacted[-1] = _CaptionRun(compacted[-1].text + text, run.bold, run.italic)
            else:
                compacted.append(_CaptionRun(text, run.bold, run.italic))
        while compacted and compacted[0].text == "\n":
            compacted.pop(0)
        while compacted and compacted[-1].text == "\n":
            compacted.pop()
        return compacted

    def _append_run(self, text: str) -> None:
        if not text:
            return
        bold, italic = self._style_stack[-1]
        self._runs.append(_CaptionRun(text, bold, italic))
