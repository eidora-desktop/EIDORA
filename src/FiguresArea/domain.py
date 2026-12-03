from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


@dataclass(frozen=True)
class Figure:
    name: str
    figure_type: str


@dataclass(frozen=True)
class FigurePlotSettings:
    width_mm: float = 70.0
    height_mm: float = 70.0
    aspect_ratio: Literal["snapshot", "fit"] = "snapshot"
    layout_version: int = 2
    layout_mode: str = "custom"
    align_plots: bool = False
    plot_width_mm: float = 0.0
    plot_height_mm: float = 0.0
    # Minimum measured bands retained when converting a saved per-plot layout.
    # Order: left, right, top, bottom. New figures have no inherited bands.
    cell_content_padding_mm: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    cell_padding_mm: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    page_padding_mm: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    rows: int = 1
    columns: int = 1
    margin_mm: float = 0.0
    subplot_margin_mm: float = 0.0
    main_title_margin_mm: float = 0.0
    subtitle_margin_mm: float = 0.0
    legend_margin_mm: float = 0.0
    caption_margin_mm: float = 0.0
    export_dpi: int = 144
    show_axis: bool = False
    show_ticks: bool = False
    show_grid: bool = False
    axis_box_line_width: float = 0.0
    grid_mode: Literal["off", "lines", "map"] = "off"
    grid_line_width: float = 0.8
    # Number of reference-map cells along the full projection's longest side.
    grid_cell_size: float = 10.0
    tick_label_size: float = 10.0
    tick_label_margin_pt: float = 0.0
    point_size_factor_percent: float = 0.0
    # Zero retains each snapshot's point opacity; manual values are 1–100%.
    point_opacity_percent: float = 0.0
    point_size: float = 9.0
    point_border_width: float = 0.0
    point_size_override: bool = False
    main_title_show: bool = False
    main_title_location: Literal["top", "left", "right", "bottom"] = "top"
    main_title_alignment: Literal["left", "center", "right"] = "center"
    main_title_font: str = "DejaVu Sans"
    main_title_size: float = 14.0
    panel_labels_show: bool = False
    panel_label_size: float = 10.0
    panel_label_font: str = "DejaVu Sans"
    subtitle_show: bool = False
    subtitle_location: Literal["top", "left", "right", "bottom"] = "top"
    subtitle_alignment: Literal["left", "center", "right"] = "center"
    subtitle_font: str = "DejaVu Sans"
    subtitle_size: float = 10.0
    legend_show: bool = False
    legend_scope: Literal["auto", "global", "per_plot"] = "per_plot"
    legend_inside: bool = False
    legend_location: Literal[
        "upper right",
        "upper left",
        "lower right",
        "lower left",
        "center right",
        "center left",
        "upper center",
        "lower center",
    ] = "upper right"
    legend_include_point_color: bool = True
    legend_include_border_color: bool = True
    legend_include_shape: bool = True
    legend_font_size: float = 10.0
    legend_marker_size: float = 8.0
    legend_columns: int = 1
    legend_frame: bool = True
    legend_order: str = "categories_first"
    legend_scale_show: bool = False
    legend_scale_scope: str = "per_plot"
    legend_scale_inside: bool = False
    legend_scale_side: str = "right"
    legend_scale_alignment: str = "center"
    legend_scale_margin_mm: float = 2.0
    legend_gradient_length_percent: float = 100.0
    legend_gradient_thickness: float = 6.0
    legend_gradient_show_label: bool = True
    # Zero chooses readable tick density from the rendered scale length.
    legend_gradient_tick_count: int = 3
    legend_gradient_show_tick_labels: bool = True
    pins_visible: bool = True
    pin_size_factor_percent: float = 0.0
    pin_content: Literal["thumbnail", "text", "both"] = "both"
    pin_line_width: float = 1.5
    main_caption_show: bool = False
    main_caption_font: str = "DejaVu Sans"
    main_caption_size: float = 10.0
    main_caption_justify: bool = False
    main_caption_line_spacing: float = 1.25
    subplot_caption_show: bool = False
    subplot_caption_alignment: Literal["left", "center", "right", "justify"] = "center"
    subplot_caption_font: str = "DejaVu Sans"
    subplot_caption_size: float = 9.0
    subplot_caption_line_spacing: float = 1.25

    legend_side: Literal["", "auto", "left", "right", "top", "bottom"] = ""
    legend_alignment: Literal["start", "center", "end"] = "start"

    def __post_init__(self) -> None:
        object.__setattr__(self, "grid_cell_size", max(1.0, min(100.0, float(self.grid_cell_size))))
        # Retain the initial design dimensions as the style reference and
        # aspect fallback. Render-only sizing never rewrites these values.
        if self.plot_width_mm <= 0:
            object.__setattr__(self, "plot_width_mm", self.width_mm)
        if self.plot_height_mm <= 0:
            object.__setattr__(self, "plot_height_mm", self.height_mm)

    @property
    def legend_placement(self) -> tuple[str, str]:
        if self.legend_side == "auto":
            return "bottom", self.legend_alignment
        if self.legend_side:
            return self.legend_side, self.legend_alignment
        vertical, horizontal = self.legend_location.split()
        if horizontal == "center":
            return ("top" if vertical == "upper" else "bottom"), "center"
        return horizontal, {"upper": "start", "center": "center", "lower": "end"}[vertical]

    @property
    def subplot_size_mm(self) -> float:
        return self.plot_width_mm


FigureElementKind = Literal["main_title", "plot_title", "legend", "caption"]
FigureElementDirection = Literal["top", "left", "right", "bottom"]


@dataclass
class FigureElement:
    element_id: str
    kind: FigureElementKind
    direction: FigureElementDirection
    text: str
    source_cell: tuple[int, int] | None = None
    visible: bool = True
    font_family: str = "DejaVu Sans"
    font_size: float = 10.0
    alignment: str = "center"
    line_spacing: float = 1.25
    order: int = 0
    auto_text: bool = True
    caption_generated: bool = False
    rich_text: str | None = None
    legend_type: str = "all"
    source_cells: tuple[tuple[int, int], ...] = ()


@dataclass
class PlotCell:
    row: int
    column: int
    snapshot_path: str | None = None
    snapshot_label: str | None = None
    coordinates: list[tuple[float, float]] = field(default_factory=list)
    metadata_ids: list[int] = field(default_factory=list)
    metadata: Mapping[int, Mapping[str, str]] = field(default_factory=dict)
    render_state: dict[str, Any] = field(default_factory=dict)
    element_ids: list[str] = field(default_factory=list)
    size_overrides: dict[str, float] = field(default_factory=dict)
    # A migrated gap reserves layout space without drawing a plot or labels.
    reserved_only: bool = False
    data_ref: str | None = None
    point_count: int = 0
    # Transient identity of immutable data buffers; never serialized as settings.
    data_key: str = field(default="", repr=False, compare=False)
    data_sources: tuple = field(default=(), repr=False, compare=False)


@dataclass
class FigureComposition:
    settings: FigurePlotSettings = field(default_factory=FigurePlotSettings)
    plot_cells: dict[tuple[int, int], PlotCell] = field(default_factory=dict)
    figure_elements: dict[str, FigureElement] = field(default_factory=dict)
    selected_element_id: str | None = None
    next_element_number: int = 1

    def add_plot_cell(self, row: int, column: int) -> PlotCell:
        cell = PlotCell(row=row, column=column)
        self.plot_cells[(row, column)] = cell
        return cell

    def next_element_id(self, kind: FigureElementKind) -> str:
        element_id = f"{kind}_{self.next_element_number}"
        self.next_element_number += 1
        return element_id


@dataclass(frozen=True)
class SnapshotAnimationFrame:
    """One ordered snapshot frame in a manual animation."""

    frame_id: str
    label: str
    snapshot_path: str
    plot_overrides: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SlicerAnimationFrame:
    """One generated slicer window rendered from the animation base snapshot."""

    frame_id: str
    label: str
    slicer_preset_path: str  # Import provenance; rendering uses the captured selection below.
    column: str
    active_values: tuple[str, ...]
    range_start: str
    range_end: str
    plot_overrides: dict[str, Any] = field(default_factory=dict)


AnimationFrame = SnapshotAnimationFrame | SlicerAnimationFrame


AnimationRepeatStyle = Literal["from_start", "ping_pong", "play_once"]
AnimationExportQuality = Literal["highest", "high", "medium", "low"]


@dataclass(frozen=True)
class AnimationExportSettings:
    """Validated user choices for one animated GIF export."""

    destination: Path
    quality: AnimationExportQuality = "high"
    width: int = 1920
    height: int = 1080
    gif_dithering: bool = True


@dataclass(frozen=True)
class AnimationExportResult:
    """Completed animation export returned to the UI."""

    destination: Path
    bytes_written: int


@dataclass(frozen=True)
class AnimationPlaybackAdvance:
    """Result of advancing one animation timer step."""

    index: int
    direction: int
    finished: bool = False


@dataclass
class AnimationTimelineState:
    """Project-owned state for one unified animation tab."""

    frames: list[AnimationFrame] = field(default_factory=list)
    base_snapshot_path: str | None = None
    current_frame_id: str | None = None
    interval_ms: int = 150
    thumbnail_size: int = 48
    repeat_style: AnimationRepeatStyle = "from_start"
    thumbnails_dirty: bool = False
    pending_apply_frame_ids: set[str] = field(default_factory=set)
