"""Reproduce EIDORA's 60-color palettes with distinct, alternating hues.

Generation is offline. The application loads stored arrays, with no new runtime
dependencies. Published palettes and automatic assignments are left unchanged.
"""
import json
from pathlib import Path

import numpy as np

if __package__:
    from .palette_colorimetry import delta_e_2000, hue_angle, hue_distance, srgb_to_lab
else:
    from palette_colorimetry import delta_e_2000, hue_angle, hue_distance, srgb_to_lab


def candidate_colors(settings):
    """Enumerate the style's allowed sRGB grid in ascending RGB order."""
    levels = sorted(set(range(0, 256, settings['rgb_grid_step'])) | {255})
    rgb = np.array(np.meshgrid(levels, levels, levels, indexing='ij')).reshape(3, -1).T
    lab = srgb_to_lab(rgb / 255.)
    low, high = settings['lightness_range']
    chroma_low, chroma_high = settings['chroma_range']
    chroma = np.linalg.norm(lab[:, 1:], axis=1)
    value = rgb.max(axis=1) / 255.
    saturation = np.divide(np.ptp(rgb, axis=1), rgb.max(axis=1),
                           out=np.zeros(len(rgb)), where=value > 0)
    mask = ((lab[:, 0] >= low) & (lab[:, 0] <= high)
            & (chroma >= chroma_low) & (chroma <= chroma_high)
            & (value >= settings.get('min_value', 0))
            & (saturation >= settings.get('min_saturation', 0)))
    return rgb[mask], lab[mask]


def ordered_colors(lab, size, start, settings, distance_cache):
    """Balance distance from all prior colors with contrast to the last color.

    Neighbor hue/distance limits are hard constraints. Among eligible candidates,
    retain at least 90% (configurable) of the best nearest-prior distance, then
    choose the strongest contrast to the last color. Never silently relax a rule.
    """
    hues = hue_angle(lab)
    nearest = np.full(len(lab), np.inf)
    indices, separation = [], []
    minimum = np.inf
    for position in range(size):
        if position == 0:
            index = start
        else:
            previous = indices[-1]
            adjacent = distance_cache[previous]
            available = ((nearest > 1e-10)
                         & (hue_distance(hues, hues[previous]) >= settings['min_adjacent_hue'])
                         & (adjacent >= settings['min_adjacent_delta_e']))
            if not available.any():
                return None
            threshold = nearest[available].max() * settings['nearest_retention']
            eligible = available & (nearest >= threshold)
            # First maximum breaks exact ties by ascending RGB.
            index = int(np.argmax(np.where(eligible, adjacent, -np.inf)))
        minimum = min(minimum, nearest[index])
        indices.append(index)
        separation.append(minimum)
        if index not in distance_cache:
            distance_cache[index] = delta_e_2000(lab, lab[index])
        nearest = np.minimum(nearest, distance_cache[index])
    return np.array(indices), np.array(separation)


def generate(entry, size):
    """Compare starts spread across the gamut, favoring well-separated prefixes."""
    settings = entry['generation']
    rgb, lab = candidate_colors(settings)
    if not 2 <= size <= len(lab):
        raise ValueError('Palette size must fit the candidate grid and be at least two')
    prefixes = np.array(settings['score_prefixes'])
    if not len(prefixes) or np.any(prefixes < 2) or np.any(prefixes > size):
        raise ValueError('Scored prefixes must be between two and the palette size')
    seed = np.array([[int(settings['seed'][i:i + 2], 16) for i in (1, 3, 5)]])
    index = int(np.argmin(delta_e_2000(lab, srgb_to_lab(seed / 255.)[0])))
    nearest = np.full(len(lab), np.inf)
    starts, distance_cache = [], {}
    # Unconstrained maximin spreads the trial starts across the full style gamut.
    for _ in range(min(settings['seed_trials'], len(lab))):
        starts.append(index)
        distance_cache[index] = delta_e_2000(lab, lab[index])
        nearest = np.minimum(nearest, distance_cache[index])
        index = int(np.argmax(nearest))
    best_score, best_indices = -np.inf, None
    for start in sorted(starts):
        result = ordered_colors(lab, size, start, settings, distance_cache)
        if result is None:
            continue
        indices, separation = result
        score = float(np.log(separation[prefixes - 1]).mean())
        if score > best_score:
            best_score, best_indices = score, indices
    if best_indices is None:
        raise ValueError('No palette satisfies the neighbor contrast constraints')
    return ['#{:02x}{:02x}{:02x}'.format(*rgb[index]) for index in best_indices]


if __name__ == '__main__':
    path = Path(__file__).resolve().parents[1] / 'src/DiscoveryArea/palettes.json'
    config = json.loads(path.read_text())
    for entry in config['palettes']:
        if entry.get('category') == 'EIDORA':
            entry['colors'] = generate(entry, config['max_categorical_values'])
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + '\n')
