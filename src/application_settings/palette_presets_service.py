"""Validate and share reusable categorical color sequences."""
import re

from application_settings.palette_presets_repository import PalettePresetsRepository
from shared.naming import name_error, name_key


class PalettePresetsService:
    def __init__(self, repository=None):
        self.repository = repository if repository is not None else PalettePresetsRepository()

    @staticmethod
    def normalize_colors(colors):
        if not isinstance(colors, (list, tuple)) or not 1 <= len(colors) <= 60:
            raise ValueError('A palette needs between 1 and 60 colors.')
        result = [str(color).strip().lower() for color in colors]
        if any(not re.fullmatch(r'#[0-9a-f]{6}', color) for color in result):
            raise ValueError('Palette colors must be hexadecimal RGB colors.')
        return result

    def list_presets(self):
        entries = {}
        for identifier, payload in self.repository.list_payloads():
            if not isinstance(payload, dict):
                continue
            try:
                colors = self.normalize_colors(payload.get('colors'))
            except ValueError:
                continue
            entries[f'custom:{identifier}'] = dict(label=str(payload.get('name') or 'Custom'),
                                                  colors=colors, category='Custom')
        return entries

    def name_error(self, name, *, allow_overwrite=False):
        return name_error(' '.join(str(name).split()),
                          [] if allow_overwrite else [entry['label'] for entry in self.list_presets().values()],
                          empty_message='Enter a palette name.',
                          duplicate_message='A palette with this name already exists.')

    @classmethod
    def edited_colors(cls, colors, baseline, mapping):
        """Merge category edits by original color, preserving unused preset slots."""
        result = cls.normalize_colors(colors)
        used = set()
        for label, color in mapping.items():
            original = baseline.get(label, color)
            slot = next((i for i, value in enumerate(colors) if i not in used and value == original), None)
            if slot is None:
                # New categories may have received extension colors since selection.
                if color not in result:
                    result.append(color)
            else:
                used.add(slot)
                if color != original:
                    result[slot] = color
        return cls.normalize_colors(result)

    def save(self, name, colors, *, overwrite=False):
        name = ' '.join(str(name).split())
        error = self.name_error(name, allow_overwrite=overwrite)
        if error:
            raise ValueError(error)
        colors = self.normalize_colors(colors)
        identifier = None
        if overwrite:
            match = next(((key, entry) for key, entry in self.list_presets().items()
                          if name_key(entry['label']) == name_key(name)), None)
            if match is not None:
                key, entry = match
                identifier, name = key.removeprefix('custom:'), entry['label']
                colors += entry['colors'][len(colors):]
        return f'custom:{self.repository.save(name, colors, identifier=identifier)}'
