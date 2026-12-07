"""Project-local paths stay relative on disk and absolute at runtime."""
from pathlib import Path, PureWindowsPath


def owned_child_path(project_root: Path, parent: Path, identifier: str) -> Path:
    """Resolve an owned directory without accepting path syntax or linked ancestors."""
    if (not identifier or identifier in {".", ".."}
            or any(value in identifier for value in ("/", "\\", ":", "\0"))
            or identifier.endswith((".", " "))):
        raise ValueError("Invalid storage identifier.")
    root = Path(project_root).absolute()
    target = Path(parent).absolute() / identifier
    try:
        parts = target.relative_to(root).parts
    except ValueError:
        raise ValueError("Storage path must remain inside the project.") from None
    current = root
    for part in parts:
        if part in {".", ".."}:
            raise ValueError("Storage path must remain inside the project.")
        current = current / part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            raise ValueError("Storage path must not follow linked directories.")
    return target


class ProjectPaths:
    def __init__(self, root: Path | None):
        self.root = Path(root).resolve() if root is not None else None

    def encode(self, value: Path | str | None, *, resolved: bool = False) -> str:
        if not value:
            return ""
        text = str(value)
        if self.root is None:
            return text
        path = Path(text)
        if not path.is_absolute():
            if PureWindowsPath(text).is_absolute():
                return text
            return text.replace("\\", "/")
        try:
            return (path if resolved else path.resolve()).relative_to(self.root).as_posix()
        except ValueError:
            return text

    def decode(self, value: Path | str | None) -> str:
        if not value:
            return ""
        text = str(value)
        if self.root is None or Path(text).is_absolute() or PureWindowsPath(text).is_absolute():
            return text
        return str(self.root.joinpath(*text.replace("\\", "/").split("/")).resolve())

    def key(self, value: str, *, encode: bool = False) -> str:
        if not value or value == "random" or value.startswith("run:") or not any(separator in value for separator in ("/", "\\")):
            return value
        return self.encode(value) if encode else self.decode(value)


def repository_paths(database: Path, root: Path | None, directory: str) -> ProjectPaths:
    # Retain the existing constructor API for callers using canonical stores.
    if root is None and Path(database).parent.name == directory:
        root = Path(database).parent.parent
    return ProjectPaths(root)
