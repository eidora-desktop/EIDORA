"""Reproduce the stored 60-color EIDORA palettes, retaining their original 15 colors.

Run with the project Python environment. Generation is offline; the application
loads the resulting JSON and never searches an RGB grid during startup.
"""
import json
from pathlib import Path

import numpy as np


def oklab(rgb):
    linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    lms = linear @ np.array([[.4122214708, .2119034982, .0883024619],
                             [.5363325363, .6806995451, .2817188376],
                             [.0514459929, .1073969566, .6299787005]])
    return np.cbrt(lms) @ np.array([[.2104542553, 1.9779984951, .0259040371],
                                   [.793617785, -2.428592205, .7827717662],
                                   [-.0040720468, .4505937099, -.808675766]])


def extend(entry, size):
    settings = entry['generation']
    levels = sorted(set(range(0, 256, settings['rgb_grid_step'])) | {255})
    rgb = np.array(np.meshgrid(levels, levels, levels, indexing='ij')).reshape(3, -1).T
    lab = oklab(rgb / 255.)
    low, high = settings['lightness_range']
    chroma_low, chroma_high = settings['chroma_range']
    chroma = np.linalg.norm(lab[:, 1:], axis=1)
    mask = (lab[:, 0] >= low) & (lab[:, 0] <= high) & (chroma >= chroma_low) & (chroma <= chroma_high)
    rgb, lab = rgb[mask], lab[mask]
    colors = list(entry['colors'][:15])
    seeds = np.array([[int(color[i:i+2], 16) for i in (1, 3, 5)] for color in colors])
    distances = np.full(len(rgb), np.inf)
    for seed in oklab(seeds / 255.):
        distances = np.minimum(distances, np.sum((lab - seed) ** 2, axis=1))
    while len(colors) < size:
        index = int(np.argmax(distances))
        colors.append('#{:02x}{:02x}{:02x}'.format(*rgb[index]))
        distances = np.minimum(distances, np.sum((lab - lab[index]) ** 2, axis=1))
    return colors


if __name__ == '__main__':
    path = Path(__file__).resolve().parents[1] / 'src/DiscoveryArea/palettes.json'
    config = json.loads(path.read_text())
    for entry in config['palettes']:
        if entry.get('category') == 'EIDORA':
            entry['colors'] = extend(entry, config['max_categorical_values'])
            entry['generation']['extension'] = 'Continue maximin from the original 15 colors; RGB-ascending tie order'
    default = next(entry for entry in config['palettes'] if entry['id'] == config['default_palette'])
    distinct = next(entry for entry in config['palettes'] if entry['id'] == 'distinct_60')
    config['automatic_colors'] = extend(dict(distinct, colors=default['colors']), config['max_categorical_values'])
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + '\n')
