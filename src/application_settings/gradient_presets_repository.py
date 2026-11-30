"""Atomic, application-wide storage of reusable color gradients."""
from pathlib import Path
from uuid import uuid4

from DiscoveryArea.presets_repository import PresetRepository
from shared.persistence import json_store


def default_gradient_presets_root():
    from shared.paths import application_data_root

    return application_data_root() / 'presets' / 'gradients'


class GradientPresetsRepository:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else default_gradient_presets_root()
        self._presets = PresetRepository(self.root, create=False)

    def list_entries(self):
        return sorted(self._presets.list_entries(), key=lambda entry: (entry.label.casefold(), entry.path.name))

    def load(self, path):
        return self._presets.load_payload_from_path(path)

    def save(self, name, gradient, *, identifier=None):
        if identifier is not None:
            if Path(identifier).name != identifier or not identifier:
                raise ValueError('Invalid custom gradient identifier.')
            path = self.root / f'{identifier}.json'
            if path.is_symlink() or not path.is_file():
                raise ValueError('The custom gradient no longer exists.')
        else:
            path = self.root / f'{uuid4().hex}.json'
        json_store.write_json(path, {'name': name, 'gradient': gradient})
        return path.stem

    def delete(self, paths):
        paths = [Path(value).absolute() for value in dict.fromkeys(paths)]
        for path in paths:
            if path.parent != self.root.absolute() or path.suffix != '.json' or path.is_symlink():
                raise ValueError('Only saved custom gradients can be deleted here.')
        removed, failures = [], []
        for path in paths:
            try:
                path.unlink()
                removed.append(path)
            except OSError as exc:
                failures.append(f'{path.name}: {exc}')
        return removed, failures
