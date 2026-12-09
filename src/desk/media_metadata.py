"""Per-media-file metadata (TODO c8a362c): a `<filename>.deskmetadata` JSON
sidecar holding tags about one file, plus its filesize at the time of
writing as the staleness check. The preferred way for Python code, the
Bridge API (`desk.metadata.*`) and the MCP tools (`desk_get_metadata`/
`desk_set_metadata`) to attach information to a media file. Format and the
Desk-standard tags: `tempui-media-metadata.md`.

File shape -- exactly these top-level properties:

    {"filename": "x.wav", "filesize": 123, "tags": {"audio": {...}}}

Location: next to the media file when a write there works; any `OSError`
(read-only media, no space, no permission) falls back to
`<desk>/.desk_temp/metadata/<hash of the absolute parent dir>/<filename>.deskmetadata`.
Reads try the adjacent file first, then the fallback.

Tag values are deliberately untyped here: this module stores whatever JSON
it is given under a non-empty string key. The documented tags are a
convention, not a schema.

Plain, thread-safe Python with no Qt, so DeskRecorder.app's own process
can use it too."""
import hashlib
import json
import os
import threading
from pathlib import Path

SUFFIX = ".deskmetadata"
FALLBACK_DIRNAME = "metadata"

_lock = threading.Lock()


class MetadataError(ValueError):
    """A message meant to be shown to the caller as-is."""


def _default_desk_dir() -> Path | None:
    """The current Desk's directory when running inside Desk (never imports the Shell itself:
    DeskRecorder.app's process uses this module too and must not load it)."""
    import sys

    context = sys.modules.get("desk.shell.current_context")
    if context is None:
        return None
    try:
        return context.get_current_desk_directory()
    except Exception:  # noqa: BLE001
        return None


def absolute_media_path(path: str | os.PathLike, desk_dir: Path | None = None) -> Path:
    """The full absolute path; a relative one resolves against the desk dir."""
    p = Path(path)
    if not p.is_absolute():
        base = desk_dir if desk_dir is not None else _default_desk_dir()
        p = (base if base is not None else Path.cwd()) / p
    return Path(os.path.abspath(p))


def adjacent_path(media: Path) -> Path:
    return media.with_name(media.name + SUFFIX)


def fallback_path(media: Path, desk_dir: Path) -> Path:
    digest = hashlib.sha256(str(media.parent.resolve()).encode("utf-8")).hexdigest()[:16]
    return desk_dir / ".desk_temp" / FALLBACK_DIRNAME / digest / (media.name + SUFFIX)


def _read_file(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("tags"), dict):
        return None
    return data


def _write_file(path: Path, media: Path, size: int, tags: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text(
            json.dumps({"filename": media.name, "filesize": size, "tags": tags}, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _find(media: Path, desk_dir: Path | None) -> tuple[Path | None, dict | None]:
    candidates = [adjacent_path(media)]
    if desk_dir is not None:
        candidates.append(fallback_path(media, desk_dir))
    for candidate in candidates:
        data = _read_file(candidate)
        if data is not None:
            return candidate, data
    return None, None


def _media_size(media: Path, expected: int | None) -> int:
    try:
        if not media.is_file():
            raise MetadataError(f"No such file: {media}")
        size = media.stat().st_size
    except OSError as e:
        raise MetadataError(f"Can't read {media}: {e}") from e
    if expected is not None and int(expected) != size:
        raise MetadataError(
            f"{media} is {size} bytes now, not the {int(expected)} the caller expected -- it changed; re-read it"
        )
    return size


def _result(media: Path, size: int, found: Path | None, data: dict | None, **extra) -> dict:
    stored = data.get("filesize") if data else None
    result = {
        "path": str(media),
        "filename": media.name,
        "filesize": size,
        "metadata_filesize": stored,
        "stale": data is not None and stored != size,
        "exists": data is not None,
        "metadata_file": str(found) if found else None,
        "tags": dict(data["tags"]) if data else {},
    }
    result.update(extra)
    return result


def get(path, desk_dir: Path | None = None, filesize: int | None = None) -> dict:
    """The file's tags plus where/how fresh they are. A missing metadata file is
    `exists: false` with empty tags, not an error; a missing media file is.
    `filesize`, if given, is what the caller believes the media file's size to be."""
    desk_dir = desk_dir if desk_dir is not None else _default_desk_dir()
    media = absolute_media_path(path, desk_dir)
    size = _media_size(media, filesize)
    found, data = _find(media, desk_dir)
    return _result(media, size, found, data)


def set_tags(path, tags: dict, desk_dir: Path | None = None, filesize: int | None = None) -> dict:
    """Merges `tags` into the file's metadata and stamps the current filesize. A value of
    `None` deletes that key. Metadata that is stale (the file changed since it was written)
    has its old tags dropped first, since they describe different content; the result then
    carries `discarded_stale: true`."""
    if not isinstance(tags, dict):
        raise MetadataError("tags must be an object mapping tag name to value")
    for key in tags:
        if not isinstance(key, str) or not key:
            raise MetadataError("tag names must be non-empty strings")
    desk_dir = desk_dir if desk_dir is not None else _default_desk_dir()
    media = absolute_media_path(path, desk_dir)
    size = _media_size(media, filesize)
    with _lock:
        found, data = _find(media, desk_dir)
        discarded = data is not None and data.get("filesize") != size
        merged = {} if data is None or discarded else dict(data["tags"])
        for key, value in tags.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        target = _store(media, size, merged, desk_dir)
        # A copy at the other location would shadow or contradict this one.
        if found is not None and found != target:
            try:
                found.unlink()
            except OSError:
                pass
    saved = {"filename": media.name, "filesize": size, "tags": merged}
    return _result(media, size, target, saved, discarded_stale=discarded)


def _store(media: Path, size: int, tags: dict, desk_dir: Path | None) -> Path:
    adjacent = adjacent_path(media)
    try:
        _write_file(adjacent, media, size, tags)
        return adjacent
    except OSError as adjacent_error:
        if desk_dir is None:
            raise MetadataError(
                f"Can't write next to {media} ({adjacent_error}) and no Desk directory is known for the fallback location"
            ) from adjacent_error
        fallback = fallback_path(media, desk_dir)
        try:
            _write_file(fallback, media, size, tags)
        except OSError as e:
            raise MetadataError(f"Can't write metadata for {media}: {e}") from e
        return fallback


def get_tag(path, name: str, desk_dir: Path | None = None, allow_stale: bool = False):
    """One tag's value, or None when absent (or stale and not allowed). Never raises for a
    missing media or metadata file -- for callers that only want a value if there is one."""
    try:
        info = get(path, desk_dir)
    except MetadataError:
        return None
    if info["stale"] and not allow_stale:
        return None
    return info["tags"].get(name)


def store_thumbnail(media, filename: str, data: bytes, desk_dir: Path | None = None) -> Path | None:
    """Writes `data` (e.g. a PNG-encoded still frame) colocated with
    wherever `media`'s own `.deskmetadata` sidecar lives or would live
    (TODO `dd10108`) -- adjacent to the media file if that's writable,
    this module's own per-parent-dir fallback under `.desk_temp/
    metadata/` otherwise, same resilience `set_tags`'s own internal
    `_store` already has for the sidecar itself. `filename` is the
    caller's own choice (`desk_widgets/video_timeline/widget.py` uses
    `f"{media.name}.<first|middle|last>.thumb.png"`); the caller is
    expected to record it in a tag (via `set_tags`) so a later read
    knows both where to look (this function, or `thumbnail_path`
    below) and which file to ask for, without needing to reconstruct
    a naming convention. Returns the path actually written, or `None`
    if neither location is writable -- a missing thumbnail is treated
    as gracefully absent, not an error, same posture `_find` already
    has for a missing metadata file."""
    desk_dir = desk_dir if desk_dir is not None else _default_desk_dir()
    media = absolute_media_path(media, desk_dir)
    candidates = [media.with_name(filename)]
    if desk_dir is not None:
        candidates.append(fallback_path(media, desk_dir).parent / filename)
    for candidate in candidates:
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            candidate.write_bytes(data)
            return candidate
        except OSError:
            continue
    return None


def thumbnail_path(media, filename: str, desk_dir: Path | None = None) -> Path | None:
    """Resolves a thumbnail `filename` (as returned by `store_thumbnail`,
    or read back from wherever a caller recorded one in a tag) to
    wherever it actually landed -- adjacent to the media file, or this
    module's own fallback directory, whichever one actually has it.
    `None` if neither does (the file was never written, or was since
    deleted)."""
    desk_dir = desk_dir if desk_dir is not None else _default_desk_dir()
    media = absolute_media_path(media, desk_dir)
    candidates = [media.with_name(filename)]
    if desk_dir is not None:
        candidates.append(fallback_path(media, desk_dir).parent / filename)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def recording_frame0_ms(path, desk_dir: Path | None = None) -> int | None:
    """Epoch ms of a DeskRecorder recording's first real frame/sample: the `recording` tag's
    `frame0_ms` (stale accepted -- the start moment is about when it began, not about its
    content, so a file that was later trimmed or repaired still began then), else the legacy
    `<path>.frame0_ms` file older recordings carry. None if neither exists."""
    tag = get_tag(path, "recording", desk_dir, allow_stale=True)
    if isinstance(tag, dict) and isinstance(tag.get("frame0_ms"), (int, float)):
        return int(tag["frame0_ms"])
    legacy = Path(f"{path}.frame0_ms")
    try:
        return int(legacy.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
