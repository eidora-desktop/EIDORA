"""Deterministic legend sharing from saved meanings, without reading point data."""
from dataclasses import replace
import json

from FiguresArea.domain import FigureElement
from FiguresArea.legend_data import legend_appearance, scale_axis_label

PREFIX = 'legend_settings_'


def legend_cells(element, composition):
    keys = element.source_cells or ((element.source_cell,) if element.source_cell is not None
                                   else tuple(sorted(composition.plot_cells)))
    return [(key, composition.plot_cells[key]) for key in keys if key in composition.plot_cells]


def _signature(cell, settings, kind, key):
    appearance = legend_appearance(cell)
    result = {}
    for channel, enabled in [('point_colors', settings.legend_include_point_color),
                             ('border', settings.legend_include_border_color)]:
        style = appearance.get(channel, {})
        if not enabled or not isinstance(style, dict):
            continue
        if channel == 'border' and float(style.get('width', 0)) <= 0:
            continue
        continuous = style.get('mode') == 'continuous'
        if continuous != (kind == 'scale'):
            continue
        field = style.get('column') or f'unknown:{key}'
        if continuous:
            extent = cell.render_state.get('legend_ranges', {}).get(str(field))
            definition = {name: value for name, value in style.items()
                          if name.startswith('gradient') or name == 'value_type'}
            definition['axis_label'] = scale_axis_label(cell, channel, style)
            # Missing numeric summaries cannot establish a shared scale.
            # Plot opacity changes blending, not the scale's value-to-color mapping.
            result[channel] = (field, 1.0, json.dumps([definition, ['range', extent] if extent is not None else ['missing', key]], sort_keys=True), {})
        else:
            opacity = (appearance.get('point', {}) if channel == 'point_colors' else style).get('opacity', 1)
            mapping = style.get('mapping', {})
            if not isinstance(mapping, dict) or not mapping:
                continue
            if channel == 'border' and (str(field).lower() == 'global' or len(set(map(str, mapping.values()))) <= 1):
                continue
            meaning = json.dumps({name: style.get(name) for name in ('custom', 'rules', 'width')}, sort_keys=True)
            result[channel] = (field, opacity, meaning, {str(label): str(color).lower() for label, color in mapping.items()})
    return result


def _compatible(left, right):
    return left.keys() == right.keys() and all(
        left[channel][:3] == right[channel][:3] and all(
            left[channel][3][label] == right[channel][3][label]
            for label in left[channel][3].keys() & right[channel][3].keys())
        for channel in left)


def legend_groups(composition, kind, scope):
    groups = []
    for key, cell in sorted(composition.plot_cells.items()):
        if cell.reserved_only:
            continue
        signature = _signature(cell, composition.settings, kind, key)
        if not signature:
            continue
        group = next((group for group in groups if scope != 'per_plot' and _compatible(group[1], signature)), None)
        if group is None:
            groups.append(([key], signature))
        else:
            group[0].append(key)
            for channel in signature:
                group[1][channel][3].update(signature[channel][3])
    return [tuple(keys) for keys, _signature_value in groups]


def resolve_legends(composition, *, force=False):
    settings = composition.settings
    if not force and not any(name.startswith(PREFIX) for name in composition.figure_elements):
        return composition
    elements = {name: element for name, element in composition.figure_elements.items() if not name.startswith(PREFIX)}
    active = {key for key, cell in composition.plot_cells.items() if not cell.reserved_only}
    kinds = [('categories', settings.legend_show, settings.legend_scope),
             ('scale', settings.legend_scale_show, settings.legend_scale_scope)]
    if settings.legend_order == 'scales_first':
        kinds.reverse()
    for kind, show, scope in kinds:
        if not show:
            continue
        groups = legend_groups(composition, kind, scope)
        for members in groups:
            # A single group of this type can use the whole mixed-plot grid.
            shared = scope == 'global' or (scope == 'auto' and (len(members) > 1
                                          or (len(groups) == 1 and len(active) > 1)))
            first = members[0]
            name = f'{PREFIX}{kind}_{first[0]}_{first[1]}'
            title = 'Categories' if kind == 'categories' else 'Color scales'
            if shared and set(members) != active:
                title = ', '.join(composition.plot_cells[key].snapshot_label or f'Plot {key[0]+1},{key[1]+1}' for key in members)
            elements[name] = FigureElement(name, 'legend', 'right', title,
                source_cell=None if shared else first, source_cells=members,
                font_size=settings.legend_font_size, order=500, legend_type=kind)
    return replace(composition, figure_elements=elements)
