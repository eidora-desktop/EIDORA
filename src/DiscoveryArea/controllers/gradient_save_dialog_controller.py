"""Feature validation and saving for the shared naming dialog."""
from shared.qt.name_dialog import NameDialogController


class GradientSaveDialogController:
    def __init__(self, service, gradient, *, source_preset_id=None):
        self.service = service
        self.gradient = gradient
        self.saved_gradient = None
        try:
            presets = self.service.list_presets()
        except OSError:
            presets = {}  # Saving reports the read failure inline and keeps the prompt open.
        source = presets.get(source_preset_id or gradient.get('preset_id'))
        self.prompt = NameDialogController(
            'Save Gradient', text=source[0] if source else '',
            existing_names=[label for label, _ in presets.values()], overwrite_existing=True,
            validate=self._name_error, on_accept=self._save,
        )

    def _name_error(self, name):
        try:
            return self.service.name_error(name, allow_overwrite=True)
        except OSError as exc:
            return f'Could not read saved gradients: {exc}'

    def _save(self, name):
        try:
            self.saved_gradient = self.service.save(name, self.gradient, overwrite=True)
        except (OSError, ValueError) as exc:
            return str(exc)
        return None

    def exec(self):
        try:
            self.prompt.exec()
            return self.saved_gradient
        finally:
            self.prompt = None
