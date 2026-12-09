"""Enumerates DeskRecorder's own finished output: screen/camera videos,
standalone audio recordings, and transcript sessions.

Extracted from `desk_widgets/recordings/widget.py`'s own private
`_scan()`/`Entry` (TODO `9493c8d`) so a second widget
(`desk_widgets/video_timeline/`) doesn't have to hand-roll a third copy
of the same glob-and-sort logic. Unlike the `QMediaPlayer`/
`_VideoSurface` playback boilerplate those widgets duplicate (widget
directories can't import each other's modules -- see that module's own
docstring), this is plain, non-Qt logic with no reason not to live in
`src/desk/` alongside `transcript_pool`/`recorder_service`, which it
already depends on.

Nothing here resolves a track's *exact* start time (a file's mtime is
only ever a guess -- see `desk.recorder_app.features`'s `.frame0_ms`
sidecar and `desk.audio_repair`'s own use of it for the real one) or
its duration; callers that need either should read the sidecar /
load the file themselves. This module only answers "what recordings
exist".
"""
from dataclasses import dataclass
from pathlib import Path

from desk import transcript_pool
from desk.recorder_service import RecorderError, RecorderService

# DeskRecorder's own recordings-dir naming (desk.recorder_service.start):
# "<feature>-<stamp>.<ext>". Transcript sessions live separately, in the
# transcript pool, keyed by session id rather than a file in this dir.
RECORDING_GLOBS = (("screen-*.mp4", "screen"), ("camera-*.mp4", "camera"), ("audio-*.wav", "audio"))


@dataclass(frozen=True)
class Entry:
    kind: str  # "screen" | "camera" | "audio" | "transcript"
    name: str  # filename (recordings) or session id (transcript)
    timestamp_ms: int  # file mtime (recordings) or pool-file mtime (transcript) -- a guess, not exact
    path: Path | None  # set for screen/camera/audio
    session: str | None  # set for transcript


def scan(service: RecorderService) -> list[Entry]:
    """Newest first. Both halves (files, transcript sessions) are
    independently optional -- a Desk with no current directory raises
    `RecorderError` from either `recordings_dir()` or `pool_dir()`, in
    which case that half just contributes nothing rather than failing
    the whole scan."""
    entries: list[Entry] = []
    try:
        recordings_dir = service.recordings_dir()
    except RecorderError:
        recordings_dir = None
    if recordings_dir is not None:
        for pattern, kind in RECORDING_GLOBS:
            for path in recordings_dir.glob(pattern):
                try:
                    timestamp_ms = int(path.stat().st_mtime * 1000)
                except OSError:
                    continue
                entries.append(Entry(kind, path.name, timestamp_ms, path, None))
    try:
        pool = service.pool_dir()
    except RecorderError:
        pool = None
    if pool is not None:
        for info in transcript_pool.list_sessions(pool):
            entries.append(Entry("transcript", info.session, info.modified_ms, None, info.session))
    entries.sort(key=lambda e: e.timestamp_ms, reverse=True)
    return entries
