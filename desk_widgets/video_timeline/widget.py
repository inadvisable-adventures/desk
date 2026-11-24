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

No preview/playback here -- deferred, not dropped (nothing plays, no
`QVideoSink`/`QAudioOutput` anywhere). Click the timeline (a plain
click, not a pan-drag) to query what's active at a point in time; a
label names it. No slicing/moving (TODO `aa42619`) and no compositing
DSL (TODO `5e747da`) here either.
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
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402

from PyQt6.QtCore import QRectF, Qt, QTimer, QUrl, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QColor, QPainter  # noqa: E402
from PyQt6.QtMultimedia import QMediaPlayer  # noqa: E402
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget  # noqa: E402

from desk import recording_catalog, transcript_pool  # noqa: E402
from desk.recorder_service import RecorderError, RecorderService  # noqa: E402
from desk.shell import current_context  # noqa: E402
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
# query click, not a pan -- the two share the same button/gesture.
_DRAG_THRESHOLD_PX = 4


def effective_start_ms(entry: "recording_catalog.Entry") -> tuple[int, bool]:
    """(start_ms, is_exact) for a screen/camera/audio file entry. Exact
    when a `<path>.frame0_ms` sidecar exists --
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
    sidecar = Path(f"{entry.path}.frame0_ms")
    if sidecar.is_file():
        try:
            return int(sidecar.read_text().strip()), True
        except (OSError, ValueError):
            pass
    return entry.timestamp_ms, False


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


def _entry_key(entry: "recording_catalog.Entry") -> tuple:
    return (entry.kind, entry.name, entry.session)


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
        # Time-axis ticks: absolute wall-clock labels (_tick_label), not
        # "elapsed since the view started" -- see that helper's own
        # docstring.
        painter.setPen(self.palette().mid().color())
        tick_count = 5
        for i in range(tick_count + 1):
            ms = self._view_start_ms + view_span * i // tick_count
            x = self.ms_to_x(ms)
            painter.drawLine(int(x), 0, int(x), self.height())
            painter.drawText(int(x) + 2, 12, _tick_label(ms, view_span))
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
                    for segment in track.segments:
                        x0, x1 = self.ms_to_x(segment.start_ms), self.ms_to_x(segment.end_ms)
                        painter.fillRect(QRectF(x0, row_top + 4, max(1.0, x1 - x0), _RULER_ROW_PX - 8), color)
                elif track.end_ms is not None:
                    x0, x1 = self.ms_to_x(track.start_ms), self.ms_to_x(track.end_ms)
                    painter.fillRect(QRectF(x0, row_top + 4, max(1.0, x1 - x0), _RULER_ROW_PX - 8), color)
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
        self._press_pos = None
        self._press_view = None
        self._dragging = False
        event.accept()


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
        self._tracks: dict[str, list[Track]] = {kind: [] for kind in TRACK_KINDS}
        self._query_ms: int | None = None

        self._banner = QLabel()
        self._banner.setWordWrap(True)
        self._banner.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        refresh_button = QPushButton("Refresh")
        refresh_button.clicked.connect(self.refresh)
        fit_button = QPushButton("Fit All")
        fit_button.clicked.connect(self._on_fit_clicked)
        toolbar = QHBoxLayout()
        toolbar.addWidget(refresh_button)
        toolbar.addWidget(fit_button)
        toolbar.addStretch()

        self._ruler = _TimelineRuler()
        self._ruler.query_requested.connect(self._on_query)

        self._readout = QLabel("Click the timeline to see what's active at a point in time.")
        self._readout.setWordWrap(True)
        self._readout.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        layout = QVBoxLayout(self)
        layout.addWidget(self._banner)
        layout.addLayout(toolbar)
        layout.addWidget(self._ruler, 1)
        layout.addWidget(self._readout)

        # Capture resources, not self -- same defensive posture as
        # every other QMediaPlayer-owning widget here (a confirmed
        # FFmpeg-backend close hang; see desk_widgets/video_player/
        # widget.py's own teardown comment for the fuller rationale).
        duration_players = self._duration_players
        refresh_timer_holder: list[QTimer] = []

        def _teardown() -> None:
            for player in duration_players.values():
                player.stop()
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
                player = self._duration_players.pop(key, None)
                if player is not None:
                    player.stop()
                    player.deleteLater()
        self._tracks = tracks
        self._ruler.set_tracks(tracks)
        if not entries:
            self._banner.setText("No recordings yet — use the Recorder widget to make one.")
        self._update_readout()

    def _build_file_track(self, entry, key: tuple) -> Track:
        start_ms, is_exact = effective_start_ms(entry)
        track = Track(kind=entry.kind, entry=entry, start_ms=start_ms, is_exact=is_exact)
        # No QVideoSink, no QAudioOutput: this widget never plays
        # anything, only learns each file's duration (to size its bar)
        # from `durationChanged` -- lighter weight, and the right
        # choice now that many of these can be alive at once (one per
        # recording, not at most three).
        player = QMediaPlayer(self)
        player.durationChanged.connect(lambda duration_ms, k=key, tr=track: self._on_duration_known(k, tr, duration_ms))
        player.errorOccurred.connect(lambda error, message, name=entry.name: self._on_player_error(name, error, message))
        player.setSource(QUrl.fromLocalFile(str(entry.path)))
        self._duration_players[key] = player
        return track

    def _on_duration_known(self, key: tuple, track: Track, duration_ms: int) -> None:
        player = self._duration_players.pop(key, None)
        if player is not None:
            player.stop()
            player.deleteLater()
        if duration_ms <= 0:
            return  # leave it permanently "measuring…" -- see _on_player_error
        track.end_ms = track.start_ms + duration_ms
        self._ruler.set_tracks(self._tracks)
        self._update_readout()

    def _on_player_error(self, name: str, error, message: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            # Expected and already documented (LEARNINGS.md) for an
            # in-progress recording (no moov atom yet) -- leave the
            # track permanently "measuring…" rather than treating this
            # as a widget bug; still clean up the now-dead player.
            logger.info("Video Timeline: couldn't read duration for %s: %s", name, message)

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

    # -- view / query ----------------------------------------------------

    def _on_fit_clicked(self) -> None:
        self._ruler.fit_to_data()

    def _on_query(self, ms: int) -> None:
        self._query_ms = ms
        self._ruler.set_query(ms)
        self._update_readout()

    def _update_readout(self) -> None:
        if self._query_ms is None:
            self._readout.setText("Click the timeline to see what's active at a point in time.")
            return
        ms = self._query_ms
        parts = []
        for kind in TRACK_KINDS:
            text = "(none)"
            for track in self._tracks.get(kind, ()):
                if kind == "transcript":
                    segment = segment_covering(track.segments, ms)
                    if segment is not None:
                        text = f'"{segment.text}"'
                        break
                elif track.end_ms is not None and track.start_ms <= ms <= track.end_ms:
                    text = f"{track.entry.name} ({_format_duration(track.end_ms - track.start_ms)})"
                    break
            parts.append(f"{TRACK_LABELS[kind]}: {text}")
        when = format_time_iso(ms)[:19].replace("T", " ")
        self._readout.setText(f"At {when} — " + "   ".join(parts))

    # -- widget-local storage: persist the view window, not any pick
    # (there isn't one anymore) -- restored after this widget's own
    # `refresh()` has already fit the view to the full data extent, so
    # restoring simply overrides that with the last zoom/pan.
    def get_widget_local_storage(self) -> dict:
        start, end = self._ruler.view()
        if end <= start:
            return {}
        return {"view_start_ms": start, "view_end_ms": end}

    def set_widget_local_storage(self, data: dict) -> None:
        start, end = data.get("view_start_ms"), data.get("view_end_ms")
        if isinstance(start, int) and isinstance(end, int) and end > start:
            self._ruler.set_view(start, end)


def build() -> QWidget:
    return VideoTimelineWidget()
