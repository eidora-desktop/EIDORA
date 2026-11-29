"""Named gradients shared by projects, point fills, and borders."""
from application_settings.gradient_presets_repository import GradientPresetsRepository
from shared.color_gradients import read_gradient
from shared.naming import name_error, name_key


class GradientPresetsService:
    def __init__(self, repository=None):
        self.repository = repository if repository is not None else GradientPresetsRepository()

    @staticmethod
    def normalize_name(name):
        return ' '.join(str(name).split())

    def list_presets(self):
        presets = {}
        for entry in self.repository.list_entries():
            payload = self.repository.load(entry.path)
            if not isinstance(payload, dict) or not isinstance(payload.get('gradient'), dict):
                continue
            gradient = read_gradient(payload)
            gradient['preset_id'] = entry.path.stem
            presets[entry.path.stem] = (entry.label, gradient)
        return presets

    def name_error(self, name, *, allow_overwrite=False):
        name = self.normalize_name(name)
        return name_error(
            name, () if allow_overwrite else (entry.label for entry in self.repository.list_entries()),
            empty_message='Enter a gradient name.',
            duplicate_message='A gradient with this name already exists.',
        )

    def save(self, name, gradient, *, overwrite=False):
        name = self.normalize_name(name)
        error = self.name_error(name, allow_overwrite=overwrite)
        if error:
            raise ValueError(error)
        gradient = read_gradient({'gradient': gradient})
        gradient.pop('preset_id', None)
        identifier = None
        if overwrite:
            match = next(((key, label) for key, (label, _) in self.list_presets().items()
                          if name_key(label) == name_key(name)), None)
            if match is not None:
                identifier, name = match
        identifier = self.repository.save(name, gradient, identifier=identifier)
        return dict(gradient, preset_id=identifier)
