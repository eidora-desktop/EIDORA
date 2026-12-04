"""Expose off-page artists using Matplotlib's existing export-crop transform."""
from __future__ import annotations

import math

from matplotlib._tight_bbox import adjust_bbox
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.transforms import Bbox


def expand_preview(figure):
    """Return page-relative preview bounds and a callback restoring the figure.

    All plot/interaction geometry stays in page pixels. Only the displayed
    bitmap extends beyond the page; exports never use this transform.
    """
    dpi = figure.dpi
    width, height = figure.bbox.size
    metrics = RendererAgg(1, 1, dpi)
    content = figure.get_tightbbox(metrics)
    if content is None:
        return None, None
    left, bottom, right, top = (value * dpi for value in content.extents)
    if not all(math.isfinite(value) for value in (left, bottom, right, top)):
        return None, None
    if left >= -1 and bottom >= -1 and right <= width + 1 and top <= height + 1:
        return None, None
    left, bottom = math.floor(min(0, left)) - 12, math.floor(min(0, bottom)) - 12
    right, top = math.ceil(max(width, right)) + 12, math.ceil(max(height, top)) + 12
    bounds = (left, round(height - top), right - left, top - bottom)
    # Oversized text must not allocate an unbounded editor bitmap. Geometry
    # remains at output resolution; Qt scales this sampled preview for display.
    scale = min(1., 8192 / bounds[2], 8192 / bounds[3], math.sqrt(16_000_000 / (bounds[2] * bounds[3])))
    figure.set_dpi(dpi * scale)
    restore_bbox = adjust_bbox(figure, Bbox.from_extents(left / dpi, bottom / dpi, right / dpi, top / dpi),
                               RendererAgg(1, 1, figure.dpi), fixed_dpi=figure.dpi)
    # The crop helper normally paints the entire crop. Retain the white page
    # alone so the surrounding panel shows through the transparent overflow.
    figure.patch.set_bounds(0, 0, 1, 1)

    def restore():
        restore_bbox()
        figure.set_dpi(dpi)

    return bounds, restore
