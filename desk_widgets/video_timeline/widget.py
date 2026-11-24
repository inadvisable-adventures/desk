"""Video Timeline: a read-only view of a recording's screen video,
camera video, standalone audio, and transcript, laid out on one shared
time axis, positioned by when each was *actually* recorded rather than
just listed or concatenated (TODO `9493c8d`,
plans/video-timeline-widget-readonly-view.md).

DeskRecorder's own data model has no "session" linking a screen file,
a camera file, and a transcript together (see `desk.recording_catalog`'s
own docstring) -- so instead of pretending a session exists, this
widget offers four independent pickers (Screen/Camera/Audio/
Transcript); any subset can be chosen, and the timeline draws one
track per pick, aligned by real epoch-ms time. No slicing/moving a
piece on the timeline (TODO `aa42619`) and no compositing DSL (TODO
`5e747da`) here -- this widget only shows what already happened.
"""
import os

# Must be set before anything in this process constructs its first
# QtMultimedia object -- see desk_widgets/video_player/widget.py's own
# copy of this comment for why (a confirmed FFmpeg-backend close hang).
# Idempotent (`setdefault`).
os.environ.setdefault("QT_MEDIA_BACKEND", "darwin")

import logging  # noqa: E402
import time  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from pathlib import Path  # noqa: E402

from PyQt6.QtCore import QRectF, QSizeF, Qt, QTimer, QUrl, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter, QTextCharFormat, QTextCursor  # noqa: E402
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from desk import recording_catalog, transcript_pool  # noqa: E402
from desk.geometry import fit_rect  # noqa: E402
from desk.recorder_service import RecorderError, RecorderService  # noqa: E402
from desk.shell import current_context  # noqa: E402
from desk.shell.qt_controls import PaintedComboBox  # noqa: E402
from desk.widget_logs import format_time_iso  # noqa: E402

logger = logging.getLogger(__name__)

REFRESH_INTERVAL_MS = 10_000
PLAY_TICK_MS = 50
# Fixed row order, top to bottom, matching the pickers above them.
TRACK_KINDS = ("screen", "camera", "audio", "transcript")
TRACK_LABELS = {"screen": "Screen", "camera": "Camera", "audio": "Audio", "transcript": "Transcript"}
FILE_KINDS = ("screen", "camera", "audio")
_RULER_MARGIN_PX = 8
_RULER_ROW_PX = 28
# Width reserved for each row's own fixed label (e.g. "Screen"), so the
# time axis (ticks, bars, "measuring…"/"~" annotations) never starts
# so close to the left edge that it collides with that text -- it
# always does for whichever track happens to start at (or near) the
# left of the current span, confirmed live: without this, a track's
# own "measuring…" text painted at its start position lands directly
# on top of its row's label.
_LABEL_COLUMN_PX = 74
# The four pickers are independent (TODO 9493c8d's own design decision
# -- nothing ties a "session" together), so nothing stops picking
# recordings from very different real-world times: one track's own
# start/end can then lie far outside the current span (e.g. a track
# still "measuring…" -- duration not known yet, or never resolved at
# all for an in-progress/corrupt file -- next to a transcript whose own
# span is only a few seconds). ms_to_x's unclamped math turns that into
# an astronomically large pixel coordinate; Qt's own int-based paint
# calls (drawLine/drawText) take a C `int` (32-bit) and raise
# OverflowError past roughly +/-2.1 billion -- confirmed live, a real
# crash, not a hypothetical. Clamp well inside that range: nothing
# real ever needs a pixel position anywhere near this far off-screen.
_SAFE_PX = 1_000_000.0


def _format_ms(ms: int) -> str:
    total_seconds = max(0, ms) // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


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
    """One row on the timeline. `end_ms` is `None` until known -- for a
    file-kind track that means the probing `QMediaPlayer` hasn't
    reported `durationChanged` yet; a transcript track's `end_ms` is
    known immediately (its last segment's own `end_ms`)."""

    kind: str
    entry: "recording_catalog.Entry"
    start_ms: int
    is_exact: bool
    end_ms: int | None = None
    segments: tuple = field(default_factory=tuple)  # transcript only, desk.transcript_pool.Segment, seq order


def segment_covering(segments: tuple, playhead_ms: int):
    """The transcript segment whose span contains `playhead_ms`,
    preferring a `Part`'s own finer span when present (per
    `desk.transcript_pool`'s own guidance for tight sync), falling back
    to the whole segment's span. `None` if nothing covers that point."""
    for segment in segments:
        if segment.parts:
            for part in segment.parts:
                if part.start_ms <= playhead_ms <= part.end_ms:
                    return segment
        elif segment.start_ms <= playhead_ms <= segment.end_ms:
            return segment
    return None


class _VideoSurface(QWidget):
    """Paints video frames itself via `QPainter`, instead of
    `QVideoWidget` -- see desk_widgets/video_player/widget.py's own
    `_VideoSurface` for why (confirmed: `QVideoWidget` shows no frame
    once embedded in the canvas's `QGraphicsProxyWidget`). Duplicated,
    not imported -- widget directories can't import each other's
    modules."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumHeight(120)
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


class _TimelineRuler(QWidget):
    """Custom-painted multi-track ruler: one fixed-order row per track
    kind present, a time axis, and a playhead line. Bespoke (no native
    control involved at all), so -- same posture as every other
    custom-painted control in this canvas (`painted_branches.py`,
    `PaintedComboBox`, `_VideoSurface` above) -- it draws and
    hit-tests itself with plain `QPainter`/widget-local coordinates
    rather than relying on anything that could desync under canvas
    zoom.

    `playhead_moved` is emitted with an absolute epoch-ms position on
    mouse press/drag; it does not update `self._playhead_ms` itself --
    the owning widget decides what a requested seek actually means
    (e.g. pausing playback first) and calls `set_playhead` back."""

    playhead_moved = pyqtSignal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(_RULER_ROW_PX * (len(TRACK_KINDS) + 1))
        self._tracks: dict[str, Track] = {}
        self._span_start_ms = 0
        self._span_end_ms = 0
        self._playhead_ms = 0

    def set_tracks(self, tracks: dict[str, Track]) -> None:
        self._tracks = tracks
        self._recompute_span()
        self.update()

    def set_playhead(self, ms: int) -> None:
        self._playhead_ms = ms
        self.update()

    def span(self) -> tuple[int, int]:
        return self._span_start_ms, self._span_end_ms

    def _recompute_span(self) -> None:
        starts = [t.start_ms for t in self._tracks.values()]
        ends = [t.end_ms for t in self._tracks.values() if t.end_ms is not None]
        if not starts or not ends:
            self._span_start_ms = self._span_end_ms = 0
            return
        self._span_start_ms = min(starts)
        self._span_end_ms = max(max(ends), self._span_start_ms + 1)

    def _axis_left(self) -> float:
        return _RULER_MARGIN_PX + _LABEL_COLUMN_PX

    def _usable_width(self) -> float:
        return max(1.0, self.width() - self._axis_left() - _RULER_MARGIN_PX)

    def ms_to_x(self, ms: int) -> float:
        span = max(1, self._span_end_ms - self._span_start_ms)
        x = self._axis_left() + self._usable_width() * (ms - self._span_start_ms) / span
        # See _SAFE_PX's own comment: every caller (ticks, bars,
        # "measuring…"/"~" text, the playhead) computes its pixel
        # position through here, so clamping at this one choke point
        # covers all of them rather than needing it re-applied at
        # each call site.
        return max(-_SAFE_PX, min(_SAFE_PX, x))

    def x_to_ms(self, x: float) -> int:
        span = max(1, self._span_end_ms - self._span_start_ms)
        frac = min(1.0, max(0.0, (x - self._axis_left()) / self._usable_width()))
        return int(self._span_start_ms + frac * span)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        if self._span_end_ms <= self._span_start_ms:
            painter.setPen(self.palette().text().color())
            painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "Pick a recording below to begin.")
            return
        # Time-axis ticks.
        painter.setPen(self.palette().mid().color())
        tick_count = 5
        for i in range(tick_count + 1):
            ms = self._span_start_ms + (self._span_end_ms - self._span_start_ms) * i // tick_count
            x = self.ms_to_x(ms)
            painter.drawLine(int(x), 0, int(x), self.height())
            painter.drawText(int(x) + 2, 12, _format_ms(ms - self._span_start_ms))
        # One row per present track, fixed order.
        row_top = _RULER_ROW_PX
        colors = {
            "screen": QColor(70, 130, 180),
            "camera": QColor(60, 160, 100),
            "audio": QColor(180, 140, 60),
            "transcript": QColor(150, 110, 180),
        }
        for kind in TRACK_KINDS:
            track = self._tracks.get(kind)
            label_rect = QRectF(_RULER_MARGIN_PX, row_top, _LABEL_COLUMN_PX - _RULER_MARGIN_PX, _RULER_ROW_PX)
            painter.setPen(self.palette().text().color())
            painter.drawText(label_rect, int(Qt.AlignmentFlag.AlignVCenter), TRACK_LABELS[kind])
            if track is not None:
                color = colors[kind]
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
                if not track.is_exact:
                    x0 = self.ms_to_x(track.start_ms)
                    painter.setPen(self.palette().text().color())
                    painter.drawText(int(x0) - 10, row_top + 10, "~")
            row_top += _RULER_ROW_PX
        # Playhead.
        x = self.ms_to_x(self._playhead_ms)
        painter.setPen(Qt.GlobalColor.red)
        painter.drawLine(int(x), 0, int(x), self.height())

    def _request_seek(self, pos) -> None:
        if self._span_end_ms <= self._span_start_ms:
            return
        self.playhead_moved.emit(self.x_to_ms(pos.x()))

    def mousePressEvent(self, event) -> None:
        self._request_seek(event.position())

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._request_seek(event.position())


class VideoTimelineWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._service: RecorderService | None = current_context.get_recorder_service()
        self._tracks: dict[str, Track] = {}
        self._players: dict[str, QMediaPlayer] = {}
        self._audio_outputs: dict[str, QAudioOutput] = {}
        self._playhead_ms = 0
        self._playing = False
        self._last_tick_monotonic = 0.0
        self._transcript_lines: list[tuple[object, int]] = []  # (Segment, block number)

        self._banner = QLabel()
        self._banner.setWordWrap(True)
        self._banner.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        self._pickers: dict[str, PaintedComboBox] = {}
        pickers_row = QHBoxLayout()
        for kind in TRACK_KINDS:
            label = QLabel(f"{TRACK_LABELS[kind]}:")
            label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            combo = PaintedComboBox()
            combo.currentIndexChanged.connect(lambda _index, k=kind: self._on_pick_changed(k))
            self._pickers[kind] = combo
            pickers_row.addWidget(label)
            pickers_row.addWidget(combo)
        refresh_button = QPushButton("Refresh")
        refresh_button.clicked.connect(self.refresh)
        pickers_row.addWidget(refresh_button)
        pickers_row.addStretch()

        self._ruler = _TimelineRuler()
        self._ruler.playhead_moved.connect(self._on_ruler_playhead_moved)

        self._screen_surface = _VideoSurface()
        self._camera_surface = _VideoSurface()
        self._audio_label = QLabel()
        self._audio_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._audio_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        previews = QHBoxLayout()
        previews.addWidget(self._screen_surface, 1)
        previews.addWidget(self._camera_surface, 1)

        self._transcript_view = QPlainTextEdit()
        self._transcript_view.setReadOnly(True)  # content, not a label: selectable so it can be copied
        self._transcript_view.setMaximumHeight(160)

        self._play_button = QPushButton("Play")
        self._play_button.setEnabled(False)
        self._play_button.clicked.connect(self._toggle_play)
        self._time_label = QLabel("0:00 / 0:00")
        self._time_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        transport = QHBoxLayout()
        transport.addWidget(self._play_button)
        transport.addWidget(self._time_label)
        transport.addStretch()

        layout = QVBoxLayout(self)
        layout.addWidget(self._banner)
        layout.addLayout(pickers_row)
        layout.addWidget(self._ruler)
        layout.addLayout(transport)
        layout.addLayout(previews, 1)
        layout.addWidget(self._audio_label)
        layout.addWidget(self._transcript_view)

        self._play_timer = QTimer(self)
        self._play_timer.setInterval(PLAY_TICK_MS)
        self._play_timer.timeout.connect(self._on_play_tick)

        # Capture resources, not self -- see desk_widgets/video_player/
        # widget.py's own teardown comment: stop every player and
        # disconnect every sink explicitly before Qt's own child-
        # teardown cascade reaches them, the same defensive posture
        # against a confirmed QMediaPlayer-close hang.
        players = self._players
        sinks = (self._screen_surface.sink, self._camera_surface.sink)
        play_timer = self._play_timer

        def _teardown() -> None:
            for sink in sinks:
                sink.videoFrameChanged.disconnect()
            for player in players.values():
                player.stop()
            play_timer.stop()

        self.destroyed.connect(_teardown)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self.refresh)
        self._refresh_timer.start(REFRESH_INTERVAL_MS)

        self.refresh()

    # -- picking ---------------------------------------------------------

    def refresh(self) -> None:
        if self._service is None:
            self._banner.setText("The recorder service is not available in this Desk.")
            return
        self._banner.setText("")
        entries = recording_catalog.scan(self._service)
        for kind in TRACK_KINDS:
            combo = self._pickers[kind]
            previous = combo.currentData() if combo.count() else None
            combo.clear()
            combo.addItem("(none)", None)
            restore_index = 0
            for entry in (e for e in entries if e.kind == kind):
                when = format_time_iso(entry.timestamp_ms)[:19].replace("T", " ")
                combo.addItem(f"{entry.name}  ({when})", entry)
                if previous is not None and entry.name == previous.name and entry.session == previous.session:
                    restore_index = combo.count() - 1
            combo.setCurrentIndex(restore_index)
        if not entries:
            self._banner.setText("No recordings yet — use the Recorder widget to make one.")

    def _on_pick_changed(self, kind: str) -> None:
        entry = self._pickers[kind].currentData()
        self._teardown_track(kind)
        if entry is None:
            self._relayout()
            return
        if kind == "transcript":
            self._load_transcript_track(entry)
        else:
            self._load_file_track(kind, entry)
        self._relayout()

    def _teardown_track(self, kind: str) -> None:
        self._tracks.pop(kind, None)
        player = self._players.pop(kind, None)
        if player is not None:
            # Re-picking the same kind swaps in a brand-new QMediaPlayer
            # (see _load_file_track) -- deleteLater the old one rather
            # than just dropping our own dict reference, since it's
            # still parented to (owned by) this widget and would
            # otherwise sit alive as an orphaned child until the whole
            # widget is torn down.
            player.stop()
            player.deleteLater()
        audio_output = self._audio_outputs.pop(kind, None)
        if audio_output is not None:
            audio_output.deleteLater()
        if kind == "screen":
            self._screen_surface.clear()
        elif kind == "camera":
            self._camera_surface.clear()
        elif kind == "transcript":
            self._transcript_lines = []
            self._transcript_view.setPlainText("")

    def _load_file_track(self, kind: str, entry) -> None:
        start_ms, is_exact = effective_start_ms(entry)
        self._tracks[kind] = Track(kind=kind, entry=entry, start_ms=start_ms, is_exact=is_exact)
        player = QMediaPlayer(self)
        audio_output = QAudioOutput(self)
        player.setAudioOutput(audio_output)
        if kind == "screen":
            player.setVideoSink(self._screen_surface.sink)
        elif kind == "camera":
            player.setVideoSink(self._camera_surface.sink)
        player.durationChanged.connect(lambda duration_ms, k=kind: self._on_duration_known(k, duration_ms))
        player.errorOccurred.connect(lambda error, message, k=kind: self._on_player_error(k, error, message))
        player.setSource(QUrl.fromLocalFile(str(entry.path)))
        self._players[kind] = player
        self._audio_outputs[kind] = audio_output

    def _load_transcript_track(self, entry) -> None:
        if self._service is None:
            return
        try:
            pool = self._service.pool_dir()
        except RecorderError:
            return
        segments = transcript_pool.read_collapsed(pool, entry.session)
        if not segments:
            self._tracks["transcript"] = Track(
                kind="transcript", entry=entry, start_ms=entry.timestamp_ms, is_exact=False, end_ms=entry.timestamp_ms
            )
        else:
            start_ms = min(s.start_ms for s in segments)
            end_ms = max(s.end_ms for s in segments)
            self._tracks["transcript"] = Track(
                kind="transcript", entry=entry, start_ms=start_ms, is_exact=True, end_ms=end_ms, segments=tuple(segments)
            )
        lines = []
        self._transcript_lines = []
        for segment in segments:
            block_number = len(lines)
            lines.append(f"[{format_time_iso(segment.start_ms)[11:19]}]{'' if segment.final else '~'} {segment.text}")
            self._transcript_lines.append((segment, block_number))
        self._transcript_view.setPlainText("\n".join(lines) if lines else "(empty transcript)")

    def _on_duration_known(self, kind: str, duration_ms: int) -> None:
        track = self._tracks.get(kind)
        if track is None or duration_ms <= 0:
            return
        track.end_ms = track.start_ms + duration_ms
        self._relayout()

    def _on_player_error(self, kind: str, error, message: str) -> None:
        if error != QMediaPlayer.Error.NoError:
            logger.error("Video Timeline playback error for %s: %s", kind, message)
            self._banner.setText(f"{TRACK_LABELS[kind]} playback error: {message}")

    # -- layout / transport -----------------------------------------------

    def _relayout(self) -> None:
        self._ruler.set_tracks(self._tracks)
        span_start, span_end = self._ruler.span()
        self._screen_surface.setVisible("screen" in self._tracks)
        self._camera_surface.setVisible("camera" in self._tracks)
        self._audio_label.setVisible("audio" in self._tracks)
        if "audio" in self._tracks:
            self._audio_label.setText(f"Audio: {self._tracks['audio'].entry.name}")
        any_track = bool(self._tracks)
        self._play_button.setEnabled(any_track and span_end > span_start)
        if span_end <= span_start:
            self._playhead_ms = 0
            self._time_label.setText("0:00 / 0:00")
            return
        self._playhead_ms = min(max(self._playhead_ms, span_start), span_end)
        self._ruler.set_playhead(self._playhead_ms)
        self._seek_to(self._playhead_ms)

    def _on_ruler_playhead_moved(self, ms: int) -> None:
        if self._playing:
            self._toggle_play()
        self._playhead_ms = ms
        self._ruler.set_playhead(ms)
        self._seek_to(ms)

    def _seek_to(self, playhead_ms: int) -> None:
        for kind in FILE_KINDS:
            track = self._tracks.get(kind)
            player = self._players.get(kind)
            if track is None or player is None:
                continue
            covered = track.end_ms is not None and track.start_ms <= playhead_ms <= track.end_ms
            surface = self._screen_surface if kind == "screen" else (self._camera_surface if kind == "camera" else None)
            if covered:
                player.setPosition(max(0, min(track.end_ms - track.start_ms, playhead_ms - track.start_ms)))
            else:
                player.pause()
                if surface is not None:
                    surface.clear()
        self._highlight_transcript(playhead_ms)
        span_start, span_end = self._ruler.span()
        self._time_label.setText(f"{_format_ms(playhead_ms - span_start)} / {_format_ms(span_end - span_start)}")

    def _highlight_transcript(self, playhead_ms: int) -> None:
        track = self._tracks.get("transcript")
        if track is None:
            return
        current = segment_covering(track.segments, playhead_ms)
        selection = None
        for segment, block_number in self._transcript_lines:
            if segment is current:
                cursor = QTextCursor(self._transcript_view.document().findBlockByNumber(block_number))
                cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
                fmt = QTextCharFormat()
                fmt.setBackground(self.palette().highlight())
                selection = QTextEdit.ExtraSelection()
                selection.cursor = cursor
                selection.format = fmt
                self._transcript_view.setTextCursor(cursor)
                self._transcript_view.ensureCursorVisible()
                break
        self._transcript_view.setExtraSelections([selection] if selection is not None else [])

    def _toggle_play(self) -> None:
        if self._playing:
            self._playing = False
            self._play_timer.stop()
            for player in self._players.values():
                player.pause()
            self._play_button.setText("Play")
            return
        span_start, span_end = self._ruler.span()
        if span_end <= span_start:
            return
        if self._playhead_ms >= span_end:
            self._playhead_ms = span_start
            self._seek_to(self._playhead_ms)
            self._ruler.set_playhead(self._playhead_ms)
        for kind in FILE_KINDS:
            track = self._tracks.get(kind)
            player = self._players.get(kind)
            if track is None or player is None:
                continue
            if track.end_ms is not None and track.start_ms <= self._playhead_ms <= track.end_ms:
                player.play()
        self._playing = True
        self._last_tick_monotonic = time.monotonic()
        self._play_timer.start()
        self._play_button.setText("Pause")

    def _on_play_tick(self) -> None:
        now = time.monotonic()
        elapsed_ms = int((now - self._last_tick_monotonic) * 1000)
        self._last_tick_monotonic = now
        span_start, span_end = self._ruler.span()
        self._playhead_ms = min(span_end, self._playhead_ms + elapsed_ms)
        self._ruler.set_playhead(self._playhead_ms)
        self._highlight_transcript(self._playhead_ms)
        self._time_label.setText(f"{_format_ms(self._playhead_ms - span_start)} / {_format_ms(span_end - span_start)}")
        if self._playhead_ms >= span_end:
            self._toggle_play()

    # -- widget-local storage: remember the four picks, same shape
    # desk_widgets/recordings/widget.py already persists for its one
    # current selection, so a reload restores the same view (not
    # `playhead_ms` -- starting paused at the beginning of the span is
    # simpler and avoids a stale mid-seek state after the underlying
    # files may have changed).
    def get_widget_local_storage(self) -> dict:
        picks = {}
        for kind in TRACK_KINDS:
            entry = self._pickers[kind].currentData()
            if entry is not None:
                picks[kind] = {"name": entry.name, "session": entry.session}
        return {"picks": picks} if picks else {}

    def set_widget_local_storage(self, data: dict) -> None:
        picks = data.get("picks") or {}
        for kind, target in picks.items():
            combo = self._pickers.get(kind)
            if combo is None:
                continue
            for index in range(combo.count()):
                entry = combo.itemData(index)
                if entry is not None and entry.name == target.get("name") and entry.session == target.get("session"):
                    combo.setCurrentIndex(index)
                    break


def build() -> QWidget:
    return VideoTimelineWidget()
