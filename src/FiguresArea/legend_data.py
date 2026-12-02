"""Small color-scale summaries for saved figures and data-free layout requests."""
from __future__ import annotations

import numpy as np

from FiguresArea.compact_metadata import CompactMetadata
from shared.color_gradients import gradient_value_ticks, read_gradient


def continuous_columns(cell):
    appearance = cell.render_state.get('appearance', {})
    if not isinstance(appearance, dict):
        return set()
    return {str(style['column']) for channel in ('point_colors', 'border')
            if isinstance(style := appearance.get(channel), dict)
            and str(style.get('mode', '')).lower() == 'continuous' and style.get('column')}


def numeric_values(metadata, metadata_ids, column):
    def number(value):
        try:
            return float(value)
        except (ValueError, TypeError, OverflowError):
            return np.nan
    if isinstance(metadata, CompactMetadata):
        return metadata.map_values(column, metadata_ids, number)
    return np.asarray([number(metadata.get(item, {}).get(column)) for item in metadata_ids], dtype=float)


def capture_ranges(cell):
    """Store only small summaries; measurement-only requests need no point data."""
    ranges = {}
    for column in continuous_columns(cell):
        values = numeric_values(cell.metadata, cell.metadata_ids, column)
        finite = values[np.isfinite(values)]
        ranges[column] = [float(finite.min()), float(finite.max())] if len(finite) else None
    cell.render_state['legend_ranges'] = ranges


def scales_for_element(element, composition):
    from FiguresArea.legend_groups import legend_cells
    cells = legend_cells(element, composition)
    scales, seen = [], set()
    settings = composition.settings
    for key, cell in cells:
        if cell.reserved_only:
            continue
        appearance = cell.render_state.get('appearance', {})
        if not isinstance(appearance, dict):
            continue
        for channel, enabled, label in (
            ('point_colors', settings.legend_include_point_color, 'point color'),
            ('border', settings.legend_include_border_color, 'border color'),
        ):
            style = appearance.get(channel, {})
            if not enabled or not isinstance(style, dict) or str(style.get('mode', '')).lower() != 'continuous':
                continue
            if channel == 'border' and float(style.get('width', 0)) <= 0:
                continue
            column = str(style.get('column') or '')
            extent = cell.render_state.get('legend_ranges', {}).get(column)
            if extent is None:
                continue
            gradient = read_gradient(style)
            ticks = gradient_value_ticks(gradient, extent)
            integer_values = str(style.get("value_type", "")).strip().lower() in {"int", "integer"}
            identity = (channel, column, repr(gradient), ticks, integer_values,
                        cell.render_state.get('figure_scale_labels', {}).get(f'{channel}:{column}', column))
            if identity in seen:
                continue
            seen.add(identity)
            # Keep the color key independent of each plot's point/border blending.
            scales.append(dict(column=column, channel=label, gradient=gradient, ticks=ticks,
                               opacity=1.0, integer_values=integer_values,
                               label_key=f'{channel}:{column}',
                               axis_label=cell.render_state.get('figure_scale_labels', {}).get(f'{channel}:{column}', column),
                               plot=cell.snapshot_label or f'Plot {key[0] + 1}, {key[1] + 1}'))
    for scale in scales:
        title = scale['axis_label']
        scale['title'] = title
    return scales




def legend_settings(settings, element):
    """Use the color-scale placement through the existing legend layout contract."""
    if element.legend_type != 'scale':
        return settings
    from dataclasses import replace
    return replace(settings, legend_show=settings.legend_scale_show,
                   legend_inside=settings.legend_scale_inside,
                   legend_scope=settings.legend_scale_scope, legend_side='right' if settings.legend_scale_side == 'auto' else settings.legend_scale_side,
                   legend_alignment=settings.legend_scale_alignment,
                   legend_margin_mm=settings.legend_scale_margin_mm)
