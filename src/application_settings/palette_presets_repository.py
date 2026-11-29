"""Application-wide storage of named categorical palettes."""
from pathlib import Path
from uuid import uuid4

from DiscoveryArea.presets_repository import PresetRepository
from shared.persistence import json_store


def default_palette_presets_root():
    from shared.paths import application_data_root
    return application_data_root() / 'presets' / 'palettes'


class PalettePresetsRepository:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else default_palette_presets_root()
        self._presets = PresetRepository(self.root, create=False)

    def list_payloads(self):
        return [(entry.path.stem, self._presets.load_payload_from_path(entry.path))
                for entry in sorted(self._presets.list_entries(), key=lambda item: item.label.casefold())]

    def save(self, name, colors, *, identifier=None):
        if identifier is not None:
            if Path(identifier).name != identifier or not identifier:
                raise ValueError('Invalid custom palette identifier.')
            path = self.root / f'{identifier}.json'
            if path.is_symlink() or not path.is_file():
                raise ValueError('The custom palette no longer exists.')
        else:
            identifier = uuid4().hex
        json_store.write_json(self.root / f'{identifier}.json', {'name': name, 'colors': colors})
        return identifier
