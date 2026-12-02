"""Translate displayed output measurements to immutable plot design units."""
from __future__ import annotations

from dataclasses import replace
import math

# Values rendered in points except the explicitly named millimetre fields.
LOCAL_SIZES = frozenset({
    'axis_box_line_width', 'grid_line_width',
    'panel_label_size', 'tick_label_size', 'tick_label_margin_pt', 'subtitle_size', 'subtitle_margin_mm',
    'subplot_caption_size', 'caption_margin_mm', 'legend_font_size',
    'legend_marker_size', 'legend_margin_mm', 'legend_scale_margin_mm', 'legend_gradient_thickness', 'pin_line_width',
})
LEGEND_SIZES = frozenset({'legend_font_size', 'legend_marker_size', 'legend_margin_mm', 'legend_scale_margin_mm', 'legend_gradient_thickness'})
FONT_SIZES = frozenset({'panel_label_size', 'tick_label_size', 'subtitle_size', 'subplot_caption_size',
                        'legend_font_size', 'main_title_size', 'main_caption_size'})


MM_SIZES = frozenset({'width_mm', 'height_mm', 'margin_mm', 'subplot_margin_mm',
                      'main_title_margin_mm', 'subtitle_margin_mm', 'legend_margin_mm', 'legend_scale_margin_mm',
                      'caption_margin_mm'})
POINT_SIZES = FONT_SIZES | {'axis_box_line_width', 'grid_line_width',
                           'tick_label_margin_pt', 'legend_marker_size', 'legend_gradient_thickness'}
PIXEL_SIZES = MM_SIZES | POINT_SIZES | {'pin_line_width'}


def pixels_per_unit(settings, key):
    """Keep the saved rendering contract; all editor measurements are pixels."""
    dpi = max(settings.export_dpi, 36)
    if key in MM_SIZES:
        return dpi / 25.4
    if key in POINT_SIZES:
        return dpi / 72.0
    return 1.0


def page_inches_for_pixels(inches, dpi):
    # Agg truncates its buffer dimensions. Protect an integer pixel request
    # against the sub-pixel error introduced by mm/inch conversion.
    pixels = inches * dpi
    nearest = round(pixels)
    return math.nextafter(nearest / dpi, math.inf) if abs(pixels - nearest) < 1e-9 else inches


def scaled_sizes(settings):
    global_sizes = set()
    if settings.legend_show and settings.legend_scope in {'global', 'auto'}:
        global_sizes.update({'legend_marker_size', 'legend_margin_mm', 'legend_font_size'})
    if settings.legend_scale_show and settings.legend_scale_scope in {'global', 'auto'}:
        global_sizes.update({'legend_gradient_thickness', 'legend_scale_margin_mm', 'legend_font_size'})
    return LOCAL_SIZES - global_sizes


def measurement_scale(settings, key):
    """Legends keep their output size even when the surrounding plot shrinks."""
    return 1.0 if key in LEGEND_SIZES else getattr(settings, 'content_scale', 1.0)


def validated_sizes(values):
    if not isinstance(values, dict):
        return {}
    return {key: float(value) for key, value in values.items()
            if key in LOCAL_SIZES and isinstance(value, (float, int)) and not isinstance(value, bool)
            and math.isfinite(value) and (value >= 0 or key == 'subtitle_margin_mm')}


def plot_settings(settings, cell, *, preserve_bands=False):
    overrides = {key: value for key, value in validated_sizes(cell.size_overrides).items() if key in scaled_sizes(settings)}
    if not overrides:
        return settings
    from FiguresArea.composition_service import clear_inherited_bands
    proposed = replace(settings, **overrides)
    return proposed if preserve_bands else clear_inherited_bands(settings, proposed)


def plot_element(element, settings):
    # Free text elements retain the sizes chosen in their own editor.
    for prefix, key in (('plot_title_settings_', 'subtitle_size'), ('subplot_caption_settings_', 'subplot_caption_size')):
        if element.element_id.startswith(prefix):
            return replace(element, font_size=getattr(settings, key))
    return element


def whole_pixels(value, settings, key):
    """Final output sizes, with visible strokes and renderable text preserved."""
    rounded = math.copysign(math.floor(abs(value) + .5 + 1e-9), value)
    if key in FONT_SIZES:
        return max(int(rounded), math.ceil(pixels_per_unit(settings, key)))
    if key == 'legend_marker_size' or (key in {
            'axis_box_line_width', 'grid_line_width', 'pin_line_width'} and value > 0):
        return max(int(rounded), 1)
    return int(rounded)


def output_measurements(settings, *, rounded=True):
    values = {key: float(getattr(settings, key)) * measurement_scale(settings, key) * pixels_per_unit(settings, key)
              for key in LOCAL_SIZES}
    # Matplotlib enforces a one-point minimum for rendered text.
    for key in FONT_SIZES & values.keys():
        values[key] = max(pixels_per_unit(settings, key), values[key])
    return {key: whole_pixels(value, settings, key) for key, value in values.items()} if rounded else values


def rounded_figure(composition):
    """Round figure-level output sizes without rewriting the saved design."""
    settings = composition.settings
    if settings.layout_version < 2:
        return composition
    keys = PIXEL_SIZES - scaled_sizes(settings) - {'width_mm', 'height_mm'}
    values = {key: whole_pixels(getattr(settings, key) * pixels_per_unit(settings, key), settings, key)
              / pixels_per_unit(settings, key) for key in keys}
    elements = {key: (replace(element, font_size=whole_pixels(
        element.font_size * settings.export_dpi / 72, settings, 'main_title_size') * 72 / settings.export_dpi)
        if element.source_cell is None else element) for key, element in composition.figure_elements.items()}
    return replace(composition, settings=replace(settings, **values), figure_elements=elements)


def rounded_page(renderer, composition, figure):
    """Fit integer output measurements using the same solver as explicit edits.

    Only small layout values are copied; point/metadata buffers remain shared.
    Targets are chosen once, so fitting cannot repeatedly round and drift.
    """
    from FiguresArea.page_layout import _measure_page
    from FiguresArea.domain import PlotCell
    from FiguresArea.legend_groups import resolve_legends
    composition = resolve_legends(rounded_figure(composition))
    page = _measure_page(renderer, composition, figure)
    if composition.settings.layout_version < 2:
        return page
    cells = {key: replace(composition.plot_cells.get(key, PlotCell(*key)),
                          size_overrides=dict(composition.plot_cells[key].size_overrides)
                          if key in composition.plot_cells else {}) for key in page.plots}
    working = replace(composition, plot_cells=cells)
    keys = scaled_sizes(composition.settings)
    targets = {key: {name: value for name, value in output_measurements(rect[4]).items() if name in keys}
               for key, rect in page.plots.items()}
    text_targets = {key: whole_pixels(element.font_size * composition.settings.export_dpi / 72
                                     * page.plots[element.source_cell][4].content_scale,
                                     composition.settings, 'subtitle_size')
                    for key, element in composition.figure_elements.items()
                    if element.source_cell in page.plots and element.kind != 'legend'
                    and not element.element_id.startswith(('plot_title_settings_', 'subplot_caption_settings_'))}
    for _ in range(40):
        error = 0.0
        for key, sizes in targets.items():
            effective = page.plots[key][4]
            actual = output_measurements(effective, rounded=False)
            for name, desired in sizes.items():
                error = max(error, abs(actual[name] - desired))
                cells[key].size_overrides[name] = desired / (measurement_scale(effective, name) * pixels_per_unit(effective, name))
        for key, desired in text_targets.items():
            element = working.figure_elements[key]
            scale = page.plots[element.source_cell][4].content_scale
            actual = element.font_size * composition.settings.export_dpi / 72 * scale
            error = max(error, abs(actual - desired))
            working.figure_elements[key] = replace(element, font_size=desired * 72 / composition.settings.export_dpi / scale)
        if error < 1e-7:
            page.figure_elements = working.figure_elements
            return page
        for _, legend, _, _ in page.legends.values():
            legend.remove()
        page = _measure_page(renderer, working, figure, preserve_bands=True)
    page.figure_elements = working.figure_elements
    page.overflow = True
    return page


def measurement_snapshot(composition):
    """Text/style-only layout request: never copy, serialize or load point data."""
    import copy
    return replace(composition,
        plot_cells={key: replace(cell, coordinates=[], metadata_ids=[], metadata={}, data_ref=None,
                                 point_count=0, data_key='', data_sources=(),
                                 size_overrides=dict(cell.size_overrides), render_state=copy.deepcopy(cell.render_state))
                    for key, cell in composition.plot_cells.items()},
        figure_elements=copy.deepcopy(composition.figure_elements))


def prepare_measurements(composition, values):
    """Solve the requested pixel sizes for all plots against their resulting layout.

    Runs in the isolated rendering process. Only design overrides are returned;
    subsequent page edits scale those values normally, with no rounding drift.
    """
    from matplotlib.figure import Figure
    from FiguresArea.renderer import FigureMatplotlibRenderer
    from FiguresArea.page_layout import _measure_page
    from FiguresArea.legend_groups import resolve_legends
    composition = resolve_legends(rounded_figure(composition))
    values = validated_sizes(values)
    values = {key: value for key, value in values.items() if key in scaled_sizes(composition.settings)}
    minimum_font = math.ceil(pixels_per_unit(composition.settings, 'subtitle_size'))
    if any(values[key] < minimum_font - .005 for key in FONT_SIZES & values.keys()):
        raise ValueError(f'Text sizes must be at least {minimum_font:.2f} px.')
    values = {key: whole_pixels(value, composition.settings, key) for key, value in values.items()}
    renderer = FigureMatplotlibRenderer()
    figure = Figure(figsize=(1, 1), dpi=max(composition.settings.export_dpi, 36))
    try:
        for attempt in range(40):
            figure.clear()
            page = _measure_page(renderer, composition, figure)
            error = 0.0
            for cell_key, cell in composition.plot_cells.items():
                effective = page.plots[cell_key][4]
                measured = output_measurements(effective, rounded=False)
                for key, desired in values.items():
                    error = max(error, abs(measured[key] - desired))
                    factor = measurement_scale(effective, key) * pixels_per_unit(effective, key)
                    cell.size_overrides[key] = desired / factor
            if error < .002:
                return {key: dict(cell.size_overrides) for key, cell in composition.plot_cells.items()}
        raise ValueError('These measurements cannot fit in the current plot cells. Increase the figure size or reduce the requested sizes.')
    finally:
        figure.clear()


def size_override_payload(composition):
    return [{'row': row, 'column': column, 'values': dict(cell.size_overrides)}
            for (row, column), cell in sorted(composition.plot_cells.items()) if cell.size_overrides]


def restore_size_overrides(composition, payload):
    values = {}
    for entry in payload if isinstance(payload, list) else []:
        if not isinstance(entry, dict):
            continue
        row, column = entry.get('row'), entry.get('column')
        if type(row) is int and type(column) is int:
            values[row, column] = validated_sizes(entry.get('values'))
    for key, cell in composition.plot_cells.items():
        cell.size_overrides = values.get(key, {})
