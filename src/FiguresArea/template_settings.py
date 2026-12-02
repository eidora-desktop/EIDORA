from __future__ import annotations

from dataclasses import replace

from FiguresArea.domain import FigurePlotSettings


def saved_plot_defaults(figure_kind: str) -> FigurePlotSettings:
    """Frozen fallback values for existing documents and older partial presets."""

    kind = str(figure_kind).lower()
    if kind == "journal":
        return FigurePlotSettings(
            width_mm=85.0,
            height_mm=70.0,
            plot_width_mm=85.0,
            plot_height_mm=70.0,
            margin_mm=2.0,
            subplot_margin_mm=3.0,
            export_dpi=300,
            axis_box_line_width=0.0,
            grid_mode="off",
            grid_line_width=0.4,
            tick_label_size=8,
            tick_label_margin_pt=2.0,
            main_title_size=11,
            subtitle_size=9,
            legend_font_size=8,
            legend_marker_size=6.0,
            legend_frame=False,
            pin_line_width=0.8,
            main_caption_size=8,
            main_caption_line_spacing=1.15,
            subplot_caption_size=7,
            subplot_caption_line_spacing=1.15,
        )
    if kind == "presentation":
        return FigurePlotSettings(
            width_mm=160.0,
            height_mm=90.0,
            plot_width_mm=160.0,
            plot_height_mm=90.0,
            margin_mm=3.0,
            subplot_margin_mm=5.0,
            export_dpi=144,
            axis_box_line_width=0.0,
            grid_mode="off",
            grid_line_width=0.7,
            tick_label_size=13,
            tick_label_margin_pt=3.0,
            point_size_factor_percent=30.0,
            main_title_size=20,
            subtitle_size=16,
            legend_font_size=13,
            legend_marker_size=10.0,
            legend_frame=False,
            pin_line_width=1.3,
            main_caption_size=12,
            main_caption_line_spacing=1.2,
            subplot_caption_size=11,
            subplot_caption_line_spacing=1.2,
        )
    return FigurePlotSettings(grid_mode="off")


# All values below are output pixels. The conversion keeps the established
# renderer/storage contract separate from the new-document presets.
# Journal is a roughly 89 mm-wide print figure at 300 DPI: 30–32 px is
# 7.2–7.7 pt. Screen profiles use 16–18 px labels and a modest title hierarchy.
_STARTING_PROFILES = {
    'journal': dict(width=1050, height=800, margin=24, spacing=20,
                    title=42, subtitle=36, labels=28, legend=32, caption=28, grid=1,
                    gap=12, legend_gap=12, tick_gap=6, marker=20, bar=12, pin_line=1, box=1),
    'presentation': dict(width=1920, height=1080, margin=32, spacing=20,
                         title=30, subtitle=22, labels=16, caption=14, grid=1,
                         legend=18, gap=12, legend_gap=10, tick_gap=6, marker=10, bar=12, pin_line=1, box=1),
    'animation': dict(width=800, height=600, margin=16, spacing=16,
                      title=24, subtitle=20, labels=14, caption=12, grid=1,
                      legend=16, gap=8, legend_gap=8, tick_gap=4, marker=9, bar=10, pin_line=1, box=0),
}


def default_plot_settings(figure_kind: str) -> FigurePlotSettings:
    """Return a pixel-based starting profile, only for newly created figures."""
    from FiguresArea.measurements import pixels_per_unit
    kind = str(figure_kind).lower()
    settings = saved_plot_defaults(kind)
    profile = _STARTING_PROFILES.get(kind)
    if profile is None:
        return settings
    pixels = {
        'width_mm': profile['width'], 'height_mm': profile['height'],
        'margin_mm': profile['margin'], 'subplot_margin_mm': profile['spacing'],
        'main_title_size': profile['title'], 'subtitle_size': profile['subtitle'],
        'legend_font_size': profile['legend'], 'tick_label_size': profile['labels'],
        'panel_label_size': profile['labels'], 'main_caption_size': profile['caption'], 'subplot_caption_size': profile['caption'],
        'grid_line_width': profile['grid'],
        'axis_box_line_width': profile['box'],
        'main_title_margin_mm': profile['gap'], 'subtitle_margin_mm': profile['gap'],
        'legend_margin_mm': profile['legend_gap'], 'caption_margin_mm': profile['gap'],
        'tick_label_margin_pt': profile['tick_gap'],
        'legend_marker_size': profile['marker'], 'legend_gradient_thickness': profile['bar'],
        'legend_scale_margin_mm': profile['legend_gap'], 'pin_line_width': profile['pin_line'],
    }
    converted = {key: value / pixels_per_unit(settings, key) for key, value in pixels.items()}
    # Keep a generous map-label allowance in the initial style reference.
    # Rendering measures actual glyphs; profile setup stays free of Matplotlib.
    grid_mode = 'off' if kind == 'animation' else 'map'
    map_band_mm = ((converted['tick_label_size'] + converted['tick_label_margin_pt'] + 2) * 25.4 / 72
                   if grid_mode == 'map' else 0.0)
    return replace(settings, **converted,
        plot_width_mm=converted['width_mm'] - 2 * converted['margin_mm'] - map_band_mm,
        plot_height_mm=converted['height_mm'] - 2 * converted['margin_mm'] - map_band_mm,
        grid_mode=grid_mode, aspect_ratio='fit', point_size_factor_percent=0.0,
        align_plots=kind != 'journal',
        legend_frame=False, legend_columns=0, legend_gradient_length_percent=0, layout_mode='compact' if kind == 'journal' else 'comparison',
        legend_scope='auto', legend_scale_scope='auto', legend_side='auto', legend_scale_side='auto',
        legend_alignment='center', legend_gradient_tick_count=0, panel_labels_show=True,
        main_caption_line_spacing=1.2, subplot_caption_line_spacing=1.2, subplot_caption_alignment='left')
