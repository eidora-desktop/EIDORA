"""Measured gradient scales sharing the normal legend placement and export path."""
from __future__ import annotations

import numpy as np
from matplotlib.collections import PolyCollection
from matplotlib.offsetbox import AnchoredOffsetbox, DrawingArea, HPacker, OffsetBox, TextArea, VPacker
from matplotlib.text import Text
from matplotlib.lines import Line2D
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.transforms import Bbox, IdentityTransform

from shared.color_gradients import sample_gradient


class _CategoricalBox(OffsetBox):
    """Place an ordinary Legend inside a measured vertical stack."""
    def __init__(self, legend):
        super().__init__()
        self._children = [legend]

    def get_bbox(self, renderer):
        box = self._children[0].get_window_extent(renderer)
        return Bbox.from_bounds(0, 0, box.width, box.height)

    def draw(self, renderer):
        box = self.get_bbox(renderer)
        x, y = self.get_offset(box, renderer)
        legend = self._children[0]
        legend.set_bbox_to_anchor((x, y), transform=IdentityTransform())
        legend.draw(renderer)
        self.stale = False


def _scale_box(figure, scale, settings, length, vertical, wrap):
    font = max(float(settings.legend_font_size), 1.)
    thickness = max(float(settings.legend_gradient_thickness), 72 / figure.dpi)
    low, _, high = scale['ticks']
    constant = low == high
    metrics = RendererAgg(1, 1, figure.dpi)
    automatic = settings.legend_gradient_tick_count == 0
    count = max(1, min(int(settings.legend_gradient_tick_count), 20))
    def format_tick(value):
        return str(round(value)) if scale.get('integer_values') else f'{value:.6g}'
    if automatic:
        # Measure in points, like the ramp length. Keep the midpoint whenever
        # space allows, with at most five readable labels instead of crowding.
        separation = 3 * font
        if not vertical and settings.legend_gradient_show_tick_labels:
            for value in np.linspace(low, high, 5):
                text = TextArea(format_tick(value), textprops={'size': font})
                text.set_figure(figure)
                separation = max(separation, 1.5 * text.get_bbox(metrics).width * 72 / figure.dpi)
        capacity = int(length / separation) + 1
        if scale.get('integer_values'):
            capacity = min(capacity, int(abs(high - low)) + 1)
        count = 5 if capacity >= 5 else 3 if capacity >= 3 else 2
    values = [low] if constant else [(low + high) / 2] if count == 1 else np.linspace(low, high, count)
    tick_positions = [.5] if constant or count == 1 else np.linspace(0, 1, count)
    labels = [format_tick(value) for value in values] if settings.legend_gradient_show_tick_labels else []
    label = wrap(scale['title'], length * figure.dpi / 72) if settings.legend_gradient_show_label else ''
    title = TextArea(label, textprops={'size': font})
    title.set_figure(figure)
    title_height = title.get_bbox(metrics).height * 72 / figure.dpi if label else 0
    label_band = title_height + .4 * font if label else 0
    tick_width = 0.
    for text in labels:
        item = TextArea(text, textprops={'size': font})
        item.set_figure(figure)
        tick_width = max(tick_width, item.get_bbox(metrics).width * 72 / figure.dpi)
    tick_band = .4 * font + (tick_width if vertical else 1.3 * font) if labels else .2 * font
    side, _ = settings.legend_placement
    before = side in {'left', 'bottom'}
    cross = thickness + tick_band + label_band
    area = DrawingArea(cross if vertical else length, length if vertical else cross, 0, 0)
    start = tick_band + label_band if before else 0.
    positions = np.zeros(128) if constant else np.linspace(0, 1, 128)
    colors = np.asarray(sample_gradient(scale['gradient'], positions))
    edges = np.linspace(0, length, len(colors) + 1)
    if vertical:
        vertices = [[(start, a), (start + thickness, a), (start + thickness, b), (start, b)]
                    for a, b in zip(edges[:-1], edges[1:])]
    else:
        vertices = [[(a, start), (b, start), (b, start + thickness), (a, start + thickness)]
                    for a, b in zip(edges[:-1], edges[1:])]
    ramp = PolyCollection(vertices, facecolors=colors, edgecolors='none', alpha=scale['opacity'])
    ramp.set_gid('gradient_scale')
    area.add_artist(ramp)
    edge = start if before else start + thickness
    direction = -1 if before else 1
    for index, position in enumerate(tick_positions):
        along = position * length
        tick_end = edge + direction * .2 * font
        xs, ys = ([edge, tick_end], [along, along]) if vertical else ([along, along], [edge, tick_end])
        area.add_artist(Line2D(xs, ys, color='black', linewidth=.5))
        if labels:
            if vertical:
                x, y = edge + direction * .4 * font, along
                ha = 'right' if before else 'left'
                va = 'bottom' if position == 0 else 'top' if position == 1 else 'center'
            else:
                x, y = along, edge + direction * .4 * font
                ha = 'left' if position == 0 else 'right' if position == 1 else 'center'
                va = 'top' if before else 'bottom'
            area.add_artist(Text(x, y, labels[index], fontsize=font, ha=ha, va=va))
    if label:
        cross_center = title_height / 2 if before else cross - title_height / 2
        area.add_artist(Text(cross_center if vertical else length / 2,
                             length / 2 if vertical else cross_center, label,
                             fontsize=font, rotation=(270 if side == 'right' else 90) if vertical else 0, ha='center', va='center'))
    return area


def add_gradient_scales(figure, categorical, scales, settings, width_in, height_in, wrap):
    """One measured artist; ramp length follows the plot, independent of labels."""
    font = max(float(settings.legend_font_size), 1.)
    side, alignment = settings.legend_placement
    vertical = side in {'left', 'right'}
    fraction = max(.01, min((float(settings.legend_gradient_length_percent) or 100) / 100, 1.))
    available = (height_in if vertical else width_in) * 72
    if settings.legend_inside:
        available -= .8 * font  # Keep the legend frame inside the inset as well.
    length = max(available * fraction, 72 / figure.dpi)
    children = []
    if categorical is not None:
        categorical.remove()
        categorical.set_frame_on(False)
        children.append(_CategoricalBox(categorical))
    children.extend(_scale_box(figure, scale, settings, length, vertical, wrap) for scale in scales)
    align = ({'start': 'top', 'center': 'center', 'end': 'bottom'} if vertical else
             {'start': 'left', 'center': 'center', 'end': 'right'})[alignment]
    packer = HPacker if vertical else VPacker
    box = packer(children=children, pad=0, sep=.8 * font, align=align)
    legend = AnchoredOffsetbox('lower left', child=box, pad=.4, borderpad=0,
                               frameon=settings.legend_frame, prop={'size': font},
                               bbox_to_anchor=(0, 0), bbox_transform=figure.transFigure)
    legend.gradient_vertical = vertical
    legend.edge_padding_points = .4 * font
    legend.set_figure(figure)
    legend.set_transform(figure.transFigure)
    figure.legends.append(legend)
    legend._remove_method = figure.legends.remove
    return legend
