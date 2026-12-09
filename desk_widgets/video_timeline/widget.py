"""Video Timeline: an overview of *every* recording that exists --
every screen/camera/audio file and every transcript session -- laid
out on one zoomable, pannable real-time timeline, grouped into four
rows (Screen/Camera/Audio/Transcript). Revises TODO `9493c8d`'s
original single-pick-per-kind-plus-playback version per the user's own
updated spec, given live via a recorded voice note
(`.desk_temp/timecoded-transcripts/rec-1795481466939-18e7.txt`, TODO
`ffe443b`, plans/video-timeline-widget-overview-revision.md):

> Instead of just showing one of each thing, what I'm actually
> interested in is an overall view of ... where everything is on an
> actual recording timeline ... we don't want to have it so that it
> will preview and have a play button ... the important thing is to
> be able to see at any given point what is showing in each of the
> things. And we want to be able to zoom and pan on the timeline.

Click the timeline (a plain click, not a pan-drag) to query what's
active at a point in time; a metadata table below names it, one row
per kind, side by side with an embedded media viewer -- select a
file-kind row to play it right there (TODO `a28aa17`, revising the
clickable-file-link version TODO `73bf5ee` added, which didn't surface
a preview for the user live). No slicing/moving (TODO `aa42619`) and
no compositing DSL (TODO `5e747da`) here either.
"""
import os

# Must be set before anything in this process constructs its first
# QtMultimedia object -- still applies even though nothing here plays
# anything: a bare QMediaPlayer used only to probe `durationChanged`
# is still a QtMultimedia object. See desk_widgets/video_player/
# widget.py's own copy of this comment for why (a confirmed FFmpeg
# -backend close hang). Idempotent (`setdefault`).
os.environ.setdefault("QT_MEDIA_BACKEND", "darwin")

import logging  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402

from PyQt6.QtCore import QPointF, QProcess, QRectF, QSizeF, Qt, QTimer, QUrl, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPen, QTextCursor  # noqa: E402
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from desk import audio_waveform, media_metadata, recording_catalog, transcript_pool, video_sessions, video_thumbnail  # noqa: E402
from desk.geometry import fit_rect  # noqa: E402
from desk.recorder_service import RecorderError, RecorderService  # noqa: E402
from desk.shell import current_context  # noqa: E402
from desk.shell.qt_controls import PaintedComboBox  # noqa: E402
from desk.widget_logs import format_time_iso  # noqa: E402

logger = logging.getLogger(__name__)

REFRESH_INTERVAL_MS = 10_000
# Fixed row order, top to bottom.
TRACK_KINDS = ("screen", "camera", "audio", "transcript")
TRACK_LABELS = {"screen": "Screen", "camera": "Camera", "audio": "Audio", "transcript": "Transcript"}
FILE_KINDS = ("screen", "camera", "audio")
_RULER_MARGIN_PX = 8
_RULER_ROW_PX = 28
# Width reserved for each row's own fixed label (e.g. "Screen"), so the
# time axis (ticks, bars, "measuring…"/"~" annotations) never starts so
# close to the left edge that it collides with that text.
_LABEL_COLUMN_PX = 74
# Showing every recording at once (not a single hand-picked combination)
# makes a wildly-out-of-view track's own start the *normal* case, not an
# edge case -- confirmed live (TODO 9493c8d) that ms_to_x's unclamped
# math can otherwise produce a pixel coordinate past Qt's 32-bit
# drawLine/drawText int range, aborting the whole process. Clamp well
# inside that range: nothing real ever needs a pixel position anywhere
# near this far off-screen.
_SAFE_PX = 1_000_000.0
# Zoom bounds: finer than 1s doesn't help a human looking at a wall of
# files, and zooming out past a few multiples of the full data extent
# is never useful and would only widen the gap _SAFE_PX already guards
# against -- clamping the *view window* itself is a second, independent
# line of defense, not a replacement for that pixel-level clamp.
_MIN_VIEW_SPAN_MS = 1_000
_MAX_VIEW_SPAN_MULTIPLIER = 4
_WHEEL_ZOOM_FACTOR = 0.85
# A mouse-down that never moves more than this many pixels is a plain
# query click, not a pan/box-select -- all three share the same
# button/gesture.
_DRAG_THRESHOLD_PX = 4
# Tool modes a drag can mean, chosen via the toolbar's two buttons.
TOOL_PAN = "pan"
TOOL_BOX_ZOOM = "box_zoom"
# A "nice" ladder of human tick intervals (seconds/minutes/hours/days),
# so ruler ticks land on round moments in time rather than evenly
# dividing whatever the current view happens to be -- see
# _nice_tick_interval_ms's own docstring for why that distinction
# matters once the view can pan/zoom.
_TICK_INTERVALS_MS = (
    1_000, 2_000, 5_000, 10_000, 15_000, 30_000,
    60_000, 2 * 60_000, 5 * 60_000, 10 * 60_000, 15 * 60_000, 30 * 60_000,
    3_600_000, 2 * 3_600_000, 3 * 3_600_000, 6 * 3_600_000, 12 * 3_600_000,
    24 * 3_600_000, 2 * 24 * 3_600_000, 7 * 24 * 3_600_000, 30 * 24 * 3_600_000,
)
_TICK_TARGET_MAX_COUNT = 8
# A bar narrower than this can't legibly show a waveform/thumbnail/
# truncated words -- it just stays a plain color fill, same as before.
_PREVIEW_MIN_WIDTH_PX = 40
# Roughly one waveform sample-bucket per this many pixels -- "low-res"
# per the user's own wording; no need for more detail than the bar
# itself can actually show.
_WAVEFORM_PX_PER_BUCKET = 2
# A fixed bucket count for `_DetailMediaViewer`'s own waveform (TODO
# 67fb7cd) -- unlike the timeline bar's `_WAVEFORM_PX_PER_BUCKET`
# above (computed lazily once a bar's real on-screen width is known at
# paint time), the detail viewer computes peaks once, in
# `_on_detail_row_selected`, before its waveform pane is necessarily
# laid out to its final size; `_WaveformView.paintEvent` divides
# whatever width it has by `len(peaks)`, so any fixed count just
# stretches to fit. Same value and reasoning as
# `desk_widgets/recordings/widget.py`'s own constant of the same name.
_WAVEFORM_BUCKET_COUNT = 400
# The session picker's own "no filter" sentinel row (TODO 9a5c105);
# its userData is always None, matching _active_session_id's own
# "None means no session active" convention.
_ALL_SESSIONS_LABEL = "(All recordings)"


def effective_start_ms(entry: "recording_catalog.Entry") -> tuple[int, bool]:
    """(start_ms, is_exact) for a screen/camera/audio file entry. Exact
    when a ``recording` metadata tag (or, for older recordings, a `<path>.frame0_ms` sidecar) exists --
    `desk.recorder_app.features`' own record of the epoch-ms wall-clock
    moment the first real frame/sample arrived, the same thing
    `desk.audio_repair` already trusts over file mtime for the same
    reason: mtime can lag behind the true start by an unpredictable
    amount (permission prompts, encoder startup). Falls back to the
    entry's own `timestamp_ms` (file mtime, computed by
    `recording_catalog.scan`) when the sidecar is missing (an older
    recording made before it existed), flagged as inexact so the UI
    doesn't present a guess as precise.

    Not applicable to a transcript entry: its true start is its own
    earliest segment's `start_ms`, always exact, resolved directly from
    its segments rather than through this helper."""
    assert entry.kind in FILE_KINDS, f"effective_start_ms is only for file entries, got {entry.kind!r}"
    recorded = media_metadata.recording_frame0_ms(entry.path)
    if recorded is not None:
        return recorded, True
    return entry.timestamp_ms, False


def _duration_tag_name(entry) -> str:
    return "audio" if entry.kind == "audio" else "video"


def _cached_duration_ms(entry) -> int | None:
    """A fresh (same filesize) `audio`/`video` metadata tag's `duration_ms`, so a known
    recording is never probed again -- probing opens a QMediaPlayer, the very thing that
    deadlocks in bulk (see _MAX_CONCURRENT_PROBES)."""
    tag = media_metadata.get_tag(entry.path, _duration_tag_name(entry))
    if isinstance(tag, dict) and isinstance(tag.get("duration_ms"), (int, float)) and tag["duration_ms"] > 0:
        return int(tag["duration_ms"])
    return None


def _store_duration_ms(entry, duration_ms: int) -> None:
    name = _duration_tag_name(entry)
    existing = media_metadata.get_tag(entry.path, name)
    merged = dict(existing) if isinstance(existing, dict) else {}
    merged["duration_ms"] = int(duration_ms)
    try:
        media_metadata.set_tags(entry.path, {name: merged})
    except media_metadata.MetadataError:
        pass  # a cache; failing to write it only means probing again next time


@dataclass
class Track:
    """One recording's own bar on the timeline. `end_ms` is `None`
    until known -- for a file-kind track that means the probing
    `QMediaPlayer` hasn't reported `durationChanged` yet (or never
    will, e.g. an in-progress recording with no `moov` atom yet, or a
    genuinely corrupt file); a transcript track's `end_ms` is known
    immediately (its last segment's own `end_ms`)."""

    kind: str
    entry: "recording_catalog.Entry"
    start_ms: int
    is_exact: bool
    end_ms: int | None = None
    segments: tuple = field(default_factory=tuple)  # transcript only, desk.transcript_pool.Segment, seq order
    # Static bar previews (TODO 73bf5ee), populated lazily and cached
    # here rather than in a separate dict -- this Track object is
    # itself already the cache (see VideoTimelineWidget._cache),
    # reused across refresh() calls, so a field on it persists exactly
    # as long as it should.
    # screen/camera only (TODO `dd10108`): up to 3 real decoded frames,
    # keyed "first"/"middle"/"last" (whichever a real capture
    # subprocess actually produced -- fewer than 3 is not an error,
    # see desk.video_thumbnail's own docstring), already scaled to
    # _RULER_ROW_PX. A dict, not a positional tuple/list: which labels
    # are present can vary (e.g. "first" and "last" but no "middle"),
    # and painting needs to know *which* ones they are, not just how
    # many, to lay them out chronologically. `thumbnails_requested`
    # distinguishes "not yet tried" from "tried" (even if it came back
    # empty), same shape `waveform_computed` already uses below -- a
    # capture is an async subprocess, so this can't just check "is
    # thumbnails empty" the way the old single-synchronous-frame field
    # could.
    thumbnails: dict = field(default_factory=dict)
    thumbnails_requested: bool = False
    waveform: list[audio_waveform.Peak] | None = None  # audio only: peak-per-bucket, None until computed
    waveform_computed: bool = False  # distinguishes "not yet tried" from "tried, file didn't parse"


def segment_covering(segments: tuple, ms: int):
    """The transcript segment whose span contains `ms`, preferring a
    `Part`'s own finer span when present (per `desk.transcript_pool`'s
    own guidance for tight sync), falling back to the whole segment's
    span. `None` if nothing covers that point."""
    for segment in segments:
        if segment.parts:
            for part in segment.parts:
                if part.start_ms <= ms <= part.end_ms:
                    return segment
        elif segment.start_ms <= ms <= segment.end_ms:
            return segment
    return None


@dataclass
class DetailRow:
    """One row of `VideoTimelineWidget._detail_table` (TODO `a28aa17`),
    returned by `_row_for_kind` and consumed by `_set_detail_rows`/
    `_on_detail_row_selected`. `path` is set for a file-kind row with
    something active; `transcript_segments`/`transcript_highlight` are
    set for a transcript row with a covering phrase (TODO `67fb7cd`'s
    "conceptualize the transcript as a single file" revision) -- the
    *whole* session's segments (for the viewer's full-transcript
    display) plus which one is active at the query point (for
    highlighting it there). A "(none)" row (nothing of this kind
    active) carries neither.

    `track` (TODO `5c6110a`'s timeline/viewer position sync) is the
    active `Track` itself, file-kind or transcript alike -- its own
    `start_ms` is what a local player position (0-based, within the
    file) needs added to become an absolute timeline ms, and comparing
    it by identity (it's a long-lived object, cached across `refresh()`
    in `VideoTimelineWidget._cache`) is how `_load_row_into_viewer`
    tells "still the same recording, just reseek" from "a genuinely
    different one, reload"."""

    kind: str
    details: str
    start_text: str
    duration_text: str
    path: Path | None = None
    transcript_segments: tuple = field(default_factory=tuple)
    transcript_highlight: object = None
    track: Track | None = None


def _entry_key(entry: "recording_catalog.Entry") -> tuple:
    return (entry.kind, entry.name, entry.session)


def _track_overlaps_session(track: Track, session: "video_sessions.Session") -> bool:
    """Whether `track` belongs in `session`'s single-session view
    (TODO `9a5c105`). A still-"measuring…" track (no known `end_ms`
    yet) counts by its own `start_ms` alone -- "it started during this
    session" is the only thing knowable about it so far, the same
    treatment `effective_start_ms`'s own exactness flag gives an
    unresolved value rather than pretending more precision exists than
    actually does."""
    end = track.end_ms if track.end_ms is not None else track.start_ms
    return track.start_ms <= session.end_ms and end >= session.start_ms


def _session_label(session: "video_sessions.Session") -> str:
    start = format_time_iso(session.start_ms)[:16].replace("T", " ")
    end = format_time_iso(session.end_ms)[11:16]
    return f"{session.name} ({start}–{end})"


def _format_duration(ms: int) -> str:
    total_seconds = max(0, ms) // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def _tick_label(ms: int, view_span_ms: int) -> str:
    """Absolute wall-clock time, not "elapsed since the view started"
    -- the shown recordings can span many separate days now, so a
    relative stopwatch-style label stopped making sense. Coarse by
    design (date only once the view itself spans more than a day);
    nothing here needs millisecond precision."""
    iso = format_time_iso(ms)
    if view_span_ms > 24 * 3600 * 1000:
        return iso[5:16].replace("T", " ")  # "MM-DD HH:MM"
    return iso[11:19]  # "HH:MM:SS"


def _nice_tick_interval_ms(view_span_ms: int) -> int:
    """A human-round interval (from `_TICK_INTERVALS_MS`) such that
    roughly `_TICK_TARGET_MAX_COUNT` or fewer ticks would cover
    `view_span_ms`. Ticks are then drawn at **fixed multiples of this
    interval** (see `_TimelineRuler.paintEvent`), not at fixed
    fractions of the view -- the difference is what makes them move
    with a pan/zoom instead of sitting at the same pixel position with
    only their label changing (confirmed exactly that complaint
    directly: "fixed positions with updating labels is confusing")."""
    for interval in _TICK_INTERVALS_MS:
        if view_span_ms / interval <= _TICK_TARGET_MAX_COUNT:
            return interval
    return _TICK_INTERVALS_MS[-1]


# Moved to desk.audio_waveform (TODO 67fb7cd) so
# desk_widgets/recordings/widget.py can share this logic instead of a
# third hand-rolled copy -- same precedent `recording_catalog`'s own
# docstring describes for Entry/scan (also extracted from
# `recordings/widget.py`, for this widget, TODO 9493c8d). Kept as an
# alias here so the rest of this module (and this file's own verify
# script, which still calls it by this name) needs no further change.
_compute_waveform_peaks = audio_waveform.compute_peaks


# Shared across every kind of QMediaPlayer-opening work this widget
# does -- duration probing, thumbnail-capture subprocesses, and the
# embedded viewer's own file opens (TODO `dd10108`) -- not just
# probing, since opening ~30 QMediaPlayers at once deadlocks the whole
# app inside AVFoundation regardless of *why* each one was opened (see
# _MediaJobQueue's own docstring). Kept under the old name too (an
# alias) since this file's own verify script still refers to it.
_MAX_CONCURRENT_MEDIA_JOBS = 4
_MAX_CONCURRENT_PROBES = _MAX_CONCURRENT_MEDIA_JOBS
_PROBE_TIMEOUT_MS = 8000
_THUMBNAIL_TIMEOUT_MS = 25_000  # generous: a real capture subprocess seeks to up to 3 points in a real file
_VIEWER_LOAD_TIMEOUT_MS = 10_000


class _MediaJobQueue:
    """Throttles concurrent QMediaPlayer-opening work to at most
    `max_concurrent` at a time (TODO `dd10108`) -- generalizes the
    duration-probing queue TODO `9493c8d`/`73bf5ee` already needed
    (opening ~30 `QMediaPlayer`s at once deadlocks the whole app inside
    AVFoundation, confirmed and documented in `LEARNINGS.md`) to also
    cover thumbnail-capture subprocesses and the embedded viewer's own
    file opens, since all three ultimately draw on the same underlying
    resource regardless of which one asked for it.

    A "job" is just a zero-argument callable that starts the real
    work; this queue has no idea what a job *is*, only how many may be
    in flight at once. Whatever started a job is responsible for
    calling `release()` itself once that job is actually finished --
    success, failure, or its own timeout -- there's no way for this
    queue to know that on its own.

    `submit(..., priority=True)` (TODO `27cd3ad`) jumps straight to
    the front of the pending list instead of the back -- for the
    viewer's own file-open jobs, which the user is actively waiting on
    right now, ahead of background duration-probing/thumbnail jobs
    that might already have dozens queued (e.g. a project with many
    recordings, each one's probe queued on first `refresh()`). Doesn't
    preempt a job that's already *running* -- only reorders among
    those still waiting for a free slot."""

    def __init__(self, max_concurrent: int) -> None:
        self._max_concurrent = max_concurrent
        self._active = 0
        self._pending: list = []

    def submit(self, start, *, priority: bool = False) -> None:
        if priority:
            self._pending.insert(0, start)
        else:
            self._pending.append(start)
        self._pump()

    def release(self) -> None:
        self._active = max(0, self._active - 1)
        self._pump()

    def _pump(self) -> None:
        while self._pending and self._active < self._max_concurrent:
            start = self._pending.pop(0)
            self._active += 1
            start()


class _TimelineRuler(QWidget):
    """Custom-painted, multi-track, multi-recording, zoomable/pannable
    timeline. No native control involved at all, so -- same posture as
    every other custom-painted control in this canvas
    (`painted_branches.py`, `PaintedComboBox`) -- it draws and
    hit-tests itself with plain `QPainter`/widget-local coordinates
    rather than relying on anything that could desync under the
    Workspace Canvas's own, separate zoom.

    Two different spans matter here: the **data extent** (the union of
    every known track's `[start_ms, end_ms]`) and the **view**
    (`_view_start_ms`/`_view_end_ms`, what's currently zoomed/panned
    to) -- `ms_to_x`/`x_to_ms` always scale against the view, never the
    data extent, which is what makes zoom/pan meaningful.

    `view_changed` fires after a wheel-zoom or pan-drag actually moves
    the view (the owning widget may want to persist it). `query_requested`
    fires only on a plain click (not a pan-drag) with the clicked
    position's own ms."""

    view_changed = pyqtSignal()
    # object, not int: PyQt maps a `pyqtSignal(int)` argument to a C
    # `int` (32-bit) -- confirmed directly, it silently wraps an epoch
    # -ms value (routinely ~1.8e12, far past +/-2.1 billion) to a wrong,
    # small number with no error raised at all, rather than refusing it
    # the way _SAFE_PX's OverflowError-raising call sites at least do.
    # `object` passes the real Python int through unboxed/untouched.
    query_requested = pyqtSignal(object)
    # Fires at most once per Track (thumbnails_requested guards it --
    # see Track's own docstring) the first time a screen/camera bar is
    # painted wide enough to show at least one thumbnail (TODO
    # `dd10108`). Capturing a real frame needs a subprocess -- nothing
    # this ruler can do from inside paintEvent -- so it just asks
    # VideoTimelineWidget to kick that off and repaints later
    # (track.thumbnails gets filled in, then `self.update()`) once it's
    # actually ready.
    thumbnail_requested = pyqtSignal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(_RULER_ROW_PX * (len(TRACK_KINDS) + 1))
        self.setMouseTracking(False)
        self._tracks: dict[str, list[Track]] = {kind: [] for kind in TRACK_KINDS}
        self._data_start_ms = 0
        self._data_end_ms = 0
        self._view_start_ms = 0
        self._view_end_ms = 0
        self._query_ms: int | None = None
        self._press_pos = None
        self._press_view: tuple[int, int] | None = None
        self._dragging = False
        self._tool_mode = TOOL_PAN
        self._box_current_x: float | None = None  # set only while actively box-dragging
        # Stays True until the user does something that expresses their
        # own view preference (wheel-zoom, pan-drag, or a restored
        # widget-local-storage view) -- while True, every set_tracks
        # call re-fits to the (possibly still-growing) data extent, not
        # just the very first one. Without this, the view would be
        # fit once during construction -- before any file-kind track's
        # duration has actually resolved asynchronously -- and then
        # never widen again even as those durations come in moments
        # later, since by then the view already looks "set." The "Fit
        # All" button re-enables this mode explicitly.
        self._auto_fit = True

    # -- data / view state -------------------------------------------

    def set_tracks(self, tracks: dict[str, list[Track]]) -> None:
        self._tracks = tracks
        self._recompute_data_extent()
        if self._auto_fit:
            self._fit_view_to_data()
        self.update()

    def _recompute_data_extent(self) -> None:
        starts = [t.start_ms for lst in self._tracks.values() for t in lst]
        ends = [t.end_ms for lst in self._tracks.values() for t in lst if t.end_ms is not None]
        if not starts or not ends:
            self._data_start_ms = self._data_end_ms = 0
            return
        self._data_start_ms = min(starts)
        self._data_end_ms = max(max(ends), self._data_start_ms + 1)

    def _fit_view_to_data(self) -> None:
        if self._data_end_ms > self._data_start_ms:
            self._view_start_ms, self._view_end_ms = self._data_start_ms, self._data_end_ms

    def fit_to_data(self) -> None:
        """Public "reset zoom" entry point (the widget's own "Fit All"
        button): fits now, and re-enables auto-fit (keep following the
        data extent as it grows) until the user next zooms/pans."""
        self._auto_fit = True
        self._fit_view_to_data()
        self.view_changed.emit()
        self.update()

    def set_view(self, start_ms: int, end_ms: int) -> None:
        """An explicit view -- e.g. a restored widget-local-storage
        view. Turns off auto-fit: a deliberately-set view shouldn't
        silently widen back out the next time a new recording's
        duration resolves."""
        self._auto_fit = False
        self._view_start_ms, self._view_end_ms = start_ms, end_ms
        self.update()

    def view(self) -> tuple[int, int]:
        return self._view_start_ms, self._view_end_ms

    def data_extent(self) -> tuple[int, int]:
        return self._data_start_ms, self._data_end_ms

    def set_query(self, ms: int | None) -> None:
        self._query_ms = ms
        self.update()

    def set_tool_mode(self, mode: str) -> None:
        """TOOL_PAN (drag pans) or TOOL_BOX_ZOOM (drag draws a
        selection rectangle; release zooms to it, per
        mouseReleaseEvent). A plain click (no real drag) always
        queries, in either mode -- unaffected by this."""
        assert mode in (TOOL_PAN, TOOL_BOX_ZOOM), f"unknown tool mode {mode!r}"
        self._tool_mode = mode
        # Switching mid-drag would leave a half-finished pan or a
        # dangling selection box; simplest correct behavior is to
        # just cancel whatever gesture was in progress.
        self._press_pos = None
        self._press_view = None
        self._dragging = False
        self._box_current_x = None
        self.update()

    # -- coordinate mapping -------------------------------------------

    def _axis_left(self) -> float:
        return _RULER_MARGIN_PX + _LABEL_COLUMN_PX

    def _usable_width(self) -> float:
        return max(1.0, self.width() - self._axis_left() - _RULER_MARGIN_PX)

    def ms_to_x(self, ms: int) -> float:
        span = max(1, self._view_end_ms - self._view_start_ms)
        x = self._axis_left() + self._usable_width() * (ms - self._view_start_ms) / span
        # See _SAFE_PX's own comment: every caller (ticks, bars,
        # "measuring…"/"~" text, the query cursor) computes its pixel
        # position through here, so clamping at this one choke point
        # covers all of them rather than needing it re-applied at each
        # call site.
        return max(-_SAFE_PX, min(_SAFE_PX, x))

    def x_to_ms(self, x: float) -> int:
        span = max(1, self._view_end_ms - self._view_start_ms)
        frac = (x - self._axis_left()) / self._usable_width()
        return int(self._view_start_ms + frac * span)

    # -- painting -------------------------------------------------------

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        if self._view_end_ms <= self._view_start_ms:
            painter.setPen(self.palette().text().color())
            painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "No recordings to show yet.")
            return
        view_span = self._view_end_ms - self._view_start_ms
        # Time-axis ticks: fixed, "nice" MOMENTS IN TIME (not fixed
        # fractions of the view -- see _nice_tick_interval_ms's own
        # docstring for why that's the fix for "ticks don't move with
        # pan/zoom"), labeled with absolute wall-clock time
        # (_tick_label), not "elapsed since the view started".
        painter.setPen(self.palette().mid().color())
        interval = _nice_tick_interval_ms(view_span)
        first_tick = (self._view_start_ms // interval) * interval
        if first_tick < self._view_start_ms:
            first_tick += interval
        ms = first_tick
        drawn = 0
        while ms <= self._view_end_ms and drawn < _TICK_TARGET_MAX_COUNT * 4:
            x = self.ms_to_x(ms)
            painter.drawLine(int(x), 0, int(x), self.height())
            painter.drawText(int(x) + 2, 12, _tick_label(ms, view_span))
            ms += interval
            drawn += 1
        # Four fixed rows, each holding every recording of that kind.
        row_top = _RULER_ROW_PX
        colors = {
            "screen": QColor(70, 130, 180),
            "camera": QColor(60, 160, 100),
            "audio": QColor(180, 140, 60),
            "transcript": QColor(150, 110, 180),
        }
        for kind in TRACK_KINDS:
            label_rect = QRectF(_RULER_MARGIN_PX, row_top, _LABEL_COLUMN_PX - _RULER_MARGIN_PX, _RULER_ROW_PX)
            painter.setPen(self.palette().text().color())
            painter.drawText(label_rect, int(Qt.AlignmentFlag.AlignVCenter), TRACK_LABELS[kind])
            color = colors[kind]
            for track in self._tracks.get(kind, ()):
                if kind == "transcript":
                    # Conceptualized first as a single file, same as
                    # every other kind (TODO 67fb7cd): the *whole*
                    # session's own span (start_ms..end_ms, already
                    # resolved immediately -- see Track's own
                    # docstring) gets the same full-opacity-elsewhere
                    # bar treatment, just at half opacity so it reads
                    # as a backdrop. Each individual phrase (segment)
                    # is then overlaid at full opacity with its own
                    # words, same as before -- a copy of `color`, not
                    # a mutation of it, so the later full-opacity
                    # `fillRect(bar, color)` calls for those segments
                    # aren't affected.
                    if track.end_ms is not None:
                        x0, x1 = self.ms_to_x(track.start_ms), self.ms_to_x(track.end_ms)
                        bar = QRectF(x0, row_top + 4, max(1.0, x1 - x0), _RULER_ROW_PX - 8)
                        faded = QColor(color)
                        faded.setAlpha(128)
                        painter.fillRect(bar, faded)
                    for segment in track.segments:
                        x0, x1 = self.ms_to_x(segment.start_ms), self.ms_to_x(segment.end_ms)
                        bar = QRectF(x0, row_top + 4, max(1.0, x1 - x0), _RULER_ROW_PX - 8)
                        painter.fillRect(bar, color)
                        self._paint_transcript_words(painter, bar, segment.text)
                elif track.end_ms is not None:
                    x0, x1 = self.ms_to_x(track.start_ms), self.ms_to_x(track.end_ms)
                    bar = QRectF(x0, row_top + 4, max(1.0, x1 - x0), _RULER_ROW_PX - 8)
                    painter.fillRect(bar, color)
                    if kind == "audio":
                        self._paint_waveform(painter, bar, track)
                    elif kind in ("screen", "camera"):
                        self._paint_thumbnails(painter, bar, track)
                else:
                    x0 = self.ms_to_x(track.start_ms)
                    painter.setPen(color)
                    painter.drawText(int(x0), row_top + _RULER_ROW_PX - 8, "measuring…")
                    painter.setPen(self.palette().text().color())
                if not track.is_exact:
                    x0 = self.ms_to_x(track.start_ms)
                    painter.setPen(self.palette().text().color())
                    painter.drawText(int(x0) - 10, row_top + 10, "~")
            row_top += _RULER_ROW_PX
        # Query cursor (not a playhead -- nothing plays).
        if self._query_ms is not None:
            x = self.ms_to_x(self._query_ms)
            painter.setPen(Qt.GlobalColor.yellow)
            painter.drawLine(int(x), 0, int(x), self.height())
        # Box-zoom selection overlay -- live while dragging, never kept
        # after release (the user's own words: "do not persist the
        # selection").
        if self._tool_mode == TOOL_BOX_ZOOM and self._dragging and self._box_current_x is not None and self._press_pos is not None:
            x0, x1 = sorted((self._press_pos.x(), self._box_current_x))
            painter.fillRect(QRectF(x0, 0, max(1.0, x1 - x0), self.height()), QColor(255, 255, 255, 40))
            painter.setPen(QColor(255, 255, 255, 160))
            painter.drawRect(QRectF(x0, 0, max(1.0, x1 - x0), self.height() - 1))

    def _paint_waveform(self, painter: QPainter, bar: QRectF, track: Track) -> None:
        if bar.width() < _PREVIEW_MIN_WIDTH_PX or track.entry.path is None:
            return
        if not track.waveform_computed:
            buckets = max(1, int(bar.width() / _WAVEFORM_PX_PER_BUCKET))
            track.waveform = _compute_waveform_peaks(track.entry.path, buckets)
            track.waveform_computed = True
        peaks = track.waveform
        if not peaks:
            return
        mid_y = bar.center().y()
        half_height = bar.height() / 2
        painter.setPen(self.palette().base().color())
        for peak in peaks:
            # Drawn at its own real timestamp within the track (TODO
            # `5b2daf2`), via the ruler's own ms_to_x -- consistent
            # with how the bar itself is positioned -- not a bucket
            # index's nominal slot within the bar's own width.
            x = self.ms_to_x(track.start_ms + peak.offset_ms)
            h = max(1.0, peak.value * half_height)
            painter.drawLine(int(x), int(mid_y - h), int(x), int(mid_y + h))

    def _paint_thumbnails(self, painter: QPainter, bar: QRectF, track: Track) -> None:
        """First/middle/last real decoded frames (TODO `dd10108`,
        reviving what TODO `73bf5ee` had to ship without -- see
        Track.thumbnails's own docstring), each in its own equal-width
        slot across the bar, however many of the up-to-3 captured
        frames actually fit at `_PREVIEW_MIN_WIDTH_PX` each; 0 shown
        (not an error) for a bar too narrow for even one, or before a
        capture (`thumbnail_requested`, fired once per track) has come
        back with anything. When the bar can't fit every captured
        frame, "first" wins over "last" wins over "middle" -- the
        nesting in the user's own spec ("first frame ... plus optional
        last frame ... plus optional middle frame") reads as that
        priority order -- but whichever ones are chosen always lay out
        left-to-right in chronological order."""
        if track.entry.path is None:
            return
        if not track.thumbnails_requested and bar.width() >= _PREVIEW_MIN_WIDTH_PX:
            track.thumbnails_requested = True
            self.thumbnail_requested.emit(track)
        if not track.thumbnails:
            return
        max_fit = max(0, int(bar.width() // _PREVIEW_MIN_WIDTH_PX))
        if max_fit <= 0:
            return
        priority = [label for label in ("first", "last", "middle") if label in track.thumbnails]
        chosen = set(priority[:max_fit])
        labels = [label for label in ("first", "middle", "last") if label in chosen]
        if not labels:
            return
        slot_width = bar.width() / len(labels)
        for i, label in enumerate(labels):
            slot = QRectF(bar.left() + i * slot_width, bar.top(), slot_width, bar.height())
            image = track.thumbnails[label]
            target = fit_rect(QSizeF(image.size()), slot.size())
            target.moveCenter(slot.center())
            painter.drawImage(target, image)

    def _paint_transcript_words(self, painter: QPainter, bar: QRectF, text: str) -> None:
        if bar.width() < _PREVIEW_MIN_WIDTH_PX:
            return
        metrics = QFontMetrics(painter.font())
        elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(bar.width()) - 4)
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(bar, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

    # -- interaction: wheel-zoom (centered on the cursor) --------------

    def wheelEvent(self, event) -> None:
        if self._view_end_ms <= self._view_start_ms:
            event.ignore()
            return
        # Accepted, not ignored (unlike PaintedComboBox's own
        # wheelEvent, which deliberately ignores so the Workspace
        # Canvas zooms instead): this ruler's whole point is its own,
        # independent zoom, so the wheel belongs to it, not the canvas.
        delta = event.angleDelta().y()
        if delta == 0:
            event.accept()
            return
        factor = _WHEEL_ZOOM_FACTOR if delta > 0 else 1.0 / _WHEEL_ZOOM_FACTOR
        cursor_ms = self.x_to_ms(event.position().x())
        span = self._view_end_ms - self._view_start_ms
        full_span = max(1, self._data_end_ms - self._data_start_ms)
        new_span = max(_MIN_VIEW_SPAN_MS, min(full_span * _MAX_VIEW_SPAN_MULTIPLIER, span * factor))
        frac = (cursor_ms - self._view_start_ms) / span if span else 0.5
        new_start = cursor_ms - frac * new_span
        self._view_start_ms = int(new_start)
        self._view_end_ms = int(new_start + new_span)
        self._auto_fit = False  # the user now has their own view preference; stop auto-following the data extent
        self.view_changed.emit()
        self.update()
        event.accept()

    # -- interaction: click (query) vs. drag (pan) ----------------------

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._view_end_ms <= self._view_start_ms:
            return
        self._press_pos = event.position()
        self._press_view = (self._view_start_ms, self._view_end_ms)
        self._dragging = False
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._press_pos is None or self._press_view is None:
            return
        dx = event.position().x() - self._press_pos.x()
        if not self._dragging and abs(dx) < _DRAG_THRESHOLD_PX:
            return
        self._dragging = True
        if self._tool_mode == TOOL_BOX_ZOOM:
            # Just track the drag for painting the selection overlay;
            # the view itself only changes on release (decision 1).
            self._box_current_x = event.position().x()
            self.update()
            event.accept()
            return
        span = self._press_view[1] - self._press_view[0]
        ms_per_px = span / self._usable_width()
        # Dragging right reveals earlier content (the usual
        # grab-the-timeline-and-drag feel), so the view shifts earlier
        # as dx grows, not later.
        shift = int(-dx * ms_per_px)
        self._view_start_ms = self._press_view[0] + shift
        self._view_end_ms = self._press_view[1] + shift
        self._auto_fit = False  # see wheelEvent's own comment
        self.view_changed.emit()
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._press_pos is None:
            return
        if not self._dragging:
            ms = self.x_to_ms(event.position().x())
            self._query_ms = ms
            self.query_requested.emit(ms)
            self.update()
        elif self._tool_mode == TOOL_BOX_ZOOM and self._box_current_x is not None:
            ms0 = self.x_to_ms(self._press_pos.x())
            ms1 = self.x_to_ms(self._box_current_x)
            start_ms, end_ms = (ms0, ms1) if ms0 < ms1 else (ms1, ms0)
            if end_ms - start_ms < _MIN_VIEW_SPAN_MS:
                # A degenerate (near-zero-width) selection still zooms,
                # centered on itself, rather than silently doing
                # nothing -- the user did ask to zoom to it.
                center = (start_ms + end_ms) // 2
                start_ms, end_ms = center - _MIN_VIEW_SPAN_MS // 2, center + _MIN_VIEW_SPAN_MS // 2
            self._view_start_ms, self._view_end_ms = start_ms, end_ms
            self._auto_fit = False
            self.view_changed.emit()
        self._press_pos = None
        self._press_view = None
        self._dragging = False
        self._box_current_x = None
        self.update()
        event.accept()


class _VideoSurface(QWidget):
    """Paints video frames itself via `QPainter`, instead of
    `QVideoWidget` -- same reasoning (and the same code) as
    `desk_widgets/video_player/widget.py`'s own `_VideoSurface`:
    `QVideoWidget` renders through its own native/windowed video
    -output surface, which doesn't composite correctly once embedded in
    the canvas's own `QGraphicsProxyWidget` (confirmed directly there:
    audio played but no video frame ever appeared). Duplicated rather
    than imported -- see `desk_widgets/video_preview/widget.py`'s own
    module docstring for why that's the established shape here (each
    widget.py is loaded standalone via `importlib.util.spec_from_file_
    location`, not a normal package import)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self._image = QImage()

    def _on_frame(self, frame) -> None:
        image = frame.toImage()
        if not image.isNull():
            self._image = image
            self.update()

    def clear(self) -> None:
        self._image = QImage()
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self._image.isNull():
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        target = fit_rect(QSizeF(self._image.size()), QSizeF(self.size()))
        painter.drawImage(target, self._image)


class _WaveformView(QWidget):
    """`_DetailMediaViewer`'s own audio preview surface, parallel to
    `_VideoSurface` above (TODO `67fb7cd`): the *whole* selected
    recording's waveform, painted from `desk.audio_waveform
    .compute_peaks`'s peak-per-bucket data, plus a vertical line
    marking the current playback position. Pressing or dragging
    anywhere here seeks there immediately (`seek_requested`, emitted
    continuously while the mouse button is held, not just on
    release) -- same live-playhead-dragging behavior
    `_DetailMediaViewer` also wires up for its existing slider.
    Duplicated from `desk_widgets/recordings/widget.py`'s own
    `_WaveformView` rather than imported -- see `_VideoSurface`'s own
    docstring above for why that's the established shape here.

    Each peak is drawn at (and a click near it seeks to) its own real
    `offset_ms` (TODO `5b2daf2`), not a bucket index's nominal slot --
    "clicking on/near a peak in a waveform doesn't always result in
    syncing to that point, sometimes it is noticeably off", per the
    user's own report. A bucket's drawn spike and the exact sample
    that produced it are now the same point in time by construction,
    instead of the spike sitting at its bucket's own start while the
    sample it actually represents could be anywhere later within that
    bucket's span."""

    seek_requested = pyqtSignal(int)  # position in ms

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._peaks: list[audio_waveform.Peak] | None = None
        self._duration_ms = 0
        self._position_ms = 0

    def set_peaks(self, peaks: "list[audio_waveform.Peak] | None") -> None:
        self._peaks = peaks
        self.update()

    def set_duration(self, duration_ms: int) -> None:
        self._duration_ms = max(0, duration_ms)
        self.update()

    def set_position(self, position_ms: int) -> None:
        self._position_ms = max(0, position_ms)
        self.update()

    def clear(self) -> None:
        self._peaks = None
        self._duration_ms = 0
        self._position_ms = 0
        self.update()

    def _ms_at_x(self, x: float) -> int:
        """A click's own ms, for seeking. When real peaks are known,
        snaps to whichever bucket's pixel column was clicked and
        returns *that bucket's own recorded peak offset* (TODO
        `5b2daf2`), not a generic linear interpolation -- see this
        class's own docstring for why. Falls back to plain linear
        interpolation when there's nothing to snap to (no waveform
        computed, e.g. a silent/unparseable file)."""
        if self._duration_ms <= 0 or self.width() <= 0:
            return 0
        fraction = min(1.0, max(0.0, x / self.width()))
        if self._peaks:
            index = min(len(self._peaks) - 1, int(fraction * len(self._peaks)))
            return self._peaks[index].offset_ms
        return round(fraction * self._duration_ms)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._duration_ms > 0:
            self.seek_requested.emit(self._ms_at_x(event.position().x()))

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and self._duration_ms > 0:
            self.seek_requested.emit(self._ms_at_x(event.position().x()))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        width, height = self.width(), self.height()
        mid_y = height / 2
        if self._peaks and self._duration_ms > 0:
            painter.setPen(QPen(Qt.GlobalColor.green, 1))
            for peak in self._peaks:
                # Drawn at its own real timestamp (TODO `5b2daf2`), not
                # at its bucket's nominal index*width slot -- see this
                # class's own docstring.
                x = (peak.offset_ms / self._duration_ms) * width
                half_height = max(1.0, peak.value * mid_y)
                painter.drawLine(QPointF(x, mid_y - half_height), QPointF(x, mid_y + half_height))
        elif self._duration_ms > 0:
            painter.setPen(Qt.GlobalColor.gray)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "(no waveform available)")
        if self._duration_ms > 0:
            x = (self._position_ms / self._duration_ms) * width
            painter.setPen(QPen(Qt.GlobalColor.red, 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, height))


@dataclass
class _TranscriptToken:
    """One clickable/highlightable unit of `_DetailMediaViewer`'s own
    transcript text (TODO `5c6110a`): a `desk.transcript_pool.Part`
    (one of whisper's own finer sub-chunks -- a word or a few words)
    when a segment has any, the whole `Segment` otherwise -- same
    "prefer parts, fall back to the whole segment" rule
    `segment_covering` already applies for picking which segment is
    active at all. `char_start`/`char_end` (into `_transcript_view`'s
    plain-text document, `char_end` exclusive) is what a mouse click's
    character offset is matched against; `start_ms`/`end_ms` is what a
    timeline ms is matched against."""

    start_ms: int
    end_ms: int
    char_start: int
    char_end: int


def _token_covering(tokens: "list[_TranscriptToken]", ms: int):
    """The token covering `ms`, with each token's own end treated as
    *exclusive* except the very last token's (TODO `5b2daf2`). Two
    tokens that touch at a shared boundary timestamp -- entirely
    normal for continuous speech, since whisper's own adjacent
    sub-chunks are commonly stamped with one ending exactly where the
    next begins -- then belong to exactly one of them (the *later*
    one, whose span actually starts there), not whichever happens to
    come first in the list. Without this, a plain `next((t for t in
    tokens if t.start_ms <= ms <= t.end_ms), None)` always resolves
    that tie toward the earlier token regardless of which one a click
    or a timeline move actually meant -- confirmed directly: clicking
    a word that starts exactly where the previous one ends highlights
    it correctly for an instant, then silently snaps back to the
    *previous* word once `VideoTimelineWidget._on_query`'s own
    round-trip calls `highlight_at` again with that same `ms`."""
    for i, token in enumerate(tokens):
        if token.start_ms <= ms < token.end_ms:
            return token
        if i == len(tokens) - 1 and ms == token.end_ms:
            return token
    return None


class _ClickableTranscriptView(QPlainTextEdit):
    """`_DetailMediaViewer`'s own transcript pane: a plain
    `QPlainTextEdit` except a left click anywhere reports the character
    offset under the cursor (TODO `5c6110a`) -- so `_DetailMediaViewer`
    can look up (and move the playhead to) whichever word/phrase token
    that offset falls in -- "clicking on a word... should select it and
    move the viewer playhead to it", per the user's own request.

    Also reports the earliest character offset of the current
    *selection* whenever it changes (TODO `5b2daf2`) -- "selecting a
    word/phrase... should be the same as clicking on it; for now, the
    earliest time selected is the point in time that should be
    synced", per the user's own follow-up. Hooking `selectionChanged`
    (rather than handling each input method separately) covers every
    way Qt's own text editing already lets a selection change for
    free: a mouse drag, a double-click-to-select-a-word, Shift+Arrow
    -- `textCursor().selectionStart()` is always the lower of the
    selection's own two ends regardless of which direction the
    selection was made in, so this is already "the earliest point
    selected" with no extra min/max needed. A plain click that doesn't
    create a selection at all never fires `selectionChanged`, which is
    exactly why `position_clicked` (from `mousePressEvent` directly)
    still needs to exist alongside it.

    A small, local subclass rather than an event filter -- there's
    nothing else for this view to do with a click or a selection."""

    position_clicked = pyqtSignal(int)  # character offset into the document
    selection_changed_at = pyqtSignal(int)  # the earliest character offset in the current (non-empty) selection

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._programmatic_selection = False
        self.selectionChanged.connect(self._on_selection_changed)

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.position_clicked.emit(self.cursorForPosition(event.position().toPoint()).position())

    def _on_selection_changed(self) -> None:
        if self._programmatic_selection:
            return
        cursor = self.textCursor()
        if cursor.hasSelection():
            self.selection_changed_at.emit(cursor.selectionStart())

    def set_highlight_cursor(self, cursor: QTextCursor) -> None:
        """Sets the visible text cursor/selection to `cursor` -- used
        to highlight a token and scroll to it (TODO `5c6110a`) --
        without re-triggering `selection_changed_at` (TODO `5b2daf2`).
        `setTextCursor()` with a selecting cursor fires
        `selectionChanged` exactly like any other selection change,
        which would otherwise feed straight back into
        `_DetailMediaViewer._on_transcript_clicked` and recurse
        forever -- confirmed directly (`RecursionError`) while adding
        `selection_changed_at` in the first place."""
        self._programmatic_selection = True
        try:
            self.setTextCursor(cursor)
        finally:
            self._programmatic_selection = False


class _PaintedSeekBar(QWidget):
    """`_DetailMediaViewer`'s own playback progress/seek bar -- custom
    -painted, not a native `QSlider` (TODO `5b2daf2`, "the slider in
    the viewer doesn't seem to be scaled properly; it moves off the
    end"). `QSlider` was the one remaining *native* (not
    custom-painted) control left in this viewer -- `_WaveformView` and
    `_TimelineRuler` both already paint themselves with a plain
    `QPainter` instead, for exactly the reason this one needed to
    follow: a native control's own handle-position math has no notion
    of the Workspace Canvas's own pan/zoom, the same category of bug
    already confirmed and documented for a native `QComboBox`
    (`LEARNINGS.md`) and warned about for a native `QTreeView`
    (`python-widget-conventions.md`) elsewhere in this project. Same
    paint-a-groove-and-handle, click/drag-to-seek shape `_WaveformView`
    already uses, minus the waveform."""

    seek_requested = pyqtSignal(int)  # position in ms, emitted continuously while dragging
    drag_started = pyqtSignal()
    drag_released = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._duration_ms = 0
        self._position_ms = 0
        self._dragging = False
        self.setEnabled(False)
        self.setMinimumHeight(18)
        self.setMaximumHeight(18)

    def set_duration(self, duration_ms: int) -> None:
        self._duration_ms = max(0, duration_ms)
        self.update()

    def set_position(self, position_ms: int) -> None:
        self._position_ms = max(0, position_ms)
        self.update()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        self.update()  # enabled/disabled state changes color -- repaint to reflect it

    def _ms_at_x(self, x: float) -> int:
        if self._duration_ms <= 0 or self.width() <= 0:
            return 0
        fraction = min(1.0, max(0.0, x / self.width()))
        return round(fraction * self._duration_ms)

    def mousePressEvent(self, event) -> None:
        if not self.isEnabled() or event.button() != Qt.MouseButton.LeftButton or self._duration_ms <= 0:
            return
        self._dragging = True
        self.drag_started.emit()
        self.seek_requested.emit(self._ms_at_x(event.position().x()))

    def mouseMoveEvent(self, event) -> None:
        if self._dragging and self._duration_ms > 0:
            self.seek_requested.emit(self._ms_at_x(event.position().x()))

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.drag_released.emit()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        width, height = self.width(), self.height()
        mid_y = height / 2
        groove_color = self.palette().mid().color()
        painter.setPen(QPen(groove_color, 2))
        painter.drawLine(QPointF(2, mid_y), QPointF(max(2.0, width - 2), mid_y))
        if self._duration_ms <= 0:
            return
        fraction = min(1.0, max(0.0, self._position_ms / self._duration_ms))
        x = 2 + fraction * max(0.0, width - 4)
        fill_color = self.palette().highlight().color() if self.isEnabled() else groove_color
        painter.setPen(QPen(fill_color, 2))
        painter.drawLine(QPointF(2, mid_y), QPointF(x, mid_y))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill_color)
        radius = max(1.0, min(6.0, height / 2 - 1))
        painter.drawEllipse(QPointF(x, mid_y), radius, radius)


class _DetailMediaViewer(QWidget):
    """Plays whichever file-kind recording is currently selected in the
    detail table beside it (TODO `a28aa17`) -- replaces the old
    "click a link, open a separate `video_player` instance" hand-off
    (TODO `73bf5ee`), which didn't surface a preview for the user live.
    Same safe-embedding posture as `video_player`'s own real player:
    `QVideoSink` + `_VideoSurface` (never `QVideoWidget`), and an
    explicit `player.stop()` in a captured-resources `destroyed`
    handler that never touches `self` -- the same already-documented
    FFmpeg-backend close-hang guard this module's own duration-probing
    players above already use. A deliberately smaller, duplicated copy
    of `video_player`'s own player (no Open button, no file-watcher
    auto-reload, no "resume playing across a file swap") -- this is an
    ad hoc inspector next to the metadata table, not a general-purpose
    player; see `_VideoSurface`'s own docstring for why duplicating
    rather than importing is this project's established shape.
    Loads a newly-selected file paused, matching how the old
    link-click hand-off never autoplayed either -- picking a different
    row to glance at shouldn't start audio playing out of nowhere.

    Same two enhancements as `desk_widgets/recordings/widget.py`'s own
    media preview (TODO `67fb7cd`): a full-file waveform with a
    playback cursor for an audio row's own file (`_media_stack` swaps
    in `_WaveformView` for `_VideoSurface`), and live playhead dragging
    (the slider's `sliderMoved`, and the waveform's own
    `seek_requested`, both seek immediately instead of only on
    release). This widget's own periodic `refresh()` already didn't
    suffer the Recordings widget's "resets every ~10s" bug --
    `_set_detail_rows`'s `blockSignals` around restoring the selected
    row means a routine rebuild never re-fires `_on_detail_row_selected`
    in the first place -- so there's no equivalent root-cause fix
    needed here.

    A third `_media_stack` page, `_transcript_view`, handles a
    transcript row (`set_transcript`): there's no file to play, so
    instead it shows the *whole* session's transcript text, with
    whichever word/phrase token covers the given ms highlighted (a
    `QTextEdit.ExtraSelection` -- `LEARNINGS.md` notes `QPlainTextEdit
    .setExtraSelections` takes that type, not a nonexistent
    `QPlainTextEdit.ExtraSelection`) and scrolled into view -- the same
    "conceptualize the transcript as a single file" revision (TODO
    `67fb7cd`) that changed how the ruler paints a transcript track and
    how the detail table's own Details column names it.

    Two-way timeline/viewer position sync (TODO `5c6110a`), per the
    user's own request: `sync_requested` (the "Sync Timeline" button,
    file-kind rows only -- a transcript has no single continuous
    "position" to sync from) and `playhead_time_requested` (clicking a
    word/phrase in `_transcript_view`, carrying that token's own
    absolute ms directly, since segment/part times already are
    absolute) both ask `VideoTimelineWidget` to move the *timeline* to
    match the viewer; the opposite direction (the timeline moving, so
    the viewer should seek/highlight to match) is `seek_to`/
    `highlight_at`, called externally rather than wired to a signal
    here, since only the caller (`VideoTimelineWidget
    ._load_row_into_viewer`) knows whether that's a reseek-in-place or
    a full reload."""

    sync_requested = pyqtSignal()
    # object, not int: an absolute epoch-ms value here (unlike
    # _WaveformView.seek_requested's own file-relative ms, which stays
    # well within range) routinely exceeds the 32-bit C int pyqtSignal
    # (int) silently wraps to instead of raising -- see LEARNINGS.md's
    # own entry on this, and _TimelineRuler.query_requested's identical
    # pyqtSignal(object) fix for the exact same reason.
    playhead_time_requested = pyqtSignal(object)
    # Fires once a file open started by set_file() is actually done --
    # loaded, errored, or given up on via timeout (TODO `dd10108`) --
    # so VideoTimelineWidget knows to release this open's own slot in
    # its shared media-job queue. Not fired by seek_to()/highlight_at()
    # (a reseek, not an open) or by clear()/set_transcript() on their
    # own (nothing there ever held a queue slot in the first place).
    load_finished = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._surface = _VideoSurface()
        self._waveform_view = _WaveformView()
        self._waveform_view.seek_requested.connect(self._on_seek_requested)
        self._transcript_view = _ClickableTranscriptView()
        self._transcript_view.setReadOnly(True)  # content, not a label: selectable so it can be copied
        self._transcript_view.position_clicked.connect(self._on_transcript_clicked)
        # Selecting (not just clicking) a word/phrase does the same
        # thing (TODO `5b2daf2`) -- both land on the same handler;
        # _token_at_char/_on_transcript_clicked don't care which
        # signal supplied the character offset.
        self._transcript_view.selection_changed_at.connect(self._on_transcript_clicked)
        self._tokens: list[_TranscriptToken] = []
        # A placeholder page (TODO `dd10108`): shown by `show_loading`
        # while a file-open job sits in VideoTimelineWidget's own
        # shared media-job queue waiting for a free slot, before
        # set_file() is even called.
        self._loading_label = QLabel("Loading…")
        self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._loading_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._media_stack = QStackedLayout()
        self._media_stack.addWidget(self._surface)  # index 0
        self._media_stack.addWidget(self._waveform_view)  # index 1
        self._media_stack.addWidget(self._transcript_view)  # index 2
        self._media_stack.addWidget(self._loading_label)  # index 3
        media_visual = QWidget()
        media_visual.setLayout(self._media_stack)

        self._player = QMediaPlayer(self)
        self._audio_output = QAudioOutput(self)
        self._player.setVideoSink(self._surface.sink)
        self._player.setAudioOutput(self._audio_output)
        self._player.positionChanged.connect(self._on_position_changed)
        self._player.durationChanged.connect(self._on_duration_changed)
        self._player.playbackStateChanged.connect(self._on_playback_state_changed)
        self._player.mediaStatusChanged.connect(self._on_media_status_changed)
        self._player.errorOccurred.connect(self._on_error)
        self._slider_being_dragged = False
        # set_file()'s own open draws on VideoTimelineWidget's shared
        # media-job queue too (TODO `dd10108`) -- _load_pending/
        # _pending_seek_ms track "still waiting for this specific open
        # to actually finish" so load_finished fires (releasing the
        # caller's queue slot) exactly once per set_file() call, and so
        # the deferred seek-to-the-query-point (TODO `5c6110a`'s own
        # "show up initially set at the timeline playhead") happens
        # only once the file is actually ready to be seeked.
        self._load_pending = False
        self._pending_seek_ms = 0

        self._name_label = QLabel("Select a row to view its recording.")
        self._name_label.setWordWrap(True)
        self._name_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        self._play_button = QPushButton("Play")
        self._play_button.setEnabled(False)
        self._play_button.clicked.connect(self._toggle_play)

        self._slider = _PaintedSeekBar()  # TODO `5b2daf2`: not a native QSlider -- see _PaintedSeekBar's own docstring
        self._slider.drag_started.connect(self._on_slider_pressed)
        self._slider.seek_requested.connect(self._on_seek_requested)  # live seek while dragging
        self._slider.drag_released.connect(self._on_slider_released)

        self._time_label = QLabel("0:00 / 0:00")
        self._time_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        self._sync_button = QPushButton("Sync Timeline")
        self._sync_button.setEnabled(False)
        self._sync_button.clicked.connect(self.sync_requested)

        # Play/slider/time on their own row, Sync Timeline on a second
        # one below it (TODO `dd10108`) -- cramming all four into one
        # row left too little width for the slider, which is what
        # obscured its own handle in the first place; a second row
        # sidesteps that instead of fighting over the same horizontal
        # space.
        playback_row = QHBoxLayout()
        playback_row.addWidget(self._play_button)
        playback_row.addWidget(self._slider, 1)
        playback_row.addWidget(self._time_label)
        sync_row = QHBoxLayout()
        sync_row.addStretch()
        sync_row.addWidget(self._sync_button)
        transport = QVBoxLayout()
        transport.addLayout(playback_row)
        transport.addLayout(sync_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._name_label)
        layout.addWidget(media_visual, 1)
        layout.addLayout(transport)

        # Capture resources, not self -- same defensive posture as the
        # duration-probing players above and video_player's own
        # teardown (a confirmed FFmpeg-backend close hang).
        player, surface = self._player, self._surface

        def _teardown() -> None:
            surface.sink.videoFrameChanged.disconnect()
            player.stop()

        self.destroyed.connect(_teardown)

    def show_loading(self, label: str) -> None:
        """Shown by `VideoTimelineWidget` *before* submitting a
        `set_file()` call to its shared media-job queue (TODO
        `dd10108`) -- covers the "waiting for a free slot" window,
        which is where any real delay actually comes from (a local
        file's own `QMediaPlayer` open is normally fast once it
        starts); there's no need to show a separate state once the
        slot's been granted and `set_file()` itself is about to run."""
        self._player.stop()
        self._surface.clear()
        self._waveform_view.clear()
        self._play_button.setEnabled(False)
        self._slider.setEnabled(False)
        self._sync_button.setEnabled(False)
        self._name_label.setText(f"Loading {label}…")
        self._media_stack.setCurrentIndex(3)

    def set_file(self, path: Path, label: str, kind: str, position_ms: int = 0) -> None:
        """`position_ms` (TODO `dd10108`) is where to seek once the
        file actually finishes loading -- `_on_media_status_changed`
        performs the real `setPosition()` call, not this method
        directly, since the file isn't necessarily seekable the
        instant `setSource()` returns. This is what makes the viewer
        "show up initially set at the same time as the timeline
        playhead" (the user's own words) true even for a freshly
        -opened file, not just a reseek of an already-open one."""
        self._load_pending = True
        self._pending_seek_ms = max(0, position_ms)
        if not path.is_file():
            self.clear(f"`{label}` no longer exists.")
            self._finish_pending_load()
            return
        self._player.stop()
        self._surface.clear()
        self._waveform_view.clear()
        self._transcript_view.setExtraSelections([])
        self._tokens = []
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._name_label.setText(label)
        self._play_button.setEnabled(True)
        self._slider.setEnabled(True)
        self._sync_button.setEnabled(True)  # a file has a position to sync the timeline from; a transcript doesn't
        if kind == "audio":
            self._media_stack.setCurrentIndex(1)
            self._waveform_view.set_peaks(audio_waveform.compute_peaks(path, _WAVEFORM_BUCKET_COUNT))
        else:
            self._media_stack.setCurrentIndex(0)
        QTimer.singleShot(_VIEWER_LOAD_TIMEOUT_MS, self._finish_pending_load)

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
            QMediaPlayer.MediaStatus.InvalidMedia,
            QMediaPlayer.MediaStatus.NoMedia,
        ):
            self._finish_pending_load()

    def _finish_pending_load(self) -> None:
        if not self._load_pending:
            return
        self._load_pending = False
        if self._pending_seek_ms:
            self._player.setPosition(self._pending_seek_ms)
        self.load_finished.emit()

    def seek_to(self, position_ms: int) -> None:
        """Seeks within the already-loaded file without reloading it
        (TODO `5c6110a`) -- used when the timeline moves to a new point
        within the SAME file already shown, as opposed to `set_file()`'s
        full reload (new source, position reset to 0) for a genuinely
        different one. Plain `setPosition()`, same already-proven-safe
        operation the slider/waveform's own live-drag seeking already
        relies on (TODO `67fb7cd`) -- see that TODO's own plan for why
        this, and not a `play()`/`pause()` trick, is what's safe here."""
        self._player.setPosition(max(0, position_ms))

    def current_position_ms(self) -> int:
        """The file's own current playback position -- what "Sync
        Timeline" (TODO `5c6110a`) reports to `VideoTimelineWidget`,
        which adds the track's own start to make it absolute."""
        return self._player.position()

    def set_transcript(self, segments: tuple, ms: int, label: str) -> None:
        """A transcript row has no file to play -- shows the *whole*
        session's own text instead (TODO `67fb7cd`), not just the one
        phrase active at the query point, as a sequence of
        `_TranscriptToken`s (TODO `5c6110a`): one per `Segment.parts`
        entry (a word or few words) when any exist, the whole `Segment`
        otherwise -- same "prefer parts, fall back to the whole
        segment" rule `segment_covering` already applies. Each
        segment still gets its own timestamped line (same format as
        `desk_widgets/recordings/widget.py`'s own `_load_transcript`),
        tokens within it space-separated. `ms` is highlighted via
        `highlight_at` once the text is in place."""
        self._player.stop()
        self._player.setSource(QUrl())
        self._surface.clear()
        self._waveform_view.clear()
        self._media_stack.setCurrentIndex(2)
        self._name_label.setText(label)
        self._play_button.setEnabled(False)
        self._slider.setEnabled(False)
        self._slider.set_duration(0)
        self._time_label.setText("0:00 / 0:00")
        self._sync_button.setEnabled(False)  # no single continuous position to sync the timeline from
        lines: list[str] = []
        tokens: list[_TranscriptToken] = []
        offset = 0
        for segment in segments:
            prefix = f"[{format_time_iso(segment.start_ms)[11:19]}]{'' if segment.final else '~'} "
            line = prefix
            units = segment.parts or (segment,)
            for i, unit in enumerate(units):
                if i:
                    line += " "
                char_start = offset + len(line)
                line += unit.text
                char_end = offset + len(line)
                tokens.append(_TranscriptToken(unit.start_ms, unit.end_ms, char_start, char_end))
            lines.append(line)
            offset += len(line) + 1  # +1 for the "\n" `setPlainText` will join lines with
        self._tokens = tokens
        self._transcript_view.setPlainText("\n".join(lines) if lines else "(empty transcript)")
        self.highlight_at(ms)

    def highlight_at(self, ms: int) -> None:
        """Moves the transcript highlight to whichever token (word,
        phrase, or whole segment -- see `set_transcript`) covers `ms`,
        without rebuilding the text itself (TODO `5c6110a`) -- the
        timeline-move counterpart to a reseek, for a transcript: called
        directly by `VideoTimelineWidget._load_row_into_viewer` when
        the same transcript file is still loaded, so moving the
        timeline only shifts which word is highlighted, not the whole
        view. Uses `_token_covering` (TODO `5b2daf2`), not a plain
        inclusive-both-ends scan -- see that function's own docstring
        for the backward-snap bug that caused."""
        token = _token_covering(self._tokens, ms)
        if token is None:
            self._transcript_view.setExtraSelections([])
            return
        self._highlight_token(token)

    def _token_at_char(self, char_offset: int) -> "_TranscriptToken | None":
        return next((t for t in self._tokens if t.char_start <= char_offset < t.char_end), None)

    def _on_transcript_clicked(self, char_offset: int) -> None:
        """Clicking a word/phrase selects it and reports its own
        absolute start time so `VideoTimelineWidget` can move the
        timeline there too (TODO `5c6110a`) -- "clicking on a word...
        should select it and move the viewer playhead to it", per the
        user's own request."""
        token = self._token_at_char(char_offset)
        if token is None:
            return
        self._highlight_token(token)
        self.playhead_time_requested.emit(token.start_ms)

    def _highlight_token(self, token: "_TranscriptToken") -> None:
        cursor = QTextCursor(self._transcript_view.document())
        cursor.setPosition(token.char_start)
        cursor.setPosition(token.char_end, QTextCursor.MoveMode.KeepAnchor)
        selection = QTextEdit.ExtraSelection()
        selection.cursor = cursor
        selection.format.setBackground(QColor(255, 230, 80, 90))
        self._transcript_view.setExtraSelections([selection])
        self._transcript_view.set_highlight_cursor(cursor)
        self._transcript_view.ensureCursorVisible()

    def clear(self, message: str = "Select a row to view its recording.") -> None:
        self._player.stop()
        self._player.setSource(QUrl())
        self._surface.clear()
        self._waveform_view.clear()
        self._transcript_view.clear()
        self._transcript_view.setExtraSelections([])
        self._tokens = []
        self._media_stack.setCurrentIndex(0)
        self._name_label.setText(message)
        self._play_button.setEnabled(False)
        self._slider.setEnabled(False)
        self._slider.set_duration(0)
        self._time_label.setText("0:00 / 0:00")
        self._sync_button.setEnabled(False)

    def _toggle_play(self) -> None:
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def _on_playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self._play_button.setText("Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play")

    def _on_duration_changed(self, duration_ms: int) -> None:
        self._slider.set_duration(duration_ms)
        self._waveform_view.set_duration(duration_ms)
        self._update_time_label()

    def _on_position_changed(self, position_ms: int) -> None:
        if not self._slider_being_dragged:
            self._slider.set_position(position_ms)
        self._waveform_view.set_position(position_ms)
        self._update_time_label()

    def _update_time_label(self) -> None:
        self._time_label.setText(f"{_format_duration(self._player.position())} / {_format_duration(self._player.duration())}")

    def _on_slider_pressed(self) -> None:
        self._slider_being_dragged = True

    def _on_slider_released(self) -> None:
        self._slider_being_dragged = False
        # No final re-seek-to-"value" here, unlike the old QSlider-based
        # version: _PaintedSeekBar has no separate "value" concept to
        # read back -- every _on_seek_requested call during the drag
        # (including, in practice, the one immediately before release)
        # already called setPosition() with the live position.

    def _on_seek_requested(self, position_ms: int) -> None:
        """Live playhead dragging (TODO 67fb7cd): the slider's own
        `sliderMoved` (fired continuously while dragging, unlike
        `sliderReleased`) and `_WaveformView.seek_requested` (pressing
        or dragging anywhere on the waveform) both land here and seek
        immediately, so the video frame / waveform cursor / time label
        all track the drag live instead of only jumping once on
        release."""
        self._player.setPosition(position_ms)

    def _on_error(self, error: QMediaPlayer.Error, error_string: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            logger.error("Video Timeline detail viewer playback error: %s", error_string)
            self._name_label.setText(f"Playback error: {error_string}")
            self._finish_pending_load()  # errorOccurred isn't guaranteed to come with a terminal mediaStatusChanged too


class VideoTimelineWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._service: RecorderService | None = current_context.get_recorder_service()
        # Cache of already-resolved tracks, keyed by (kind, name,
        # session) -- see the module docstring's plan reference:
        # re-probing every recording's duration on every 10s refresh
        # doesn't scale even at "not a mess"-sized recording counts, so
        # only a genuinely new entry gets a fresh probing QMediaPlayer.
        self._cache: dict[tuple, Track] = {}
        self._duration_players: dict[tuple, QMediaPlayer] = {}
        # Shared throttle (TODO `dd10108`) across duration probing,
        # thumbnail-capture subprocesses, and the embedded viewer's own
        # file opens -- see _MediaJobQueue's own docstring.
        self._media_queue = _MediaJobQueue(_MAX_CONCURRENT_MEDIA_JOBS)
        self._thumbnail_processes: dict[tuple, QProcess] = {}
        self._tracks: dict[str, list[Track]] = {kind: [] for kind in TRACK_KINDS}
        self._query_ms: int | None = None
        # Sessions (TODO 9a5c105): shared, project-level data
        # (desk.video_sessions), reloaded every refresh() so a session
        # created in a different placed instance shows up here too.
        # None means "(All recordings)" -- no filter, nothing selected.
        self._sessions: list[video_sessions.Session] = []
        self._active_session_id: str | None = None

        self._banner = QLabel()
        self._banner.setWordWrap(True)
        self._banner.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        refresh_button = QPushButton("Refresh")
        refresh_button.clicked.connect(self.refresh)
        fit_button = QPushButton("Fit All")
        fit_button.clicked.connect(self._on_fit_clicked)

        # Two mutually-exclusive tool-mode buttons (manual radio, not
        # QButtonGroup -- two buttons don't need the machinery). A
        # plain click always queries in either mode; only what a real
        # drag means changes (pan the view vs. draw a zoom-to
        # selection box that's never kept after release).
        self._pan_button = QPushButton("Pan")
        self._pan_button.setCheckable(True)
        self._pan_button.setChecked(True)
        self._pan_button.clicked.connect(lambda: self._on_tool_mode_clicked(TOOL_PAN))
        self._box_zoom_button = QPushButton("Box Zoom")
        self._box_zoom_button.setCheckable(True)
        self._box_zoom_button.clicked.connect(lambda: self._on_tool_mode_clicked(TOOL_BOX_ZOOM))

        toolbar = QHBoxLayout()
        toolbar.addWidget(refresh_button)
        toolbar.addWidget(fit_button)
        toolbar.addWidget(self._pan_button)
        toolbar.addWidget(self._box_zoom_button)
        toolbar.addStretch()

        # Sessions row: a picker (never a raw QComboBox, per
        # python-widget-conventions.md) plus tools to manage the
        # selected session's own extent. "New"/"Update Bounds" both
        # capture the *current view* (box-zoom to the desired range
        # first) rather than needing a third drag gesture.
        session_label = QLabel("Session:")
        session_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._session_picker = PaintedComboBox()
        self._session_picker.currentIndexChanged.connect(self._on_session_picked)
        new_session_button = QPushButton("New Session")
        new_session_button.clicked.connect(self._on_new_session_clicked)
        self._update_bounds_button = QPushButton("Update Bounds")
        self._update_bounds_button.clicked.connect(self._on_update_bounds_clicked)
        self._rename_session_button = QPushButton("Rename")
        self._rename_session_button.clicked.connect(self._on_rename_session_clicked)
        self._delete_session_button = QPushButton("Delete")
        self._delete_session_button.clicked.connect(self._on_delete_session_clicked)
        session_row = QHBoxLayout()
        session_row.addWidget(session_label)
        session_row.addWidget(self._session_picker)
        session_row.addWidget(new_session_button)
        session_row.addWidget(self._update_bounds_button)
        session_row.addWidget(self._rename_session_button)
        session_row.addWidget(self._delete_session_button)
        session_row.addStretch()
        self._update_session_buttons_enabled()

        self._ruler = _TimelineRuler()
        self._ruler.query_requested.connect(self._on_query)
        self._ruler.thumbnail_requested.connect(self._on_thumbnail_requested)

        # Always-present, not a tooltip-only explanation: the "~"
        # marker (see effective_start_ms's own docstring) only ever
        # means "this track's start is a file-mtime guess, not a
        # measurement" -- easy to forget/never discover if its only
        # explanation lives in a lone symbol with nothing nearby
        # spelling it out.
        self._legend = QLabel("~ marks an approximate start time (no exact recorder timestamp available).")
        self._legend.setWordWrap(True)
        self._legend.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        # Caption above the table: either the "click to query"
        # instruction, or the queried timestamp once one exists.
        self._query_caption = QLabel("Click the timeline to see what's active at a point in time.")
        self._query_caption.setWordWrap(True)
        self._query_caption.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        # Metadata table (left half) + embedded media viewer (right
        # half) -- replaces the old plain-text readout and its
        # clickable file link (TODO `73bf5ee`), which didn't surface a
        # preview for the user live. Selecting a row is now the only
        # way to open a recording; see _on_detail_row_selected.
        self._detail_table = QTableWidget(0, 4)
        self._detail_table.setHorizontalHeaderLabels(["Kind", "Details", "Start", "Duration"])
        self._detail_table.verticalHeader().setVisible(False)
        self._detail_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._detail_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._detail_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self._detail_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._detail_table.itemSelectionChanged.connect(self._on_detail_row_selected)
        self._detail_table.setMinimumHeight(180)
        # Parallel to the table's own rows -- see DetailRow's own
        # docstring for what each one carries.
        self._detail_rows: list[DetailRow] = []

        self._viewer = _DetailMediaViewer()
        self._viewer.setMinimumHeight(180)
        self._viewer.sync_requested.connect(self._on_viewer_sync_requested)
        self._viewer.playhead_time_requested.connect(self._on_query)
        # Opening a file in the viewer draws on the same shared
        # QMediaPlayer-opening budget as probing/thumbnailing (TODO
        # `dd10108`) -- load_finished fires once that open is actually
        # done (loaded, errored, or timed out), freeing the slot.
        self._viewer.load_finished.connect(self._media_queue.release)
        # The Track currently loaded into self._viewer (TODO `5c6110a`),
        # or None -- see DetailRow.track's own docstring for why
        # identity comparison against this is how a timeline move tells
        # "still the same recording, just reseek" from "reload".
        self._viewer_track: Track | None = None

        detail_row = QHBoxLayout()
        detail_row.addWidget(self._detail_table, 1)
        detail_row.addWidget(self._viewer, 1)

        layout = QVBoxLayout(self)
        layout.addWidget(self._banner)
        layout.addLayout(toolbar)
        layout.addLayout(session_row)
        layout.addWidget(self._ruler, 2)
        layout.addWidget(self._legend)
        layout.addWidget(self._query_caption)
        layout.addLayout(detail_row, 1)

        # Capture resources, not self -- same defensive posture as
        # every other QMediaPlayer-owning widget here (a confirmed
        # FFmpeg-backend close hang; see desk_widgets/video_player/
        # widget.py's own teardown comment for the fuller rationale).
        duration_players = self._duration_players
        thumbnail_processes = self._thumbnail_processes
        refresh_timer_holder: list[QTimer] = []

        def _teardown() -> None:
            for player in duration_players.values():
                player.stop()
            for process in thumbnail_processes.values():
                process.kill()  # a disposable child -- no graceful-shutdown handshake needed, same as _kill_thumbnail_job
            for t in refresh_timer_holder:
                t.stop()

        self.destroyed.connect(_teardown)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self.refresh)
        self._refresh_timer.start(REFRESH_INTERVAL_MS)
        refresh_timer_holder.append(self._refresh_timer)

        self.refresh()

    # -- scanning / caching ---------------------------------------------

    def refresh(self) -> None:
        if self._service is None:
            self._banner.setText("The recorder service is not available in this Desk.")
            return
        self._banner.setText("")
        self._refresh_sessions()
        entries = recording_catalog.scan(self._service)
        seen_keys = set()
        tracks: dict[str, list[Track]] = {kind: [] for kind in TRACK_KINDS}
        for entry in entries:
            key = _entry_key(entry)
            seen_keys.add(key)
            track = self._cache.get(key)
            if track is None:
                track = self._build_transcript_track(entry) if entry.kind == "transcript" else self._build_file_track(entry, key)
                self._cache[key] = track
            tracks[entry.kind].append(track)
        for key in list(self._cache):
            if key not in seen_keys:
                del self._cache[key]
                # A job already *in flight* for this now-gone key is
                # torn down directly; one still sitting in
                # self._media_queue's own pending list (not yet
                # started) is left alone rather than surgically
                # removed -- the generic queue only holds opaque
                # closures, not per-job keys, to stay reusable across
                # probe/thumbnail/viewer-open jobs (TODO `dd10108`), so
                # it has no way to find "the one for this key" to drop.
                # It'll simply run later against a path that no longer
                # exists and fail/no-op the same way a still-in-flight
                # one already has to tolerate (errorOccurred, a probe
                # timeout) -- wasted, not wrong.
                player = self._duration_players.pop(key, None)
                if player is not None:
                    player.stop()
                    player.deleteLater()
                    self._media_queue.release()
                process = self._thumbnail_processes.pop(key, None)
                if process is not None:
                    process.kill()
                    self._media_queue.release()
        active_session = self._find_session(self._active_session_id)
        if active_session is not None:
            tracks = {kind: [t for t in lst if _track_overlaps_session(t, active_session)] for kind, lst in tracks.items()}
        self._tracks = tracks
        self._ruler.set_tracks(tracks)
        if not entries:
            self._banner.setText("No recordings yet — use the Recorder widget to make one.")
        elif active_session is not None and not any(tracks.values()):
            self._banner.setText(f'No recordings overlap session "{active_session.name}".')
        self._update_detail_panel()

    def _find_session(self, session_id: str | None) -> "video_sessions.Session | None":
        if session_id is None:
            return None
        return next((s for s in self._sessions if s.id == session_id), None)

    def _build_file_track(self, entry, key: tuple) -> Track:
        start_ms, is_exact = effective_start_ms(entry)
        track = Track(kind=entry.kind, entry=entry, start_ms=start_ms, is_exact=is_exact)
        cached = _cached_duration_ms(entry)
        if cached is not None:
            track.end_ms = track.start_ms + cached
            return track
        self._media_queue.submit(lambda: self._start_duration_probe(key, track, entry))
        return track

    def _start_duration_probe(self, key: tuple, track: Track, entry) -> None:
        # No QAudioOutput anywhere: this widget never plays audible
        # sound, and no QVideoSink either -- only durationChanged is
        # wired up (thumbnail capture is a separate subprocess, see
        # _start_thumbnail_job, not anything this player does).
        player = QMediaPlayer(self)
        player.durationChanged.connect(lambda duration_ms, k=key, tr=track: self._on_duration_known(k, tr, duration_ms))
        player.errorOccurred.connect(lambda error, message, k=key, name=entry.name: self._on_player_error(k, name, error, message))
        self._duration_players[key] = player
        # An in-progress recording may never report either way; don't let
        # it hold a slot forever.
        QTimer.singleShot(_PROBE_TIMEOUT_MS, lambda k=key, p=player: self._release_probe(k, p))
        player.setSource(QUrl.fromLocalFile(str(entry.path)))

    def _release_probe(self, key: tuple, player) -> None:
        if self._duration_players.get(key) is not player:
            return
        del self._duration_players[key]
        player.stop()
        player.deleteLater()
        self._media_queue.release()

    def _on_duration_known(self, key: tuple, track: Track, duration_ms: int) -> None:
        player = self._duration_players.pop(key, None)
        if player is not None:
            player.stop()
            player.deleteLater()
            self._media_queue.release()
        if duration_ms <= 0:
            return  # leave it permanently "measuring…" -- see _on_player_error
        track.end_ms = track.start_ms + duration_ms
        _store_duration_ms(track.entry, duration_ms)
        self._ruler.set_tracks(self._tracks)
        self._update_detail_panel()

    def _on_player_error(self, key: tuple, name: str, error, message: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            player = self._duration_players.get(key)
            if player is not None:
                self._release_probe(key, player)
            # Expected and already documented (LEARNINGS.md) for an
            # in-progress recording (no moov atom yet) -- leave the
            # track permanently "measuring…" rather than treating this
            # as a widget bug; still clean up the now-dead player.
            logger.info("Video Timeline: couldn't read duration for %s: %s", name, message)

    # -- thumbnails (TODO `dd10108`) --------------------------------------
    #
    # Reviving TODO `73bf5ee`'s own video-bar thumbnails, shipped without
    # the actual frame capture because grabbing a QVideoSink frame
    # in-process is confirmed unsafe (LEARNINGS.md: a real recording
    # either delivered zero frames, or segfaulted the whole process).
    # desk.video_thumbnail does the exact same QMediaPlayer/QVideoSink
    # work, just in a disposable child process -- a crash there only
    # kills the child.

    def _on_thumbnail_requested(self, track: Track) -> None:
        """Connected to `_TimelineRuler.thumbnail_requested` -- fired at
        most once per `Track` (that signal's own `thumbnails_requested`
        guard), the first time its bar is painted wide enough to show
        at least one."""
        key = _entry_key(track.entry)
        cached = self._load_cached_thumbnails(track.entry)
        if cached:
            track.thumbnails = cached
            self._ruler.update()
            return
        self._media_queue.submit(lambda: self._start_thumbnail_job(key, track))

    def _load_cached_thumbnails(self, entry) -> dict:
        """Thumbnails already captured on a previous run and referenced
        in this file's own metadata (TODO `dd10108`'s own caching ask)
        -- no subprocess needed at all when these are still fresh
        (`get_tag` already returns nothing for a stale/missing tag)."""
        tag = media_metadata.get_tag(entry.path, _duration_tag_name(entry))
        names = tag.get("thumbnails") if isinstance(tag, dict) else None
        if not isinstance(names, dict):
            return {}
        images = {}
        for label, filename in names.items():
            if label not in ("first", "middle", "last") or not isinstance(filename, str):
                continue
            found = media_metadata.thumbnail_path(entry.path, filename)
            if found is None:
                continue
            image = QImage(str(found))
            if not image.isNull():
                images[label] = image
        return images

    def _start_thumbnail_job(self, key: tuple, track: Track) -> None:
        if track.end_ms is None or track.entry.path is None:
            self._media_queue.release()
            return
        duration_ms = track.end_ms - track.start_ms
        if duration_ms <= 0:
            self._media_queue.release()
            return
        # "first" always; "last"/"middle" only once there's enough
        # separate duration for them to mean something different from
        # "first" (and from each other) -- small margins (not just
        # 0/duration/duration/2) so a very short recording doesn't ask
        # for three near-identical frames.
        labels = ["first"]
        targets = [min(100, duration_ms // 2)]
        if duration_ms > 1_000:
            labels.append("last")
            targets.append(max(0, duration_ms - 200))
        if duration_ms > 2_000:
            labels.append("middle")
            targets.append(duration_ms // 2)
        out_dir = tempfile.mkdtemp(prefix="desk-video-timeline-thumb-")
        stem = "thumb"
        argv = video_thumbnail.build_argv(sys.executable, str(track.entry.path), out_dir, stem, targets)
        process = QProcess(self)
        process.finished.connect(
            lambda *_a, k=key, tr=track, d=out_dir, lbls=labels, p=process: self._on_thumbnail_process_finished(k, tr, d, lbls, p)
        )
        self._thumbnail_processes[key] = process
        QTimer.singleShot(_THUMBNAIL_TIMEOUT_MS, lambda k=key, p=process: self._kill_thumbnail_job(k, p))
        process.start(argv[0], argv[1:])

    def _kill_thumbnail_job(self, key: tuple, process) -> None:
        if self._thumbnail_processes.get(key) is not process:
            return  # already finished normally
        process.kill()  # its own `finished` handler does the rest (and is the only one that releases the queue slot)

    def _on_thumbnail_process_finished(self, key: tuple, track: Track, out_dir: str, labels: list[str], process) -> None:
        if self._thumbnail_processes.get(key) is not process:
            return  # already handled (e.g. the key's own recording vanished -- see refresh())
        del self._thumbnail_processes[key]
        process.deleteLater()
        images: dict[str, QImage] = {}
        stored_names: dict[str, str] = {}
        for i, label in enumerate(labels):
            png_path = Path(out_dir) / f"thumb.{i}.png"
            if not png_path.is_file():
                continue  # this target timed out in the subprocess -- not every label is guaranteed one
            image = QImage(str(png_path))
            if image.isNull():
                continue
            images[label] = image.scaledToHeight(_RULER_ROW_PX, Qt.TransformationMode.SmoothTransformation)
            filename = f"{track.entry.path.name}.{label}.thumb.png"
            if media_metadata.store_thumbnail(track.entry.path, filename, png_path.read_bytes()) is not None:
                stored_names[label] = filename
        shutil.rmtree(out_dir, ignore_errors=True)
        track.thumbnails = images
        if stored_names:
            tag_name = _duration_tag_name(track.entry)
            existing = media_metadata.get_tag(track.entry.path, tag_name)
            merged = dict(existing) if isinstance(existing, dict) else {}
            merged["thumbnails"] = stored_names
            try:
                media_metadata.set_tags(track.entry.path, {tag_name: merged})
            except media_metadata.MetadataError:
                pass  # a cache; failing to record it only means capturing again next time
        self._ruler.update()
        self._media_queue.release()

    def _build_transcript_track(self, entry) -> Track:
        segments: tuple = ()
        if self._service is not None:
            try:
                pool = self._service.pool_dir()
                segments = tuple(transcript_pool.read_collapsed(pool, entry.session))
            except RecorderError:
                pass
        if not segments:
            return Track(kind="transcript", entry=entry, start_ms=entry.timestamp_ms, is_exact=False, end_ms=entry.timestamp_ms)
        start_ms = min(s.start_ms for s in segments)
        end_ms = max(s.end_ms for s in segments)
        return Track(kind="transcript", entry=entry, start_ms=start_ms, is_exact=True, end_ms=end_ms, segments=segments)

    # -- sessions (TODO 9a5c105) ------------------------------------------

    def _desk_dir(self) -> Path | None:
        if self._service is None:
            return None
        try:
            return self._service.desk_dir()
        except RecorderError:
            return None

    def _refresh_sessions(self) -> None:
        """Reloads the shared sessions file and re-syncs the picker --
        called from every refresh() (not just at construction), so a
        session created in a *different* placed instance shows up
        here too. Signals are blocked while repopulating: without
        that, re-selecting the still-active session's new row
        position would re-fire _on_session_picked on every routine
        10s refresh, silently snapping the view back to that session's
        exact bounds and undoing any manual pan/zoom the user did
        while looking at it."""
        desk_dir = self._desk_dir()
        self._sessions = video_sessions.load_sessions(desk_dir) if desk_dir is not None else []
        self._session_picker.blockSignals(True)
        self._session_picker.clear()
        self._session_picker.addItem(_ALL_SESSIONS_LABEL, None)
        restore_index = 0
        for session in self._sessions:
            self._session_picker.addItem(_session_label(session), session.id)
            if session.id == self._active_session_id:
                restore_index = self._session_picker.count() - 1
        if self._active_session_id is not None and restore_index == 0:
            # The previously active session vanished (deleted from
            # under this instance by another one) -- fall back to "all
            # recordings" cleanly rather than showing a stuck filter
            # for a session that no longer exists.
            self._active_session_id = None
        self._session_picker.setCurrentIndex(restore_index)
        self._session_picker.blockSignals(False)
        self._update_session_buttons_enabled()

    def _update_session_buttons_enabled(self) -> None:
        has_session = self._active_session_id is not None
        self._update_bounds_button.setEnabled(has_session)
        self._rename_session_button.setEnabled(has_session)
        self._delete_session_button.setEnabled(has_session)

    def _on_session_picked(self, _index: int) -> None:
        session_id = self._session_picker.currentData()
        self._active_session_id = session_id
        session = self._find_session(session_id)
        if session is None:
            self._ruler.fit_to_data()
        else:
            self._ruler.set_view(session.start_ms, session.end_ms)
        self._update_session_buttons_enabled()
        self.refresh()  # re-filters tracks immediately rather than waiting up to 10s

    def _on_new_session_clicked(self) -> None:
        desk_dir = self._desk_dir()
        if desk_dir is None:
            return
        start, end = self._ruler.view()
        if end <= start:
            return
        # parent=None: this widget's content is embedded in the
        # zoomable canvas via a QGraphicsProxyWidget, and a dialog
        # parented to it renders wrong -- see
        # python-widget-conventions.md's "Popups from embedded
        # widgets" (the same reasoning widgets/svg_editor/widget.py's
        # own QInputDialog.getText(None, ...) call already follows).
        name, ok = QInputDialog.getText(None, "New Session", "Session name:")
        name = name.strip()
        if not ok or not name:
            return
        session = video_sessions.Session(id=video_sessions.new_session_id(), name=name, start_ms=start, end_ms=end)
        video_sessions.save_sessions(desk_dir, video_sessions.load_sessions(desk_dir) + [session])
        self._active_session_id = session.id
        self.refresh()

    def _on_update_bounds_clicked(self) -> None:
        desk_dir = self._desk_dir()
        if desk_dir is None or self._active_session_id is None:
            return
        start, end = self._ruler.view()
        if end <= start:
            return
        sessions = video_sessions.load_sessions(desk_dir)
        updated = [
            video_sessions.Session(id=s.id, name=s.name, start_ms=start, end_ms=end) if s.id == self._active_session_id else s
            for s in sessions
        ]
        if updated == sessions:
            return  # the active session vanished from under us; nothing to update
        video_sessions.save_sessions(desk_dir, updated)
        self.refresh()

    def _on_rename_session_clicked(self) -> None:
        desk_dir = self._desk_dir()
        if desk_dir is None or self._active_session_id is None:
            return
        sessions = video_sessions.load_sessions(desk_dir)
        current = next((s for s in sessions if s.id == self._active_session_id), None)
        if current is None:
            return
        name, ok = QInputDialog.getText(None, "Rename Session", "Session name:", text=current.name)
        name = name.strip()
        if not ok or not name:
            return
        updated = [
            video_sessions.Session(id=s.id, name=name, start_ms=s.start_ms, end_ms=s.end_ms) if s.id == current.id else s
            for s in sessions
        ]
        video_sessions.save_sessions(desk_dir, updated)
        self.refresh()

    def _on_delete_session_clicked(self) -> None:
        desk_dir = self._desk_dir()
        if desk_dir is None or self._active_session_id is None:
            return
        sessions = video_sessions.load_sessions(desk_dir)
        current = next((s for s in sessions if s.id == self._active_session_id), None)
        if current is None:
            return
        if not self._confirm("Delete Session", f'Delete session "{current.name}"? This cannot be undone.'):
            return
        video_sessions.save_sessions(desk_dir, [s for s in sessions if s.id != current.id])
        self._active_session_id = None
        self._ruler.fit_to_data()
        self.refresh()

    def _confirm(self, title: str, message: str) -> bool:
        """Desk-internal popups service, not a bare `QMessageBox`
        parented to this widget -- same reasoning (and the same
        pattern) `widgets/state_manager/widget.py`'s own `_confirm`
        helper already uses: a real `QMessageBox` here doesn't account
        for the Workspace Canvas's own zoom/pan transform. No opener
        registered (e.g. headless) is treated as "don't delete", the
        same safe default that helper's own doc comment states."""
        opener = current_context.get_popup_opener()
        if opener is None:
            return False
        return opener(title, message, ["Delete", "Cancel"], "Cancel") == "Delete"

    # -- view / query ----------------------------------------------------

    def _on_fit_clicked(self) -> None:
        self._ruler.fit_to_data()

    def _on_tool_mode_clicked(self, mode: str) -> None:
        self._pan_button.setChecked(mode == TOOL_PAN)
        self._box_zoom_button.setChecked(mode == TOOL_BOX_ZOOM)
        self._ruler.set_tool_mode(mode)

    def _on_query(self, ms: int) -> None:
        """Moving the timeline -- a ruler click, the viewer's own
        "Sync Timeline" button (`_on_viewer_sync_requested`), or a
        transcript word/phrase click (`_viewer.playhead_time_requested`)
        -- all land here (TODO `5c6110a`), so all three re-sync the
        embedded viewer to the new point the same way."""
        self._query_ms = ms
        self._ruler.set_query(ms)
        self._update_detail_panel()
        self._sync_viewer_to_query(ms)

    def _on_viewer_sync_requested(self) -> None:
        """"Sync Timeline" (TODO `5c6110a`): moves the *timeline* to
        match the viewer's own current position -- the opposite
        direction from `_on_query` syncing the viewer to the timeline.
        Only meaningful for a file-kind row actually loaded (a
        transcript has no single continuous "position"; the button is
        disabled there -- see `_DetailMediaViewer.set_transcript`)."""
        if self._viewer_track is None or self._viewer_track.kind == "transcript":
            return
        self._on_query(self._viewer_track.start_ms + self._viewer.current_position_ms())

    def _row_for_kind(self, kind: str, ms: int) -> DetailRow:
        """The `DetailRow` for whichever of `kind`'s tracks is active
        at `ms`. The Start column reuses the ruler's own `~` convention
        for an approximate start (TODO `73bf5ee`'s legend, directly
        above this table, already explains it) instead of repeating
        "approximate" in prose the way the old readout did. A
        transcript row's own Details column is `name@time` (TODO
        `67fb7cd`) -- the session identified like any other kind's own
        file, qualified with the active phrase's own time -- not the
        phrase's text, which the embedded viewer now shows in full
        instead (`_on_detail_row_selected` -> `set_transcript`)."""
        for track in self._tracks.get(kind, ()):
            if kind == "transcript":
                segment = segment_covering(track.segments, ms)
                if segment is not None:
                    duration = _format_duration(segment.end_ms - segment.start_ms)
                    start_text = format_time_iso(segment.start_ms)[11:19]
                    details = f"{track.entry.name}@{start_text}"
                    return DetailRow(
                        kind, details, start_text, duration, transcript_segments=track.segments, transcript_highlight=segment, track=track
                    )
            elif track.end_ms is not None and track.start_ms <= ms <= track.end_ms:
                duration = _format_duration(track.end_ms - track.start_ms)
                approx = "~" if not track.is_exact else ""
                start_text = approx + format_time_iso(track.start_ms)[11:19]
                return DetailRow(kind, track.entry.name, start_text, duration, path=track.entry.path, track=track)
        return DetailRow(kind, "(none)", "", "")

    def _update_detail_panel(self) -> None:
        if self._query_ms is None:
            self._query_caption.setText("Click the timeline to see what's active at a point in time.")
            self._set_detail_rows([])
            return
        ms = self._query_ms
        rows = [self._row_for_kind(kind, ms) for kind in TRACK_KINDS]
        when = format_time_iso(ms)[:19].replace("T", " ")
        self._query_caption.setText(f"At {when}:")
        self._set_detail_rows(rows)

    def _set_detail_rows(self, rows: list[DetailRow]) -> None:
        """Rebuilds the table from `rows` (see `_row_for_kind`), fixed
        kind-to-row-index order (`TRACK_KINDS`). Preserves whatever row
        was selected across the rebuild -- without this, every routine
        10s `refresh()` (or a probe resolving a duration) would reset
        `currentRow()` to -1 and silently clear the viewer out from
        under anyone mid-playback, since "same index" already means
        "same kind" across rebuilds. `blockSignals` so restoring the
        selection doesn't re-fire `_on_detail_row_selected` (nothing
        about the already-loaded file needs to change just because the
        metadata text around it refreshed)."""
        previous_row = self._detail_table.currentRow()
        self._detail_table.blockSignals(True)
        self._detail_table.setRowCount(len(rows))
        self._detail_rows = list(rows)
        for row, r in enumerate(rows):
            for col, text in enumerate((TRACK_LABELS[r.kind], r.details, r.start_text, r.duration_text)):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._detail_table.setItem(row, col, item)
        if rows and 0 <= previous_row < len(rows):
            self._detail_table.setCurrentCell(previous_row, 0)
        self._detail_table.blockSignals(False)
        if not rows:
            self._viewer.clear()

    def _on_detail_row_selected(self) -> None:
        """Selecting a row is now the only way to open a recording
        (TODO `a28aa17`, replacing the old clickable-file-link hand-off
        to a separate `video_player` instance, which didn't surface a
        preview for the user live) -- loads the row's file straight
        into the embedded viewer beside the table, at the current
        query point's own position within it (TODO `5c6110a`) --
        `self._query_ms`, or the very start if nothing's been queried
        yet. A transcript row with a covering phrase shows the whole
        transcript instead, highlighting it (TODO `67fb7cd`). A
        "(none)" row, or a transcript row with nothing covering the
        query point, clears the viewer with an explanatory message
        instead of silently doing nothing. Always a full (re)load, even
        if the row happens to already match what's loaded -- an
        explicit row pick is a deliberate new selection, unlike a mere
        timeline move (`_sync_viewer_to_query`, which reseeks in place
        instead whenever possible)."""
        row = self._detail_table.currentRow()
        if row < 0 or row >= len(self._detail_rows):
            return
        ms = self._query_ms if self._query_ms is not None else 0
        self._load_row_into_viewer(self._detail_rows[row], ms, reseek_only=False)

    def _sync_viewer_to_query(self, ms: int) -> None:
        """The other half of TODO `5c6110a`'s two-way sync: whenever
        the timeline moves (`_on_query`), the currently-selected row
        (if any) re-syncs the viewer to `ms` -- reseeking in place if
        it's still the same recording (`_load_row_into_viewer`'s own
        `reseek_only=True`, so e.g. a video already loaded and playing
        just jumps position instead of restarting), or loading whatever
        is newly active for that row's own kind otherwise."""
        row = self._detail_table.currentRow()
        if row < 0 or row >= len(self._detail_rows):
            return
        self._load_row_into_viewer(self._detail_rows[row], ms, reseek_only=True)

    def _load_row_into_viewer(self, r: DetailRow, ms: int, *, reseek_only: bool) -> None:
        """Shared by an explicit row pick (`reseek_only=False`, always
        a full load) and a timeline move (`reseek_only=True`, a full
        load only when `r.track` isn't already what's loaded -- see
        `DetailRow.track`'s own docstring for why identity is the right
        comparison). Either way, ends with the viewer positioned at
        `ms`'s own equivalent point within the row's file/transcript --
        a file-kind full load (TODO `dd10108`) passes `ms`'s own
        file-relative offset into `set_file()` itself (performed once
        the file is actually ready, not before) rather than seeking
        separately afterward, which is what makes this true even
        though the open itself is now queued/deferred.

        A genuinely new file-kind load (not a transcript -- see TODO
        `dd10108`'s own plan for why transcripts stay sync/direct)
        goes through `self._media_queue` the same way probing/
        thumbnailing already do, since opening a `QMediaPlayer` here
        draws on the exact same budget -- `priority=True` (TODO
        `27cd3ad`), since this is what the user is actively waiting on
        right now, not background enrichment. `self._viewer_track` is only
        updated once the queued job actually starts (inside the
        closure below), not at submit time -- so a timeline move that
        lands while a load is still queued correctly sees "nothing of
        this matches yet" rather than wrongly treating a not
        -yet-loaded file as already current."""
        if r.kind == "transcript":
            if r.track is None or r.transcript_highlight is None:
                self._viewer.clear(f"No media file for {TRACK_LABELS[r.kind]} at this time.")
                self._viewer_track = None
                return
            if reseek_only and r.track is self._viewer_track:
                self._viewer.highlight_at(ms)
            else:
                self._viewer.set_transcript(r.transcript_segments, ms, r.details)
                self._viewer_track = r.track
        elif r.path is not None and r.track is not None:
            local_ms = max(0, ms - r.track.start_ms)
            if reseek_only and r.track is self._viewer_track:
                self._viewer.seek_to(local_ms)
            else:
                self._viewer.show_loading(r.details)

                def _start(path=r.path, label=r.details, kind=r.kind, pos=local_ms, track=r.track):
                    self._viewer_track = track
                    self._viewer.set_file(path, label, kind, pos)

                # priority=True (TODO `27cd3ad`): the user is actively
                # waiting to see this file now, ahead of whatever
                # background probing/thumbnailing already queued.
                self._media_queue.submit(_start, priority=True)
        else:
            self._viewer.clear(f"No media file for {TRACK_LABELS[r.kind]} at this time.")
            self._viewer_track = None

    # -- widget-local storage: persist the view window, not any pick
    # (there isn't one anymore) -- restored after this widget's own
    # `refresh()` has already fit the view to the full data extent, so
    # restoring simply overrides that with the last zoom/pan.
    def get_widget_local_storage(self) -> dict:
        start, end = self._ruler.view()
        if end <= start:
            return {}
        data = {"view_start_ms": start, "view_end_ms": end}
        if self._active_session_id is not None:
            data["active_session_id"] = self._active_session_id
        return data

    def set_widget_local_storage(self, data: dict) -> None:
        start, end = data.get("view_start_ms"), data.get("view_end_ms")
        if isinstance(start, int) and isinstance(end, int) and end > start:
            self._ruler.set_view(start, end)
        session_id = data.get("active_session_id")
        if isinstance(session_id, str):
            # Not re-applied via _on_session_picked (which would also
            # re-snap the view to the session's bounds) -- the
            # restored view above already *is* that session's bounds,
            # since that's exactly what was saved; refresh() alone
            # re-filters the tracks and re-syncs the picker to match.
            self._active_session_id = session_id
            self.refresh()


def build() -> QWidget:
    return VideoTimelineWidget()
