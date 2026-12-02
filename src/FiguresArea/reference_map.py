"""Visible ticks of a projection-anchored reference map."""
import math

import numpy as np


def map_axis_ticks(origin, step, count, limits, occupied=None):
    """Return boundaries and (visible center, fixed index) pairs.

    A negative step counts rows down from the top. Cropping only moves a
    partial cell's label to its visible center; its index never changes. Grid
    boundaries remain even where a label is omitted for size or occupancy.
    """
    low, high = sorted(limits)
    boundaries = [origin + index * step for index in range(count + 1)
                  if low < origin + index * step < high]
    cells = []
    for index in range(count):
        first, last = sorted((origin + index * step, origin + (index + 1) * step))
        start, end = max(low, first), min(high, last)
        if (end - start >= abs(step) * (.25 - 1e-10)
                and (occupied is None or index in occupied)):
            cells.append(((start + end) / 2, index))
    return boundaries, cells


def reference_map_axes(bounds, resolution):
    left, right, bottom, top = bounds
    step = max(right - left, top - bottom) / resolution
    return ((left, step, math.ceil((right - left) / step - 1e-10)),
            (top, -step, math.ceil((top - bottom) / step - 1e-10)))


def occupied_map_indices(coordinates, bounds, resolution, xlim, ylim, visible=None):
    """Occupied row/column indices among point centers in the camera crop.

    Vectorized bins avoid rescanning the dataset for each cell. The result
    retains only small index sets, never coordinate or metadata buffers.
    """
    points = np.asarray(coordinates)
    if not len(points):
        return frozenset(), frozenset()
    x0, x1 = sorted(xlim)
    y0, y1 = sorted(ylim)
    mask = ((points[:, 0] >= x0) & (points[:, 0] <= x1)
            & (points[:, 1] >= y0) & (points[:, 1] <= y1))
    if visible is not None:
        mask &= visible
    points = points[mask]
    occupied = []
    for axis, (origin, step, count) in enumerate(reference_map_axes(bounds, resolution)):
        positions = (points[:, axis] - origin) / step
        positions = positions[(positions >= 0) & (positions <= count)]
        # A point exactly on the map's outer boundary belongs to its last cell.
        indices = np.minimum(np.floor(positions).astype(np.int64), count - 1)
        occupied.append(frozenset(map(int, np.unique(indices))))
    return tuple(occupied)
