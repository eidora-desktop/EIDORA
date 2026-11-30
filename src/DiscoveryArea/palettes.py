from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files

from PySide6 import QtGui


# Explicit, ordered colors are shared by menus and automatic assignments.
_CONFIG = json.loads(files("DiscoveryArea").joinpath("palettes.json").read_text(encoding="utf-8"))
MAX_CATEGORICAL_VALUES = int(_CONFIG["max_categorical_values"])
CATEGORICAL_PALETTES = tuple(
    (entry["label"], tuple(entry["colors"])) for entry in _CONFIG["palettes"]
)
_DEFAULT_COLORS = next(
    tuple(entry["colors"]) for entry in _CONFIG["palettes"]
    if entry["id"] == _CONFIG["default_palette"]
)
DISTINCT_BASE_COLORS = _DEFAULT_COLORS
_AUTOMATIC_COLORS = tuple(_CONFIG['automatic_colors'])
PALETTES = {entry['id']: entry for entry in _CONFIG['palettes']}
_EXTENSION_COLORS = tuple(dict.fromkeys(
    color for entry in PALETTES.values() if entry['category'] == 'EIDORA'
    for color in entry['colors']
))


def default_categorical_palette() -> tuple[str, ...]:
    return _DEFAULT_COLORS


def palette_options() -> tuple[tuple[str, tuple[str, ...]], ...]:
    return CATEGORICAL_PALETTES


def matching_palette_id(colors) -> str | None:
    """Recover a palette from older appearances that stored only color mappings."""
    colors = [str(color).strip().lower() for color in colors]
    if not colors or len(set(colors)) != len(colors):
        return None
    return next((identifier for identifier, entry in PALETTES.items()
                 if set(colors).issubset(entry['colors'])), None)


def distinct_palette(count: int, *, fallback: list[str] | tuple[str, ...] | None = None) -> list[str]:
    if count <= 0:
        return []
    colors: list[str] = []
    seen: set[str] = set()

    seeds = tuple(fallback or _AUTOMATIC_COLORS)
    for value in seeds:
        color = QtGui.QColor(str(value))
        if not color.isValid():
            continue
        key = color.name().lower()
        if key not in seen:
            seen.add(key)
            colors.append(key)
        if len(colors) >= count:
            return colors
    while len(colors) < count:
        colors.append(_extension_color(tuple(sorted(seen))))
        seen.add(colors[-1])
    return colors


@lru_cache(maxsize=8192)
def _oklab(color: str) -> tuple[float, float, float]:
    rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
    l = (.4122214708 * r + .5363325363 * g + .0514459929 * b) ** (1 / 3)
    m = (.2119034982 * r + .6806995451 * g + .1073969566 * b) ** (1 / 3)
    s = (.0883024619 * r + .2817188376 * g + .6299787005 * b) ** (1 / 3)
    return (.2104542553 * l + .793617785 * m - .0040720468 * s,
            1.9779984951 * l - 2.428592205 * m + .4505937099 * s,
            .0259040371 * l + .7827717662 * m - .808675766 * s)


@lru_cache(maxsize=512)
def _extension_color(used: tuple[str, ...]) -> str:
    """Maximize the nearest Oklab distance without moving an existing color."""
    candidates = [color for color in _EXTENSION_COLORS if color not in used]
    if not candidates:
        # Preserve older saved groups/areas larger than the selectable palettes.
        # An odd multiplier visits every RGB value, without an arbitrary second
        # palette-size ceiling. Compare a bounded, deterministic candidate set.
        used_set = set(used)
        for index in range(1 << 24):
            color = f'#{(index * 0x9e3779) & 0xffffff:06x}'
            if color not in used_set and .42 <= _oklab(color)[0] <= .82:
                candidates.append(color)
                if len(candidates) == 256:
                    break
    if not candidates:
        raise ValueError('No unused categorical colors available')
    labs = [_oklab(color) for color in used]
    def separation(color):
        lab = _oklab(color)
        return min((sum((a - b) ** 2 for a, b in zip(lab, other)) for other in labs), default=1.)
    return max(candidates, key=separation)


def next_unused_color(used_colors: list[str] | tuple[str, ...], *, palette_id: str | None = None, colors=None) -> str:
    """Choose by color identity, never by the row's position."""
    used = {
        QtGui.QColor(str(value).strip()).name().lower()
        for value in used_colors if QtGui.QColor(str(value).strip()).isValid()
    }
    palette = colors if colors is not None else PALETTES.get(palette_id, {}).get('colors', _AUTOMATIC_COLORS)
    for color in palette:
        if color not in used:
            return color
    return _extension_color(tuple(sorted(used)))


def next_unused_area_color(used_colors: list[str] | tuple[str, ...]) -> str:
    return next_unused_color(used_colors)
