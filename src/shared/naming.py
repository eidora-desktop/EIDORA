"""Name validation shared by naming popovers, setup forms, and services."""
from collections.abc import Callable, Iterable


def name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def available_name(name: str, existing_names: Iterable[str]) -> str:
    """Keep the requested name when available, otherwise append _2, _3, …."""
    base = name.strip()
    if not base:
        raise ValueError("Enter a name.")
    existing = {name_key(value) for value in existing_names}
    candidate, suffix = base, 2
    while name_key(candidate) in existing:
        candidate = f"{base}_{suffix}"
        suffix += 1
    return candidate


def name_error(
    name: str,
    existing_names: Iterable[str] = (),
    *,
    normalize: Callable[[str], str] = name_key,
    empty_message: str = "Enter a name.",
    duplicate_message: str = "This name already exists.",
) -> str:
    if not name.strip():
        return empty_message
    key = normalize(name)
    if any(key == normalize(existing) for existing in existing_names):
        return duplicate_message
    return ""
