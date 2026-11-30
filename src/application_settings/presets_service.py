"""Global and project preset browsing with checked bulk deletion."""
from application_settings.presets_repository import PRESET_TYPES, ProjectPresetsRepository
from application_settings.gradient_presets_repository import GradientPresetsRepository


class PresetsService:
    def __init__(self, projects):
        self.projects = projects
        self.gradients = GradientPresetsRepository()

    def list_projects(self, current=None):
        projects = self.projects.list_known_projects()
        if current is not None:
            projects = [current, *(project for project in projects if project.root != current.root)]
        return projects

    def list_groups(self, project):
        if project is None:
            entries = self.gradients.list_entries()
            return [('Custom Gradients', entries)] if entries else []
        self.projects.inspect_project(project.root)
        return ProjectPresetsRepository(project).list_groups()

    def list_catalog(self, current=None):
        """Group each preset type by its nonempty owning projects."""
        catalog = {kind: [] for kind, _ in PRESET_TYPES}
        catalog['gradients'] = []
        projects = {}
        for project in self.list_projects(current):
            projects.setdefault(project.root.resolve(), project)
        kinds = {title: kind for kind, title in PRESET_TYPES}
        for project in projects.values():
            for title, entries in self.list_groups(project):
                catalog[kinds[title]].append((project, entries))
        gradients = self.gradients.list_entries()
        if gradients:
            catalog['gradients'].append((None, gradients))
        return catalog

    def delete(self, project, paths):
        if project is None:
            return self.gradients.delete(paths)
        repository, paths = self._checked_project_paths(project, paths)
        return repository.delete_paths(paths)

    def gradient_previews(self, entries, width=96):
        """Read and sample saved colors in the catalog worker, without Qt."""
        from shared.color_gradients import read_gradient, sample_gradient

        previews = {}
        for entry in entries:
            payload = self.gradients.load(entry.path)
            if not isinstance(payload, dict) or not isinstance(payload.get('gradient'), dict):
                continue
            colors = sample_gradient(read_gradient(payload), [i / (width - 1) for i in range(width)])
            previews[str(entry.path)] = bytes(round(channel * 255) for rgb in colors for channel in rgb)
        return previews

    def _checked_project_paths(self, project, paths):
        self.projects.inspect_project(project.root)
        repository = ProjectPresetsRepository(project)
        paths = repository.validate_paths(paths)
        references = repository.required_references()
        blocked = [f"{path.name}: used by {', '.join(sorted(references[path.resolve()]))}"
                   for path in paths if path.resolve() in references]
        if blocked:
            raise ValueError("No presets were deleted. These presets are still required:\n\n" + "\n".join(blocked))
        return repository, paths

    def delete_projects(self, selections):
        """Check every project's references before deleting any selected preset."""
        checked = [(project, *self._checked_project_paths(project, paths))
                   for project, paths in selections]
        removed, failures, changed = [], [], []
        for project, repository, paths in checked:
            deleted, errors = repository.delete_paths(paths)
            removed.extend(deleted)
            failures.extend(f'{project.name}: {error}' for error in errors)
            if deleted:
                changed.append(project)
        return removed, failures, changed
