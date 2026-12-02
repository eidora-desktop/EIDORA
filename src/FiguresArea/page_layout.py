"""Measure page geometry without loading points or allocating a page bitmap."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.figure import Figure

from FiguresArea.domain import FigureComposition, FigurePlotSettings, PlotCell
from FiguresArea.measurements import plot_settings, plot_element
from FiguresArea.legend_data import legend_settings

SIDES = ("left", "right", "top", "bottom")


@dataclass(frozen=True)
class PlotRenderSettings(FigurePlotSettings):
    # Render-only scale: never written back into the document's style settings.
    content_scale: float = 1.0


@dataclass
class PageLayout:
    width: float
    height: float
    plots: dict
    legends: dict
    legend_origins: dict
    margins: dict
    bands: dict
    content_bands: dict | None = None
    figure_elements: dict | None = None
    overflow: bool = False


def legacy_page_layout(renderer, composition, figure):
    settings = composition.settings
    cells = composition.plot_cells or {(0, 0): PlotCell(row=0, column=0)}
    min_row, max_row, min_column, max_column = renderer._bounds(cells)
    rows, columns = max_row - min_row + 1, max_column - min_column + 1
    dpi = max(int(settings.export_dpi), 36)
    subplot_width_in = renderer._mm_to_inches(settings.width_mm)
    subplot_height_in = renderer._mm_to_inches(settings.height_mm)
    subplot_gap_in = renderer._subplot_margin_inches(settings)
    cell_bands_in = renderer._cell_content_bands_inches(
        composition,
        caption_width_in=subplot_width_in,
    )
    content_bands = cell_bands_in.copy()
    # Text metrics do not require allocating an Agg buffer for the old page
    # at a potentially new DPI. Use a tiny measurement surface.
    legend_renderer = RendererAgg(1, 1, dpi)
    legends = {}
    for element in composition.figure_elements.values():
        if not element.visible or element.kind != "legend":
            continue
        if element.source_cell is not None and element.source_cell not in cells:
            continue
        width_in = subplot_width_in if element.source_cell is not None else columns * subplot_width_in
        height_in = subplot_height_in if element.source_cell is not None else rows * subplot_height_in
        legend = renderer._create_legend(figure, element, composition, width_in, height_in)
        if legend is not None:
            bbox = legend.get_window_extent(legend_renderer)
            legends[element.element_id] = (element, legend, bbox.width / dpi, bbox.height / dpi)
    local_legends = [entry for entry in legends.values() if entry[0].source_cell is not None]
    global_legends = [entry for entry in legends.values() if entry[0].source_cell is None]
    cell_bands_in, legend_rects = renderer._layout_legends(
        local_legends, settings, subplot_width_in, subplot_height_in, cell_bands_in, dpi,
    )
    cell_bands_in = {side: max(cell_bands_in[side], saved / 25.4)
                     for side, saved in zip(SIDES, settings.cell_padding_mm)}
    cell_width_in = cell_bands_in["left"] + subplot_width_in + cell_bands_in["right"]
    cell_height_in = cell_bands_in["top"] + subplot_height_in + cell_bands_in["bottom"]
    grid_width_in = columns * cell_width_in + (columns - 1) * subplot_gap_in
    grid_height_in = rows * cell_height_in + (rows - 1) * subplot_gap_in
    margins_in = renderer._reserved_margins_inches(
        composition,
        caption_width_in=max(columns * subplot_width_in, subplot_width_in),
    )
    global_bands_in, global_legend_rects = renderer._layout_legends(
        global_legends,
        settings,
        grid_width_in - cell_bands_in["left"] - cell_bands_in["right"],
        grid_height_in - cell_bands_in["top"] - cell_bands_in["bottom"],
        cell_bands_in,
        dpi,
    )
    legend_rects.update(global_legend_rects)
    outer_margin_in = renderer._margin_mm_to_inches(settings.margin_mm)
    margins_in = {
        side: margin + global_bands_in[side] - cell_bands_in[side] + outer_margin_in
        for side, margin in margins_in.items()
    }
    figure_width_in = grid_width_in + margins_in["left"] + margins_in["right"]
    figure_height_in = grid_height_in + margins_in["top"] + margins_in["bottom"]

    plots = {}
    for row, column in cells:
        left = margins_in["left"] + (column - min_column) * (cell_width_in + subplot_gap_in) + cell_bands_in["left"]
        bottom = margins_in["bottom"] + (max_row - row) * (cell_height_in + subplot_gap_in) + cell_bands_in["bottom"]
        plots[row, column] = (left, bottom, subplot_width_in, subplot_height_in, settings)
    origins = {None: (margins_in["left"] + cell_bands_in["left"], margins_in["bottom"] + cell_bands_in["bottom"])}
    origins.update({key: rect[:2] for key, rect in plots.items()})
    legend_origins = {key: (x + origins[legends[key][0].source_cell][0], y + origins[legends[key][0].source_cell][1])
                      for key, (x, y) in legend_rects.items()}
    return PageLayout(figure_width_in, figure_height_in, plots, legends, legend_origins, margins_in, cell_bands_in, content_bands)


def measure_page(renderer, composition, figure):
    from FiguresArea.measurements import rounded_page
    return rounded_page(renderer, composition, figure)


def _measure_page(renderer, composition, figure, *, preserve_bands=False, global_size=None, attempt=0):
    settings = composition.settings
    if settings.layout_version < 2:
        return legacy_page_layout(renderer, composition, figure)
    width = renderer._mm_to_inches(settings.width_mm)
    height = renderer._mm_to_inches(settings.height_mm)
    dpi = max(settings.export_dpi, 36)
    cells = dict(composition.plot_cells)
    min_row = min(0, min((key[0] for key in cells), default=0))
    min_column = min(0, min((key[1] for key in cells), default=0))
    max_row = max(settings.rows - 1, max((key[0] for key in cells), default=0))
    max_column = max(settings.columns - 1, max((key[1] for key in cells), default=0))
    rows, columns = max_row - min_row + 1, max_column - min_column + 1
    for row in range(min_row, max_row + 1):
        for column in range(min_column, max_column + 1):
            cells.setdefault((row, column), PlotCell(row, column))

    global_elements = {key: element for key, element in composition.figure_elements.items() if element.source_cell is None}
    global_composition = replace(composition, figure_elements=global_elements)
    outer = renderer._margin_mm_to_inches(settings.margin_mm)
    margins = renderer._reserved_margins_inches(global_composition, caption_width_in=max(width - 2 * outer, .01))
    global_legends = {}
    metrics = RendererAgg(1, 1, dpi)
    for element in global_elements.values():
        if element.visible and element.kind == 'legend':
            padding = max(1 / dpi, 1 / 72)
            legend_width = width - 2 * (outer + padding)
            # Shared category keys can use the page width. Feeding a shrinking
            # grid width back into Auto columns makes rows grow on every pass.
            legend_size = (global_size if element.legend_type != 'categories' and global_size is not None
                           else (max(legend_width, .01), max(height - 2 * outer, .01)))
            legend = renderer._create_legend(figure, element, composition,
                *legend_size)
            if legend is not None:
                box = legend.get_window_extent(metrics)
                global_legends[element.element_id] = (element, legend, box.width / dpi, box.height / dpi)
    legend_bands, _ = renderer._layout_legends(list(global_legends.values()), settings,
                                             width - 2 * outer, height - 2 * outer,
                                             dict.fromkeys(SIDES, 0.0), dpi)
    adaptive = [entry for entry in global_legends.values() if hasattr(entry[1], 'gradient_vertical')
                and not legend_settings(settings, entry[0]).legend_inside]
    if adaptive:
        # Adaptive bars follow the resulting grid edge. Reserving their
        # provisional length along that same edge makes centered full-length
        # bars alternately grow and shrink the grid. Reserve only fixed frame
        # padding there; ordinary legends keep their measured requirements.
        fixed_bands, _ = renderer._layout_legends(
            [entry for entry in global_legends.values() if not hasattr(entry[1], 'gradient_vertical')],
            settings, width - 2 * outer, height - 2 * outer, dict.fromkeys(SIDES, 0.), dpi)
        edge_padding = max(entry[1].edge_padding_points / 72 for entry in adaptive) + max(1 / dpi, 1 / 72)
        for side in ('top', 'bottom') if adaptive[0][1].gradient_vertical else ('left', 'right'):
            legend_bands[side] = max(fixed_bands[side], edge_padding)
    margins = {side: max(margins[side] + legend_bands[side] + outer, saved / 25.4)
               for side, saved in zip(SIDES, settings.page_padding_mm)}
    gap = renderer._subplot_margin_inches(settings)
    grid_width = width - margins['left'] - margins['right']
    grid_height = height - margins['top'] - margins['bottom']
    slot_width = (grid_width - (columns - 1) * gap) / columns
    slot_height = (grid_height - (rows - 1) * gap) / rows
    overflow = min(slot_width, slot_height) <= 0
    # Keep a usable plot when fixed decorations consume its entire slot.
    # The page remains the requested size; excess content may extend past it.
    if slot_width <= 0:
        slot_width = width / columns
    if slot_height <= 0:
        slot_height = height / rows

    reference_settings = replace(settings, width_mm=settings.plot_width_mm, height_mm=settings.plot_height_mm,
                                 margin_mm=0.0, subplot_margin_mm=0.0, page_padding_mm=(0.,) * 4, layout_version=1)
    plots, legends, origins = {}, dict(global_legends), {}
    fitted_cells = {}
    column_widths = dict.fromkeys(range(min_column, max_column + 1), slot_width)
    row_heights = dict.fromkeys(range(min_row, max_row + 1), 0. if settings.layout_mode == 'compact' else slot_height)
    local_compositions = {}
    for key, cell in sorted(cells.items()):
        local_settings = plot_settings(reference_settings, cell, preserve_bands=preserve_bands)
        if settings.aspect_ratio == 'snapshot':
            local_settings = snapshot_dimensions(local_settings, cell)
        elements = {name: plot_element(element, local_settings) for name, element in composition.figure_elements.items() if element.source_cell == key}
        local = replace(composition, settings=local_settings, plot_cells={key: cell}, figure_elements=elements)
        local_compositions[key] = local
        local_settings, reference, fitted = fit_plot(renderer, local, figure, slot_width, slot_height)
        local_width, local_height, local_bands, local_legends, local_origins, scale = fitted
        overflow |= local_width > slot_width + 1e-8 or local_height > slot_height + 1e-8
        column_widths[key[1]] = max(column_widths[key[1]], local_width)
        row_heights[key[0]] = max(row_heights[key[0]], local_height)
        fitted_cells[key] = (local_settings, reference, fitted)

    if settings.align_plots:
        # Reserve the same decoration bands throughout the grid.
        # A local legend then cannot independently change a neighbour's axes.
        minimum = {side: max(other[2][2][side] for other in fitted_cells.values()) for side in SIDES}
        measured_bands = {key: fitted[2][2] for key, fitted in fitted_cells.items()}
        column_widths = dict.fromkeys(column_widths, slot_width)
        row_heights = dict.fromkeys(row_heights, 0. if settings.layout_mode == 'compact' else slot_height)
        for key, (_local_settings, _reference, fitted) in list(fitted_cells.items()):
            if settings.layout_mode == 'compact':
                # Auto-height rows stay independent vertically; align their
                # left/right edges within each column without adding row gaps.
                minimum = {}
                for side in SIDES:
                    axis = 1 if side in {'left', 'right'} else 0
                    minimum[side] = max(bands[side] for other_key, bands in measured_bands.items()
                                        if other_key[axis] == key[axis])
            for _, artist, _, _ in fitted[3].values():
                artist.remove()
            local_settings, reference, fitted = fit_plot(renderer, local_compositions[key], figure,
                                                         slot_width, slot_height, minimum_bands=minimum)
            fitted_cells[key] = (local_settings, reference, fitted)
            column_widths[key[1]] = max(column_widths[key[1]], fitted[0])
            row_heights[key[0]] = max(row_heights[key[0]], fitted[1])
            overflow |= fitted[0] > slot_width + 1e-8 or fitted[1] > slot_height + 1e-8
    if settings.layout_mode == 'compact':
        needed_height = sum(row_heights.values()) + (rows - 1) * gap + margins['top'] + margins['bottom']
        if attempt < 8 and abs(needed_height - height) > .1 / dpi:
            for _, artist, _, _ in global_legends.values():
                artist.remove()
            for _, _, fitted in fitted_cells.values():
                for _, artist, _, _ in fitted[3].values():
                    artist.remove()
            return _measure_page(renderer, replace(composition, settings=replace(settings, height_mm=needed_height * 25.4)),
                                 figure, preserve_bands=preserve_bands, global_size=global_size, attempt=attempt + 1)

    # Reserve each complete plot-and-legend footprint before positioning the
    # next row. If it cannot fit, flow down/right beyond the page, never back
    # over a neighbouring plot or above the top edge.
    column_lefts, row_tops = {}, {}
    grid_right, grid_bottom = margins['left'], height - margins['top']
    for column, cell_width in column_widths.items():
        column_lefts[column] = grid_right
        grid_right += cell_width + gap
    for row, cell_height in row_heights.items():
        row_tops[row] = grid_bottom
        grid_bottom -= cell_height + gap
    grid_right -= gap
    grid_bottom += gap
    for key, (local_settings, reference, fitted) in fitted_cells.items():
        local_width, local_height, local_bands, local_legends, local_origins, scale = fitted
        render_settings = PlotRenderSettings(**vars(local_settings), content_scale=scale)
        x = column_lefts[key[1]] + (column_widths[key[1]] - local_width) / 2
        y = row_tops[key[0]] - (row_heights[key[0]] + local_height) / 2
        plot_width, plot_height = reference.plots[key][2:4]
        plots[key] = (x + local_bands['left'], y + local_bands['bottom'], plot_width * scale, plot_height * scale, render_settings)
        for name, entry in local_legends.items():
            legends[name] = entry
            lx, ly = local_origins[name]
            origins[name] = (x + local_bands['left'] + lx, y + local_bands['bottom'] + ly)

    # Shared legends surround the complete grid, including empty reserved cells.
    left = min(rect[0] for rect in plots.values())
    bottom = min(rect[1] for rect in plots.values())
    right = max(rect[0] + rect[2] for rect in plots.values())
    top = max(rect[1] + rect[3] for rect in plots.values())
    if any(hasattr(entry[1], 'gradient_vertical') for entry in global_legends.values()):
        actual_size = (right - left, top - bottom)
        if attempt < 8 and (global_size is None or max(abs(a - b) for a, b in zip(global_size, actual_size)) > .1 / dpi):
            for _, artist, _, _ in legends.values():
                artist.remove()
            return _measure_page(renderer, composition, figure, preserve_bands=preserve_bands,
                                 global_size=actual_size, attempt=attempt + 1)
    bands = dict(left=left - margins['left'], right=grid_right - right,
                 bottom=bottom - grid_bottom, top=height - margins['top'] - top)
    _, global_origins = renderer._layout_legends(list(global_legends.values()), settings, right - left, top - bottom, bands, dpi)
    for key, (x, y) in global_origins.items():
        element, artist, legend_width, legend_height = global_legends[key]
        if legend_settings(settings, element).legend_inside:
            origins[key] = (left + x, bottom + y)
            continue
        padding = max(1 / dpi, 1 / 72)
        fits_width = legend_width + 2 * (outer + padding) <= width
        fits_height = legend_height + 2 * (outer + padding) <= height
        adaptive = hasattr(artist, 'gradient_vertical')
        if not adaptive:
            overflow |= not (fits_width and fits_height)
        origins[key] = (
            min(max(left + x, outer + padding), width - outer - padding - legend_width) if fits_width and not overflow and not adaptive else left + x,
            min(max(bottom + y, outer + padding), height - outer - padding - legend_height) if fits_height and not overflow and not adaptive else bottom + y,
        )
    return PageLayout(width, height, plots, legends, origins, margins, bands, overflow=overflow)


def snapshot_dimensions(settings, cell):
    """Use captured camera spans without loading points or following live sources."""
    base = cell.render_state.get('snapshot_base', {})
    state = base.get('state', {}) if isinstance(base, dict) else {}
    camera = state.get('camera') if isinstance(state, dict) else None
    if not isinstance(camera, dict):
        camera = cell.render_state.get('camera', {})
    if not isinstance(camera, dict):
        return settings
    try:
        spans = [float(camera[f'{axis}_max']) - float(camera[f'{axis}_min']) for axis in ('x', 'y')]
    except (KeyError, TypeError, ValueError, OverflowError):
        return settings
    if not all(math.isfinite(span) and span > 1e-9 for span in spans):
        return settings
    ratio = spans[0] / spans[1]
    if not math.isfinite(ratio) or ratio <= 0:
        return settings
    width = min(settings.width_mm, settings.height_mm * ratio)
    return replace(settings, width_mm=width, height_mm=width / ratio)


def fit_plot(renderer, composition, figure, slot_width, slot_height, *, minimum_bands=None):
    """Fit styles uniformly; optionally expand the plot into the remaining space."""
    reference = legacy_page_layout(renderer, composition, figure)
    managed = composition.settings.layout_mode != 'custom'
    compact = composition.settings.layout_mode == 'compact'
    ratio = composition.settings.width_mm / composition.settings.height_mm
    stretch = composition.settings.aspect_ratio == 'fit' or managed
    if managed:
        plot_width, plot_height = next(iter(reference.plots.values()))[2:4]
        available = slot_width / plot_width
        if not compact:
            available = min(available, slot_height / plot_height)
        scale = max(.75, min(1., math.sqrt(max(available, 0.))))
    elif stretch:
        plot_width, plot_height = next(iter(reference.plots.values()))[2:4]
        content = reference.content_bands
        # Stretching changes plot geometry independently of text/marker size.
        # Fixed legends reserve space; they must not repeatedly shrink styles.
        scale = min(slot_width / (plot_width + content['left'] + content['right']),
                    slot_height / (plot_height + content['top'] + content['bottom']))
    else:
        scale = min(slot_width / reference.width, slot_height / reference.height)
    # Avoid microscopic rounding differences during saved-layout conversion.
    if abs(scale - 1.0) < 1e-12:
        scale = 1.0
    for attempt in range(12):
        fitted = fit_cell(renderer, composition, figure, reference, scale, slot_width, slot_height, fixed_scale=stretch, minimum_bands=minimum_bands)
        width, height, bands, legends, _origins, scale = fitted
        target_width = slot_width if bands['left'] + bands['right'] < slot_width else width
        target_height = slot_height if bands['top'] + bands['bottom'] < slot_height else height
        if compact:
            target_height = (target_width - bands['left'] - bands['right']) / ratio + bands['top'] + bands['bottom']
        elif managed and composition.settings.aspect_ratio == 'snapshot':
            available_width = target_width - bands['left'] - bands['right']
            available_height = target_height - bands['top'] - bands['bottom']
            plot_width = min(available_width, available_height * ratio)
            target_width = plot_width + bands['left'] + bands['right']
            target_height = plot_width / ratio + bands['top'] + bands['bottom']
        # A fixed legend wider/taller than its slot cannot be made to fit by
        # collapsing the plot along that edge. Keep usable content as overflow.
        for element, artist, legend_width, legend_height in legends.values():
            if (legend_settings(composition.settings, element).legend_inside
                    or hasattr(artist, 'gradient_vertical') or composition.settings.legend_columns == 0):
                continue  # Adaptive bars and Auto columns reflow to the fitted plot.
            side = legend_settings(composition.settings, element).legend_placement[0]
            if side in {'top', 'bottom'} and legend_width > slot_width:
                target_width = max(slot_width, width)
            elif side in {'left', 'right'} and legend_height > slot_height:
                target_height = max(slot_height, height)
        if (not stretch
                or max(abs(target_width - width), abs(target_height - height)) < 1e-8 or attempt == 11):
            return composition.settings, reference, fitted
        # Remeasure after resizing: captions can wrap differently and map
        # labels can need more room. Only transient render dimensions change.
        settings = replace(composition.settings,
            width_mm=(target_width - bands['left'] - bands['right']) / scale * 25.4,
            height_mm=(target_height - bands['top'] - bands['bottom']) / scale * 25.4)
        for _, legend, _, _ in legends.values():
            legend.remove()
        composition = replace(composition, settings=settings)
        reference = legacy_page_layout(renderer, composition, figure)


def migrate_page_dimensions(composition):
    """Convert old plot dimensions using measured geometry, without reading points."""
    if composition.settings.layout_version >= 2:
        return composition
    from FiguresArea.renderer import FigureMatplotlibRenderer
    settings = composition.settings
    figure = Figure(figsize=(1, 1), dpi=max(settings.export_dpi, 36))
    try:
        page = legacy_page_layout(FigureMatplotlibRenderer(), composition, figure)
    finally:
        figure.clear()
    cells = composition.plot_cells
    min_row, max_row, min_column, max_column = FigureMatplotlibRenderer._bounds(cells)
    # Old adjacent-plot controls allowed negative cell coordinates. Normalize
    # them once so later settings edits cannot silently remove those plots.
    from FiguresArea.composition_service import shift_grid
    composition = shift_grid(replace(composition, plot_cells={key: replace(cell) for key, cell in cells.items()}),
                             -min_row, -min_column)
    settings = replace(settings, layout_version=2, width_mm=page.width * 25.4, height_mm=page.height * 25.4,
                       plot_width_mm=settings.width_mm, plot_height_mm=settings.height_mm,
                       rows=max_row - min_row + 1, columns=max_column - min_column + 1,
                       cell_padding_mm=tuple(page.bands[side] * 25.4 for side in SIDES),
                       cell_content_padding_mm=tuple(page.content_bands[side] * 25.4 for side in SIDES),
                       page_padding_mm=tuple(page.margins[side] * 25.4 for side in SIDES))
    for row in range(settings.rows):
        for column in range(settings.columns):
            composition.plot_cells.setdefault((row, column), PlotCell(row, column, reserved_only=True))
    return replace(composition, settings=settings)


def fit_cell(renderer, composition, figure, reference, scale, slot_width, slot_height, *, fixed_scale=False, minimum_bands=None):
    """Fit measured artists, including font hinting at the final output scale."""
    settings = composition.settings
    plot_width, plot_height = next(iter(reference.plots.values()))[2:4]
    dpi = max(settings.export_dpi, 36)
    metrics = RendererAgg(1, 1, dpi)
    if minimum_bands is None and not fixed_scale and scale == 1.0 and reference.width <= slot_width + 1e-10 and reference.height <= slot_height + 1e-10:
        origins = {key: (x - reference.bands['left'], y - reference.bands['bottom'])
                   for key, (x, y) in reference.legend_origins.items()}
        return reference.width, reference.height, reference.bands, reference.legends, origins, scale
    for _, legend, _, _ in reference.legends.values():
        legend.remove()
    def measure(scale):
        legends = {}
        # Only plot content shrinks. Legends retain their selected output
        # sizes, including marker outlines and the gap to the plot.
        for key, (element, _, _, _) in reference.legends.items():
            legend = renderer._create_legend(figure, element, composition, plot_width * scale, plot_height * scale)
            box = legend.get_window_extent(metrics)
            legends[key] = (element, legend, box.width / dpi, box.height / dpi)
        bands, origins = renderer._layout_legends(list(legends.values()), settings, plot_width * scale, plot_height * scale,
            renderer._cell_content_bands_inches(composition, caption_width_in=plot_width * scale, scale=scale), dpi)
        bands = {side: max(bands[side], settings.cell_padding_mm[index] / 25.4 * scale)
                 for index, side in enumerate(SIDES)}
        if minimum_bands:
            bands = {side: max(bands[side], minimum_bands[side]) for side in SIDES}
        width = bands['left'] + plot_width * scale + bands['right']
        height = bands['bottom'] + plot_height * scale + bands['top']
        return width, height, bands, legends, origins, scale

    if fixed_scale:
        return measure(scale)

    for attempt in range(8):
        width, height, bands, legends, origins, scale = measure(scale)
        if width <= slot_width + 1e-10 and height <= slot_height + 1e-10:
            return width, height, bands, legends, origins, scale
        for _, legend, _, _ in legends.values():
            legend.remove()
        # Reserve measured decorations before shrinking the plot. A ratio of
        # total widths assumes legends shrink too and converges poorly when
        # their fixed width occupies most of the slot.
        available_scale = min((slot_width - bands['left'] - bands['right']) / plot_width,
                              (slot_height - bands['bottom'] - bands['top']) / plot_height)
        if available_scale <= 0:
            break
        scale = available_scale * .995
    # Fit the plot content without its fixed-size legends. This keeps both
    # readable and editable instead of repeatedly shrinking toward zero.
    content = reference.content_bands
    scale = min(slot_width / (plot_width + content['left'] + content['right']),
                slot_height / (plot_height + content['top'] + content['bottom']))
    return measure(scale)
