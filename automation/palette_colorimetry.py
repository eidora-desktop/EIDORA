"""sRGB/D65 colorimetry for offline categorical palette generation.

CIEDE2000 equations: Sharma, Wu & Dalal (2005), doi:10.1002/col.20070.
https://www.hajim.rochester.edu/ece/sites/gsharma/ciede2000/
The implementation uses the standard kL = kC = kH = 1 weights.
"""
import numpy as np


def srgb_to_lab(rgb):
    """Convert sRGB values in [0, 1] to CIELAB, using the sRGB D65 white."""
    rgb = np.asarray(rgb, dtype=float)
    linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    xyz = linear @ np.array([[.4124564, .3575761, .1804375],
                             [.2126729, .7151522, .0721750],
                             [.0193339, .1191920, .9503041]]).T
    relative = xyz / np.array([.95047, 1., 1.08883])
    response = np.where(relative > (6 / 29) ** 3, np.cbrt(relative),
                        relative / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack([116 * response[..., 1] - 16,
                     500 * (response[..., 0] - response[..., 1]),
                     200 * (response[..., 1] - response[..., 2])], axis=-1)


def delta_e_2000(first, second):
    """CIEDE2000 difference for broadcastable arrays ending in L*, a*, b*."""
    lightness1, a1, b1 = np.moveaxis(np.asarray(first, dtype=float), -1, 0)
    lightness2, a2, b2 = np.moveaxis(np.asarray(second, dtype=float), -1, 0)
    mean_chroma = (np.hypot(a1, b1) + np.hypot(a2, b2)) / 2
    correction = .5 * (1 - np.sqrt(mean_chroma ** 7 / (mean_chroma ** 7 + 25 ** 7)))
    a1, a2 = (1 + correction) * a1, (1 + correction) * a2
    chroma1, chroma2 = np.hypot(a1, b1), np.hypot(a2, b2)
    hue1 = np.degrees(np.arctan2(b1, a1)) % 360
    hue2 = np.degrees(np.arctan2(b2, a2)) % 360
    achromatic = chroma1 * chroma2 == 0

    hue_change = hue2 - hue1
    hue_change = np.where(hue_change > 180, hue_change - 360,
                          np.where(hue_change < -180, hue_change + 360, hue_change))
    hue_change = np.where(achromatic, 0, hue_change)
    delta_hue = 2 * np.sqrt(chroma1 * chroma2) * np.sin(np.radians(hue_change / 2))
    delta_lightness = lightness2 - lightness1
    delta_chroma = chroma2 - chroma1

    mean_lightness = (lightness1 + lightness2) / 2
    mean_chroma = (chroma1 + chroma2) / 2
    hue_sum = hue1 + hue2
    mean_hue = np.where(np.abs(hue1 - hue2) <= 180, hue_sum / 2,
                        np.where(hue_sum < 360, (hue_sum + 360) / 2, (hue_sum - 360) / 2))
    mean_hue = np.where(achromatic, hue_sum, mean_hue)
    hue_scale = (1 - .17 * np.cos(np.radians(mean_hue - 30))
                 + .24 * np.cos(np.radians(2 * mean_hue))
                 + .32 * np.cos(np.radians(3 * mean_hue + 6))
                 - .20 * np.cos(np.radians(4 * mean_hue - 63)))
    rotation = (-2 * np.sqrt(mean_chroma ** 7 / (mean_chroma ** 7 + 25 ** 7))
                * np.sin(np.radians(60 * np.exp(-((mean_hue - 275) / 25) ** 2))))
    lightness_scale = 1 + .015 * (mean_lightness - 50) ** 2 / np.sqrt(20 + (mean_lightness - 50) ** 2)
    chroma_scale = 1 + .045 * mean_chroma
    hue_scale = 1 + .015 * mean_chroma * hue_scale
    delta_lightness /= lightness_scale
    delta_chroma /= chroma_scale
    delta_hue /= hue_scale
    squared = (delta_lightness ** 2 + delta_chroma ** 2 + delta_hue ** 2
               + rotation * delta_chroma * delta_hue)
    return np.sqrt(np.maximum(0, squared))


def hue_angle(lab):
    """CIELAB hue angle in degrees; palette candidates exclude neutral grays."""
    return np.degrees(np.arctan2(lab[..., 2], lab[..., 1])) % 360


def hue_distance(first, second):
    """Shortest angular hue separation, including across the 0/360 boundary."""
    return np.abs((first - second + 180) % 360 - 180)
