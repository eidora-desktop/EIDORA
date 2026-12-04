"""Serializable gradients and array color mapping shared by Discovery and Figures.

Qt and Matplotlib stay out of module import/startup. ColorBrewer lookups below and
custom/legacy previews need neither library; other named previews load Matplotlib.
"""
from __future__ import annotations

from collections.abc import Mapping
from bisect import bisect_left
from functools import lru_cache
import math
import re


PRESET_GROUPS = {
    "sequential": ("viridis", "cividis", "plasma", "inferno", "magma", "Blues", "YlGnBu", "cubehelix", "gray"),
    "diverging": ("Spectral", "RdYlBu", "RdBu", "BrBG", "PuOr", "coolwarm", "berlin", "managua", "vanimo"),
    "cyclic": ("twilight", "twilight_shifted"),
}
PRESET_CATEGORIES = {name: category for category, names in PRESET_GROUPS.items() for name in names}
DEFAULT_PRESET = "Spectral"
_LEGACY_START, _LEGACY_END = "#3b82f6", "#ef4444"
# ColorBrewer anchors, matching Matplotlib's 256-entry lookups exactly.
_COLORBREWER_COLORS = {
    "Spectral": ("#9e0142", "#d53e4f", "#f46d43", "#fdae61", "#fee08b", "#ffffbf",
                 "#e6f598", "#abdda4", "#66c2a5", "#3288bd", "#5e4fa2"),
    "RdYlBu": ("#a50026", "#d73027", "#f46d43", "#fdae61", "#fee090", "#ffffbf",
                "#e0f3f8", "#abd9e9", "#74add1", "#4575b4", "#313695"),
    "RdBu": ("#67001f", "#b2182b", "#d6604d", "#f4a582", "#fddbc7", "#f7f7f7",
              "#d1e5f0", "#92c5de", "#4393c3", "#2166ac", "#053061"),
}


def _number(value, default):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (ValueError, TypeError, OverflowError):
        return default


def _color(value, default):
    return value.lower() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default


def read_gradient(style: Mapping) -> dict:
    """Default to Spectral; preserve explicit saved definitions and legacy endpoints."""
    legacy = "gradient_start" in style or "gradient_end" in style
    defaults = _COLORBREWER_COLORS[DEFAULT_PRESET]
    start = _color(style.get("gradient_start"), _LEGACY_START if legacy else defaults[0])
    end = _color(style.get("gradient_end"), _LEGACY_END if legacy else defaults[-1])
    raw = style.get("gradient")
    raw = raw if isinstance(raw, Mapping) else {}
    if not raw and not legacy:
        # Match selecting the preset in the picker: span the field's whole range,
        # rather than imposing a zero-centered scale on positive-only fields.
        raw = {"kind": "matplotlib", "name": DEFAULT_PRESET, "category": "sequential", "reverse": False}
        positions = [i / 8 for i in range(9)]
        raw["stops"] = [[p, "#" + "".join(f"{round(c * 255):02x}" for c in rgb)]
                        for p, rgb in zip(positions, sample_gradient(raw, positions))]
    name = raw.get("name")
    preset = raw.get("kind") == "matplotlib" and isinstance(name, str) and name in PRESET_CATEGORIES
    category = raw.get("category", PRESET_CATEGORIES[name] if preset else "sequential")
    if not isinstance(category, str) or category not in PRESET_GROUPS:
        category = "sequential"
    stops = {}
    for stop in raw.get("stops", []) if isinstance(raw.get("stops"), list) else []:
        if isinstance(stop, (tuple, list)) and len(stop) == 2:
            position = _number(stop[0], -1)
            color = _color(stop[1], None)
            if 0 <= position <= 1 and color:
                stops[position] = color
    if not stops:
        stops = {0.0: start, 1.0: end}
    elif len(stops) == 1:
        color = next(iter(stops.values()))
        stops = {0.0: color, 1.0: color}
    gradient = {
        "kind": "matplotlib" if preset else "custom",
        "name": name if preset else "Custom",
        "category": category,
        "reverse": bool(raw.get("reverse", False)),
        "stops": [[position, color] for position, color in sorted(stops.items())],
        "center": _number(raw.get("center"), 0.0),
        "start": _number(raw.get("start"), 0.0),
        "period": max(1e-9, _number(raw.get("period"), 360.0)),
    }
    if isinstance(raw.get("preset_id"), str) and raw["preset_id"]:
        gradient["preset_id"] = raw["preset_id"]
    return gradient


def preset_gradient(name: str) -> dict:
    return read_gradient({"gradient": {"kind": "matplotlib", "name": name}})


@lru_cache(maxsize=36)
def _colormap(name, reverse):
    from matplotlib import colormaps

    return colormaps[name + ("_r" if reverse else "")]


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


@lru_cache(maxsize=6)
def _colorbrewer_lookup(name, reverse):
    """Build the exact preset preview without initializing plotting at startup."""
    anchors = [(i * .1, _rgb(color)) for i, color in enumerate(_COLORBREWER_COLORS[name])]
    if reverse:
        anchors = [(1 - position, color) for position, color in reversed(anchors)]
    positions = [position * 255 for position, _ in anchors]
    colors = [anchors[0][1]]
    for index in range(1, 255):
        position = 255 * (index * (1 / 255))
        upper = bisect_left(positions, position)
        fraction = (position - positions[upper - 1]) / (positions[upper] - positions[upper - 1])
        colors.append(tuple(fraction * (b - a) + a
                            for a, b in zip(anchors[upper - 1][1], anchors[upper][1])))
    return tuple(colors + [anchors[-1][1]])


def sample_gradient(gradient: Mapping, positions) -> list[tuple[float, float, float]]:
    """Sample normalized positions; retain Matplotlib's original lookup behavior."""
    if gradient["kind"] == "matplotlib":
        if gradient["name"] in _COLORBREWER_COLORS:
            lookup = _colorbrewer_lookup(gradient["name"], gradient["reverse"])
            return [(0., 0., 0.) if math.isnan(value) else lookup[min(255, int(max(0., min(1., value)) * 256))]
                    for value in map(float, positions)]
        return _colormap(gradient["name"], gradient["reverse"])([float(p) for p in positions])[:, :3].tolist()
    stops = gradient["stops"]
    colors = [_rgb(color) for _, color in stops]
    result = []
    for value in positions:
        value = min(1.0, max(0.0, float(value)))
        if gradient["reverse"]:
            value = 1.0 - value
        if value <= stops[0][0]:
            result.append(colors[0])
            continue
        if value >= stops[-1][0]:
            result.append(colors[-1])
            continue
        index = next((i for i in range(1, len(stops)) if value <= stops[i][0]), len(stops) - 1)
        low, high = stops[index - 1][0], stops[index][0]
        fraction = (value - low) / (high - low)
        result.append(tuple(a + fraction * (b - a) for a, b in zip(colors[index - 1], colors[index])))
    return result


def gradient_label(gradient: Mapping) -> str:
    name = gradient["name"] if gradient["kind"] == "matplotlib" else "Custom"
    return name + (" (reversed)" if gradient["reverse"] else "")


def gradient_style(gradient: Mapping) -> dict:
    """Include endpoint fields for older readers alongside the full definition."""
    colors = sample_gradient(gradient, [0.0, 1.0])
    endpoints = ["#" + "".join(f"{round(c * 255):02x}" for c in color) for color in colors]
    return {"gradient": read_gradient({"gradient": gradient}),
            "gradient_start": endpoints[0], "gradient_end": endpoints[1]}


def custom_copy(gradient: Mapping, count: int = 9) -> dict:
    """Explicit editable approximation of a preset; never relabel it as original."""
    positions = [i / (count - 1) for i in range(count)]
    colors = sample_gradient(gradient, positions)
    result = dict(gradient, kind="custom", name="Custom", reverse=False,
                  stops=[[p, "#" + "".join(f"{round(c * 255):02x}" for c in rgb)]
                         for p, rgb in zip(positions, colors)])
    return read_gradient({"gradient": result})


def gradient_value_ticks(gradient: Mapping, value_range):
    """Values at the ramp's start, center and end under the rendering contract."""
    if value_range is None:
        return None
    low, high = value_range
    if gradient['category'] == 'diverging':
        center = gradient['center']
        extent = max(abs(low - center), abs(high - center), 1e-9)
        return center - extent, center, center + extent
    if gradient['category'] == 'cyclic':
        start, period = gradient['start'], gradient['period']
        return start, start + period / 2, start + period
    return low, low / 2 + high / 2, high


def map_gradient(values, style: Mapping):
    """Return aligned RGB values, or None if no numeric values exist.

    Nonfinite values retain the legacy low-end color. Callers can preserve their
    existing missing-data fallback. Diverging extents are symmetric about center;
    cyclic values wrap into the specified start/period interval.
    """
    import numpy as np

    values = np.asarray(values, dtype=np.float64)
    finite = np.isfinite(values)
    if not np.any(finite):
        return None
    gradient = read_gradient(style)
    valid = values[finite]
    normalized = np.zeros(values.shape, dtype=np.float64)
    category = gradient["category"]
    if category == "diverging":
        center = gradient["center"]
        extent = max(abs(float(valid.min()) - center), abs(float(valid.max()) - center), 1e-9)
        normalized[finite] = 0.5 + (valid - center) / (2 * extent)
    elif category == "cyclic":
        normalized[finite] = ((valid - gradient["start"]) % gradient["period"]) / gradient["period"]
    else:
        low = float(valid.min())
        normalized[finite] = (valid - low) / max(float(valid.max()) - low, 1e-9)
    normalized = np.clip(normalized, 0, 1)
    if gradient["kind"] == "matplotlib":
        return np.asarray(_colormap(gradient["name"], gradient["reverse"])(normalized)[:, :3], dtype=np.float32)
    if gradient["reverse"]:
        normalized = 1 - normalized
    positions, colors = zip(*gradient["stops"])
    rgb = np.asarray([_rgb(color) for color in colors])
    return np.column_stack([np.interp(normalized, positions, rgb[:, channel]) for channel in range(3)]).astype(np.float32)
