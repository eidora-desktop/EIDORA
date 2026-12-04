"""Stable reference bounds for a complete projection, independent of its camera."""
from __future__ import annotations

import math

import numpy as np


def valid_reference_bounds(value):
    """Return (left, right, bottom, top), or None for an absent/invalid record."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if not all(isinstance(part, (int, float)) and not isinstance(part, bool)
               and math.isfinite(part) for part in value):
        return None
    left, right, bottom, top = map(float, value)
    return (left, right, bottom, top) if left < right and bottom < top else None


def projection_reference_bounds(coordinates):
    """Discovery's full-projection fit bounds, before viewport aspect expansion.

    Call on the complete coordinate set, before filtering or slicing. Each
    axis has Discovery's established 5% margin; a degenerate axis extends one
    unit in the positive direction before padding. Window dimensions never
    participate in this reference frame.
    """
    points = np.asarray(coordinates)
    if points.ndim != 2 or points.shape[1] != 2 or not len(points):
        return None
    finite = np.isfinite(points).all(axis=1)
    if not finite.all():
        points = points[finite]
    if not len(points):
        return None
    left, bottom = map(float, points.min(axis=0))
    right, top = map(float, points.max(axis=0))
    if abs(right - left) < 1e-9:
        right = left + 1.0
    if abs(top - bottom) < 1e-9:
        top = bottom + 1.0
    pad_x, pad_y = (right - left) * .05, (top - bottom) * .05
    return (left - pad_x, right + pad_x, bottom - pad_y, top + pad_y)
