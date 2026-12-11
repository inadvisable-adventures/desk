from pathlib import Path

from desk.shell import current_context


def persist_path(path: Path | str | None) -> str | None:
    """The value a widget should store in its saved state for a file or
    directory path (TODO d16c5eb): a path inside the current Desk's
    directory is stored relative to it, in POSIX form, so a `.desk` file
    stays portable between checkouts and machines. A path outside the
    project (the only case that may stay absolute -- widgets already
    mark those "[EXTERNAL]") is stored as given. `None` for a missing or
    empty path."""
    if not path:
        return None
    path = Path(path)
    directory = current_context.get_current_desk_directory()
    if directory is not None and path.is_absolute():
        try:
            return path.resolve().relative_to(directory.resolve()).as_posix()
        except (ValueError, OSError):
            pass
    return str(path) if path.is_absolute() else path.as_posix()


def resolve_persisted_path(raw: str | None) -> Path | None:
    """Recovers a widget-local-storage path at Desk-restore time,
    tolerating a since-moved/deleted file gracefully (TODO 02eda20):
    returns None for a missing/empty value or one that no longer
    points at a real file, letting the caller fall back to its normal
    no-file-open placeholder state instead of adopting a bogus path.

    A relative value (what `persist_path` writes for anything inside the
    project) is resolved against the current Desk's directory; an
    absolute one -- an outside-the-project path, or an old value saved
    before TODO d16c5eb -- is used as-is, and is re-saved relative by
    the widget's next `get_widget_local_storage`."""
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        directory = current_context.get_current_desk_directory()
        if directory is None:
            return None
        path = directory / path
    if not path.is_file():
        return None
    return path
