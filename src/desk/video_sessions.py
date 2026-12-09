"""Named, user-designated time ranges ("sessions") a user can carve out
of a project's recording history (TODO `9a5c105`), so the Video
Timeline widget (`desk_widgets/video_timeline/`) can show just one
deliberately-scoped chunk of recordings instead of always showing
everything at once.

Shared, project-level data, not tied to one widget instance's own
widget-local storage: a session describes a real stretch of recorded
time, the same thing to every placed Video Timeline instance, and
should still exist even if the instance that created it is removed.
Stored as one JSON file, `.desk_temp/video-timeline-sessions.json` --
the same directory `recording_catalog`'s recordings and
`transcript_pool`'s transcript sessions already live in (gitignored,
project-local). Plain, non-Qt module, the same "shared logic lives in
`src/desk/`" posture those two modules already use.
"""
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

SESSIONS_FILENAME = "video-timeline-sessions.json"


@dataclass(frozen=True)
class Session:
    id: str
    name: str
    start_ms: int
    end_ms: int


def sessions_path(desk_dir: Path) -> Path:
    return desk_dir / ".desk_temp" / SESSIONS_FILENAME


def new_session_id() -> str:
    """Sortable (starts with a wall-clock timestamp, like
    `desk.widget_logs.new_recording_id`'s own `rec-<ms>-<hex>` shape),
    unique per session."""
    return f"sess-{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}"


def load_sessions(desk_dir: Path) -> list[Session]:
    """A missing or malformed file degrades to an empty list, never an
    exception -- the same graceful-degradation posture
    `recording_catalog.scan` already uses for a missing/bad recordings
    directory. One bad entry inside an otherwise-valid file is skipped
    on its own, not fatal to the rest."""
    path = sessions_path(desk_dir)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    sessions = []
    for item in data.get("sessions", []) if isinstance(data, dict) else []:
        try:
            sessions.append(
                Session(
                    id=str(item["id"]),
                    name=str(item["name"]),
                    start_ms=int(item["start_ms"]),
                    end_ms=int(item["end_ms"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return sessions


def save_sessions(desk_dir: Path, sessions: list[Session]) -> None:
    """Atomic (`tmp` + `os.replace`, the same shape `desk.record_store
    ._write` already uses) so a crash mid-save can't corrupt the file
    for the next reader."""
    path = sessions_path(desk_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"sessions": [asdict(s) for s in sessions]}, indent=2), encoding="utf-8")
    os.replace(tmp, path)
