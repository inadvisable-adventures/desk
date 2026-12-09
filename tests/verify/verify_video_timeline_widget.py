"""The Video Timeline widget (desk_widgets/video_timeline/, TODO `ffe443b`,
revising TODO `9493c8d`): an overview of *every* recording on one
zoomable/pannable timeline, no preview/playback. No real DeskRecorder.app
and no real video decoding needed -- a QMediaPlayer pointed at a
non-decodable placeholder file never fires durationChanged for real, so
this exercises the alignment/caching/zoom/pan/query math directly, the
same way verify_recordings_widget.py accepts not exercising real
playback."""
import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import desk.shell.window  # noqa: E402,F401  (must precede QApplication)

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QUrl  # noqa: E402
from PyQt6.QtGui import QImage, QPainter, QPixmap, QWheelEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

import PyQt6.QtWidgets as qtw  # noqa: E402

from desk import audio_waveform, media_metadata, recording_catalog, transcript_pool, video_sessions, video_thumbnail  # noqa: E402
from desk.recorder_service import RecorderService  # noqa: E402
from desk.shell import current_context  # noqa: E402
from desk.widget_logs import format_time_iso  # noqa: E402

spec = importlib.util.spec_from_file_location("video_timeline_widget", REPO_ROOT / "desk_widgets/video_timeline/widget.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

# Never spawn a real thumbnail-capture subprocess from this test file
# (TODO `dd10108`): every screen/camera fixture here is a garbage-bytes
# placeholder, not a real video, and _paint_thumbnails triggers a real
# capture the first time ANY such bar is painted wide enough --
# confirmed to happen incidentally throughout this file's many other
# paintEvent() calls, not just the dedicated thumbnail tests below. A
# real subprocess spawned that way can keep running past the widget
# that requested it and crash later trying to touch an
# already-destroyed _TimelineRuler. _start_thumbnail_job's own real
# behavior is exercised directly/synthetically below instead (via
# _on_thumbnail_process_finished), so patching it out here at the class
# level (covers every module.build() call in this file) loses no
# coverage -- it just releases the queue slot it would have held.
module.VideoTimelineWidget._start_thumbnail_job = lambda self, key, track: self._media_queue.release()

passed = failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


def _touch_media(path: Path, offset_s: float, with_sidecar: bool) -> int:
    path.write_bytes(b"not a real media file")
    t = time.time() + offset_s
    os.utime(path, (t, t))
    exact_ms = int(t * 1000)
    if with_sidecar:
        Path(f"{path}.frame0_ms").write_text(str(exact_ms))
    return exact_ms


def _release(ruler, x: float) -> None:
    """Simulates a plain click (no drag) at ruler-local x, bypassing the
    real mousePressEvent (which needs a live view already fit) by
    setting the press state directly -- same shape every other painted
    -control verify script here uses to drive interaction headlessly."""
    ruler._press_pos = QPointF(x, 10)
    ruler._press_view = ruler.view()
    ruler._dragging = False

    class _FakeRelease:
        def button(self):
            return Qt.MouseButton.LeftButton

        def position(self):
            return QPointF(x, 10)

        def accept(self):
            pass

    ruler.mouseReleaseEvent(_FakeRelease())


def _detail_cell(w, kind: str, col: int) -> str:
    """Text of `w._detail_table`'s cell for `kind`'s fixed row (columns:
    0=Kind, 1=Details, 2=Start, 3=Duration) -- TODO `a28aa17`'s
    replacement for the old free-text readout."""
    row = module.TRACK_KINDS.index(kind)
    item = w._detail_table.item(row, col)
    return item.text() if item is not None else ""


def _select_detail_row(w, kind: str) -> None:
    row = module.TRACK_KINDS.index(kind)
    w._detail_table.setCurrentCell(row, 0)


def _wheel(ruler, x: float, steps: int) -> None:
    ev = QWheelEvent(
        QPointF(x, 10), QPointF(x, 10), QPoint(0, 0), QPoint(0, 120 * steps),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
    )
    ruler.wheelEvent(ev)


# --- no service at all ---
current_context.set_recorder_service(None)
w = module.build()
check("without a service the widget says so", "not available" in w._banner.text())
w._ruler.resize(960, 200)
w.grab()  # must not raise with an empty/invalid view
check("the ruler shows a placeholder with no data", w._ruler.view() == (0, 0))
w.close()

with tempfile.TemporaryDirectory() as tmp:
    desk_dir = Path(tmp)
    service = RecorderService(launcher=lambda *a: None, app_locator=lambda: None)
    service.configure(lambda: desk_dir, None)
    current_context.set_recorder_service(service)

    recordings_dir = service.recordings_dir()
    now = time.time()
    screen1 = recordings_dir / "screen-20261120-100000.mp4"
    exact_screen1_start = _touch_media(screen1, offset_s=-300, with_sidecar=True)
    screen2 = recordings_dir / "screen-20261121-100000.mp4"
    exact_screen2_start = _touch_media(screen2, offset_s=-200, with_sidecar=True)
    camera1 = recordings_dir / "camera-20261120-100000.mp4"
    approx_camera_mtime_ms = int((time.time() - 150) * 1000)
    _touch_media(camera1, offset_s=-150, with_sidecar=False)

    pool = service.pool_dir()
    seg_start = exact_screen1_start + 5_000
    transcript_pool.append_segment(
        pool, transcript_pool.Segment(session="rec-1", seq=0, start_ms=seg_start, end_ms=seg_start + 2_000, text="hello", final=True)
    )

    w = module.build()
    check("every screen recording was found, not just one", len(w._tracks["screen"]) == 2)
    check("the camera recording was found", len(w._tracks["camera"]) == 1)
    check("the transcript session was found", len(w._tracks["transcript"]) == 1)
    check("no audio recordings exist yet", len(w._tracks["audio"]) == 0)

    # -- effective_start_ms: sidecar vs. mtime fallback (unchanged logic) --
    screen1_track = next(t for t in w._tracks["screen"] if t.entry.name == screen1.name)
    camera1_track = w._tracks["camera"][0]
    check("a sidecar's start time is used verbatim", screen1_track.start_ms == exact_screen1_start)
    check("a sidecar-backed track is marked exact", screen1_track.is_exact is True)
    check("a missing sidecar falls back to file mtime", abs(camera1_track.start_ms - approx_camera_mtime_ms) <= 1000)
    check("a mtime-fallback track is marked approximate", camera1_track.is_exact is False)

    # -- auto-fit: the view must widen as async durations resolve, not
    # just reflect whatever was known at construction time (a real bug
    # found live: the very first fit happens before any file-kind
    # track's QMediaPlayer has reported durationChanged, so naively
    # fitting only once would under-size the view forever). --
    view_before_durations = w._ruler.view()
    check(
        "before durations resolve, the view is already non-empty (transcript is exact immediately)",
        view_before_durations[1] > view_before_durations[0],
    )
    for key, track in list(w._cache.items()):
        if key[0] in module.FILE_KINDS and track.end_ms is None:
            w._on_duration_known(key, track, 30_000)
    data_start, data_end = w._ruler.data_extent()
    check("every file-kind track now has a resolved end", all(t.end_ms is not None for lst in w._tracks.values() for t in lst))
    check("auto-fit widened the view to match the now-larger data extent", w._ruler.view() == (data_start, data_end))

    w._ruler.resize(960, 200)
    # paintEvent called directly, not via grab(): confirmed grab() on
    # the composite widget doesn't reliably reach a laid-out child's
    # own paintEvent in this offscreen setup (see the crash-safety
    # repro's own comment, further down, for the full story) -- would
    # silently make this check pass even if painting were actually
    # broken.
    from PyQt6.QtGui import QPaintEvent as _QPaintEvent
    from PyQt6.QtCore import QRect as _QRect

    w._ruler.paintEvent(_QPaintEvent(_QRect(0, 0, w._ruler.width(), w._ruler.height())))
    check("painting with multiple tracks per row doesn't raise", True)

    # -- zoom: centered on the cursor, clamped both directions --
    mid_x = (82 + 960 - 8) / 2  # roughly the ruler's own horizontal center
    cursor_ms_before = w._ruler.x_to_ms(mid_x)
    before_span = w._ruler.view()[1] - w._ruler.view()[0]
    _wheel(w._ruler, mid_x, steps=1)
    after_view = w._ruler.view()
    after_span = after_view[1] - after_view[0]
    check("zooming in shrinks the view span", after_span < before_span)
    check("the auto-fit flag turns off once the user zooms", w._ruler._auto_fit is False)
    cursor_ms_after = w._ruler.x_to_ms(mid_x)
    check("the ms under the cursor stays put across a zoom", abs(cursor_ms_after - cursor_ms_before) < 2000)
    for _ in range(40):
        _wheel(w._ruler, mid_x, steps=1)
    check("zooming in repeatedly is clamped to a minimum span", w._ruler.view()[1] - w._ruler.view()[0] >= module._MIN_VIEW_SPAN_MS)
    for _ in range(60):
        _wheel(w._ruler, mid_x, steps=-1)
    full_span = data_end - data_start
    check(
        "zooming out repeatedly is clamped to a few multiples of the full data extent",
        w._ruler.view()[1] - w._ruler.view()[0] <= full_span * module._MAX_VIEW_SPAN_MULTIPLIER + 1,
    )

    # -- fit-all resets the view and re-enables auto-fit --
    w._on_fit_clicked()
    check("Fit All restores the full data extent", w._ruler.view() == (data_start, data_end))
    check("Fit All re-enables auto-fit", w._ruler._auto_fit is True)

    # -- pan: drag beyond the threshold shifts the view and does not
    # trigger a query; a plain click (no drag) does the opposite --
    before_pan = w._ruler.view()

    class _FakePress:
        def button(self):
            return Qt.MouseButton.LeftButton

        def position(self):
            return QPointF(500, 10)

        def accept(self):
            pass

    w._ruler.mousePressEvent(_FakePress())

    class _FakeMove:
        def __init__(self, x):
            self._x = x

        def position(self):
            return QPointF(self._x, 10)

        def accept(self):
            pass

    w._ruler.mouseMoveEvent(_FakeMove(500 + module._DRAG_THRESHOLD_PX + 20))
    check("dragging past the threshold pans the view", w._ruler.view() != before_pan)
    check("a pan doesn't set a query point", w._query_ms is None)

    class _FakeReleaseAfterDrag:
        def button(self):
            return Qt.MouseButton.LeftButton

        def position(self):
            return QPointF(500 + module._DRAG_THRESHOLD_PX + 20, 10)

        def accept(self):
            pass

    w._ruler.mouseReleaseEvent(_FakeReleaseAfterDrag())
    check("releasing after a drag still doesn't set a query point", w._query_ms is None)

    # -- click (no drag) sets a query point and the signal carries the
    # real value through intact (regression: pyqtSignal(int) silently
    # wraps an epoch-ms value past the 32-bit C int range; pyqtSignal
    # (object) is required -- see LEARNINGS.md) --
    w._on_fit_clicked()  # back to the full, known extent for a clean query test
    received = []
    w._ruler.query_requested.connect(lambda ms: received.append(ms))
    query_x = w._ruler.ms_to_x(seg_start + 1_000)
    expected_ms = w._ruler.x_to_ms(query_x)  # computed independently of the signal path itself
    _release(w._ruler, query_x)
    check("a plain click sets a query point", w._query_ms is not None)
    check(
        "the emitted value matches the independently-computed ms exactly (no 32-bit wraparound)",
        received and received[0] == expected_ms,
    )
    # TODO 67fb7cd: the Details column names the file (session) and the
    # active phrase's own time, not the phrase's text -- the full text
    # moved to the embedded viewer (checked below via set_transcript).
    expected_phrase_start_text = format_time_iso(seg_start)[11:19]
    check(
        "the detail table's Details column is name@time, not the phrase text",
        _detail_cell(w, "transcript", 1) == f"rec-1@{expected_phrase_start_text}",
    )

    transcript_calls = []
    w._viewer.set_transcript = lambda segments, ms, label: transcript_calls.append((segments, ms, label))
    _select_detail_row(w, "transcript")
    transcript_track = w._tracks["transcript"][0]
    check(
        "selecting a transcript row with a covering phrase shows the whole transcript at the query ms",
        transcript_calls == [(transcript_track.segments, w._query_ms, f"rec-1@{expected_phrase_start_text}")],
    )
    del w._viewer.set_transcript  # restore the real method for what follows

    query_x2 = w._ruler.ms_to_x(exact_screen1_start + 100)
    _release(w._ruler, query_x2)
    check("the detail table names the covering screen recording", _detail_cell(w, "screen", 1) == screen1.name)
    check("a kind with nothing covering the point says so", _detail_cell(w, "audio", 1) == "(none)")

    # -- widget-local storage persists the view window, not any pick --
    view_to_persist = w._ruler.view()
    storage = w.get_widget_local_storage()
    check("storage holds the current view window", storage == {"view_start_ms": view_to_persist[0], "view_end_ms": view_to_persist[1]})
    w2 = module.build()
    w2.set_widget_local_storage(storage)
    check("a fresh widget restores the persisted view", w2._ruler.view() == view_to_persist)
    check("restoring a view turns off auto-fit", w2._ruler._auto_fit is False)

    # -- refresh() caches: an unchanged recording keeps the same Track
    # object (and doesn't spawn a second duration-probing player) --
    track_before = w._tracks["screen"][0]
    players_before = len(w._duration_players)
    w.refresh()
    check("an unchanged entry keeps its cached Track identity", w._tracks["screen"][0] is track_before or any(t is track_before for t in w._tracks["screen"]))
    check("refreshing unchanged entries doesn't spawn new duration probes", len(w._duration_players) == players_before)

    # -- a deleted recording drops out of the cache and its tracks --
    screen2.unlink()
    Path(f"{screen2}.frame0_ms").unlink(missing_ok=True)
    w.refresh()
    check("a deleted recording's track is gone", not any(t.entry.name == screen2.name for t in w._tracks["screen"]))
    check("...and its cache entry is gone too", not any(k[1] == screen2.name for k in w._cache))

    # -- TODO 73bf5ee: nice tick intervals move with pan/zoom --------------
    check("a short view picks a short interval", module._nice_tick_interval_ms(90_000) in module._TICK_INTERVALS_MS)
    check(
        "the chosen interval keeps the tick count within the target",
        90_000 / module._nice_tick_interval_ms(90_000) <= module._TICK_TARGET_MAX_COUNT,
    )
    check(
        "a longer view picks a longer (or equal) interval than a shorter one",
        module._nice_tick_interval_ms(3 * 86_400_000) >= module._nice_tick_interval_ms(90_000),
    )
    check(
        "an extremely long view falls back to the ladder's longest interval",
        module._nice_tick_interval_ms(10_000 * 86_400_000) == module._TICK_INTERVALS_MS[-1],
    )

    # -- TODO 73bf5ee: tool modes (Pan vs. Box Zoom) ------------------------
    check("Pan is the default tool mode", w._ruler._tool_mode == module.TOOL_PAN)
    w._on_fit_clicked()
    pan_view = w._ruler.view()
    w._on_tool_mode_clicked(module.TOOL_BOX_ZOOM)
    check("switching tool mode updates the ruler", w._ruler._tool_mode == module.TOOL_BOX_ZOOM)
    check("switching tool mode updates the toolbar buttons", w._box_zoom_button.isChecked() and not w._pan_button.isChecked())

    # A plain click (no drag) still queries, in Box Zoom mode exactly
    # like Pan mode -- only a real drag's meaning differs.
    w._query_ms = None
    query_x = w._ruler.ms_to_x((pan_view[0] + pan_view[1]) // 2)
    _release(w._ruler, query_x)
    check("a plain click still queries in Box Zoom mode", w._query_ms is not None)
    check("a plain click doesn't change the view in Box Zoom mode", w._ruler.view() == pan_view)

    # A real drag draws (and never persists) a selection, then zooms to
    # it on release.
    box_x0 = w._ruler.ms_to_x(pan_view[0] + (pan_view[1] - pan_view[0]) // 4)
    box_x1 = w._ruler.ms_to_x(pan_view[0] + 3 * (pan_view[1] - pan_view[0]) // 4)
    expected_start, expected_end = sorted((w._ruler.x_to_ms(box_x0), w._ruler.x_to_ms(box_x1)))

    class _FakePressAt:
        def __init__(self, x):
            self._x = x

        def button(self):
            return Qt.MouseButton.LeftButton

        def position(self):
            return QPointF(self._x, 10)

        def accept(self):
            pass

    w._ruler.mousePressEvent(_FakePressAt(box_x0))
    w._ruler.mouseMoveEvent(_FakeMove(box_x1))
    check("a box-zoom drag draws a selection (not yet applied)", w._ruler._box_current_x == box_x1)
    check("the view hasn't changed yet, mid-drag", w._ruler.view() == pan_view)

    class _FakeReleaseAt:
        def __init__(self, x):
            self._x = x

        def button(self):
            return Qt.MouseButton.LeftButton

        def position(self):
            return QPointF(self._x, 10)

        def accept(self):
            pass

    w._ruler.mouseReleaseEvent(_FakeReleaseAt(box_x1))
    check("releasing a box-zoom drag sets the view to the selection", abs(w._ruler.view()[0] - expected_start) <= 1 and abs(w._ruler.view()[1] - expected_end) <= 1)
    check("the selection box itself isn't kept after release", w._ruler._box_current_x is None)
    check("box-zoom also turns off auto-fit", w._ruler._auto_fit is False)

    w._on_tool_mode_clicked(module.TOOL_PAN)  # restore for anything after this

    # -- TODO 73bf5ee: the "~" marker is explained in the UI, not just a symbol --
    check("the always-present legend explains the ~ marker", "approximate" in w._legend.text().lower())
    w._on_fit_clicked()

    # -- TODO a28aa17: selecting a detail-table row plays it in the
    # embedded viewer, replacing the old clickable-file-link hand-off
    # to a separate video_player instance -----------------------------
    w._on_fit_clicked()
    w._query_ms = None
    screen_query_x = w._ruler.ms_to_x(screen1_track.start_ms + 100)
    _release(w._ruler, screen_query_x)
    check("a matched file-kind recording's name appears in the Details column", _detail_cell(w, "screen", 1) == screen1.name)

    set_file_calls = []
    w._viewer.set_file = lambda path, label, kind, position_ms=0: set_file_calls.append((path, label, kind))
    _select_detail_row(w, "screen")
    check(
        "selecting the screen row loads its file into the embedded viewer",
        set_file_calls == [(screen1, screen1.name, "screen")],
    )

    clear_calls = []
    w._viewer.clear = lambda message="": clear_calls.append(message)
    _select_detail_row(w, "transcript")
    check("selecting a transcript row (no file) clears the viewer with a message instead", len(clear_calls) == 1 and clear_calls[0])
    clear_calls.clear()
    _select_detail_row(w, "audio")  # nothing active for audio at this query point
    check("selecting a (none) row also clears the viewer with a message", len(clear_calls) == 1 and clear_calls[0])

    # -- selection survives a routine refresh()/table rebuild: the user
    # shouldn't lose their place mid-playback just because the table
    # repopulates every 10s --
    set_file_calls.clear()
    _select_detail_row(w, "screen")
    check("re-selecting the screen row loads it again", set_file_calls == [(screen1, screen1.name, "screen")])
    set_file_calls.clear()
    row_before_refresh = w._detail_table.currentRow()
    w.refresh()
    check("the same row stays selected across a refresh() table rebuild", w._detail_table.currentRow() == row_before_refresh)
    check("a routine rebuild doesn't reload the still-selected file", set_file_calls == [])

    # -- TODO 5c6110a: two-way timeline/viewer position sync ----------------
    # Moving the timeline within the SAME recording's own span reseeks the
    # viewer in place (no reload) -- the user's own "if the currently
    # selected media file is the same file as the new timeline position,
    # there should not be any change" (meaning: no *reload*; the position
    # still moves).
    seek_calls = []
    w._viewer.seek_to = lambda ms: seek_calls.append(ms)
    set_file_calls.clear()
    nearby_ms = screen1_track.start_ms + 200  # still within screen1's own span
    w._on_query(nearby_ms)
    check(
        "moving the timeline within the same recording's span reseeks, not reloads",
        set_file_calls == [] and seek_calls == [nearby_ms - screen1_track.start_ms],
    )
    check("the viewer's tracked Track is unchanged", w._viewer_track is screen1_track)

    # Moving the timeline to a point covered by a genuinely different
    # recording reloads it. screen2 itself gets unlink()ed further down
    # in this script (its own "deleted recording" test), so this needs
    # its own fresh fixture -- screen3, a non-overlapping ~170s-later span.
    screen3 = recordings_dir / "screen-20261122-100000.mp4"
    exact_screen3_start = _touch_media(screen3, offset_s=-100, with_sidecar=True)
    w.refresh()
    screen3_key = ("screen", screen3.name, None)
    w._on_duration_known(screen3_key, w._cache[screen3_key], 30_000)  # resolves end_ms, same as the other fixtures above

    seek_calls.clear()
    set_file_calls.clear()
    screen3_query_ms = exact_screen3_start + 100
    w._on_query(screen3_query_ms)
    check(
        "moving the timeline to a different recording's own span reloads it",
        set_file_calls == [(screen3, screen3.name, "screen")],
    )
    screen3_track = next(t for t in w._tracks["screen"] if t.entry.name == screen3.name)
    check("the viewer's tracked Track switched to the new one", w._viewer_track is screen3_track)

    # -- TODO `27cd3ad`: the viewer's own load jumps the queue, ahead of
    # already-pending background work (duration probing/thumbnailing) --
    w._viewer_track = None  # force the next call below to take the full-load path
    # Every viewer-load job submitted earlier in this test went through
    # a *mocked* set_file() (set_file_calls), which never emits the real
    # load_finished signal that would otherwise release its own queue
    # slot -- those slots are still "active" from this queue's own point
    # of view. Reset to a clean, known baseline before testing the
    # queue's own ordering behavior directly.
    w._media_queue._active = 0
    w._media_queue._pending = []
    for i in range(w._media_queue._max_concurrent):
        w._media_queue.submit(lambda i=i: None)  # fills every real slot with inert background filler jobs
    check("the queue is now fully busy", w._media_queue._active == w._media_queue._max_concurrent)
    filler_pending_calls = []
    w._media_queue.submit(lambda: filler_pending_calls.append(1))  # queued behind, default (non-priority) order
    check("a plain background job queues behind, not started", filler_pending_calls == [] and len(w._media_queue._pending) == 1)
    set_file_calls.clear()
    priority_row = module.DetailRow("screen", screen3.name, "", "", path=screen3, track=screen3_track)
    w._load_row_into_viewer(priority_row, screen3_query_ms, reseek_only=False)
    check(
        "the viewer's own load is queued too -- every real slot is still busy",
        set_file_calls == [] and len(w._media_queue._pending) == 2,
    )
    w._media_queue.release()
    check(
        "releasing a slot starts the viewer's own load first, ahead of the earlier-queued background job",
        set_file_calls == [(screen3, screen3.name, "screen")] and filler_pending_calls == [],
    )
    for _ in range(5):  # drains every remaining filler/viewer job back to idle
        w._media_queue.release()
    check("the queue is idle again afterward", w._media_queue._active == 0 and w._media_queue._pending == [])

    # "Sync Timeline": the opposite direction -- the viewer's own current
    # position moves the timeline (the track's own start plus the
    # viewer-reported local position).
    w._viewer.current_position_ms = lambda: 12_345
    w._on_viewer_sync_requested()
    check(
        "Sync Timeline moves the timeline to the track's start plus the viewer's own position",
        w._query_ms == screen3_track.start_ms + 12_345,
    )

    # A transcript row has no single position to sync the timeline *from*.
    seek_calls.clear()
    w._viewer_track = w._tracks["transcript"][0]
    w._on_viewer_sync_requested()
    check("Sync Timeline is a no-op for a transcript row", w._query_ms == screen3_track.start_ms + 12_345)
    w._viewer_track = screen3_track  # restore

    # Clicking a transcript word/phrase moves the timeline too -- wired
    # directly to _on_query, same as a ruler click or Sync Timeline.
    w._viewer.playhead_time_requested.emit(seg_start + 1_500)
    check("clicking a transcript word/phrase moves the timeline to its own time", w._query_ms == seg_start + 1_500)

    # Camera's track is mtime-approximate (no sidecar) -- its Start
    # column should carry the "~" marker the legend explains.
    w._query_ms = None
    camera_query_x = w._ruler.ms_to_x(camera1_track.start_ms + 100)
    _release(w._ruler, camera_query_x)
    check("an approximate track's Start column carries the ~ marker", _detail_cell(w, "camera", 2).startswith("~"))

    # -- TODO 73bf5ee: static bar previews, by type -------------------------
    # Audio waveform: a real small WAV with known silence/tone content.
    audio_path = recordings_dir / "audio-20261120-100000.wav"
    with wave.open(str(audio_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16_000)
        handle.writeframes(struct.pack("<8000h", *([16000, -16000] * 4000)))
    peaks = module._compute_waveform_peaks(audio_path, bucket_count=50)
    check("a real WAV produces waveform peaks", peaks is not None and len(peaks) > 0)
    check("peaks are normalized to 0..1", peaks is not None and all(0.0 <= p.value <= 1.0 for p in peaks))
    check("a non-existent file's waveform is None, not an exception", module._compute_waveform_peaks(recordings_dir / "nope.wav", 10) is None)
    bogus = recordings_dir / "bogus.wav"
    bogus.write_bytes(b"not actually a wav file")
    check("a malformed WAV's waveform is None, not an exception", module._compute_waveform_peaks(bogus, 10) is None)

    # -- TODO 67fb7cd: the embedded detail viewer's own audio waveform +
    # live playhead dragging, same as desk_widgets/recordings/widget.py --
    viewer = module._DetailMediaViewer()
    viewer.set_file(audio_path, audio_path.name, "audio")
    check("selecting an audio file shows the waveform page", viewer._media_stack.currentIndex() == 1)
    check("waveform peaks were computed for a real WAV", bool(viewer._waveform_view._peaks))
    viewer.set_file(screen1, screen1.name, "screen")
    check("selecting a video file shows the video-surface page", viewer._media_stack.currentIndex() == 0)
    viewer.clear()
    check("clearing resets back to the video-surface page", viewer._media_stack.currentIndex() == 0)

    # -- TODO 5c6110a: Sync Timeline button + seek_to/current_position_ms --
    viewer.set_file(audio_path, audio_path.name, "audio")
    check("a loaded file enables the Sync Timeline button", viewer._sync_button.isEnabled())
    check("current_position_ms reflects the player's own position", viewer.current_position_ms() == viewer._player.position())
    viewer.seek_to(5_000)
    check("seek_to doesn't raise", True)
    sync_calls = []
    viewer.sync_requested.connect(lambda: sync_calls.append(1))
    viewer._sync_button.click()
    check("clicking Sync Timeline emits sync_requested", sync_calls == [1])

    # TODO 67fb7cd/5c6110a: a transcript row has no file -- the viewer
    # shows the *whole* session's text instead, highlighted at
    # word/phrase granularity (parts, falling back to the whole segment
    # when a segment has none -- same rule segment_covering applies).
    seg_a = transcript_pool.Segment(session="s", seq=0, start_ms=0, end_ms=1_000, text="first phrase", final=True)
    part_b1 = transcript_pool.Part(text="second", start_ms=1_000, end_ms=1_400)
    part_b2 = transcript_pool.Part(text="phrase", start_ms=1_400, end_ms=2_000)
    seg_b = transcript_pool.Segment(
        session="s", seq=1, start_ms=1_000, end_ms=2_000, text="second phrase", final=True, parts=(part_b1, part_b2)
    )
    viewer.set_transcript((seg_a, seg_b), 1_500, "s@00:00:01")  # 1_500ms -> inside part_b2 ("phrase")
    check("selecting a transcript row shows the transcript page", viewer._media_stack.currentIndex() == 2)
    check("a transcript disables the Sync Timeline button (no single position to sync from)", not viewer._sync_button.isEnabled())
    check("the viewer's label is the name@time passed in", viewer._name_label.text() == "s@00:00:01")
    check("playback controls are disabled for a transcript (nothing to play)", not viewer._play_button.isEnabled() and not viewer._slider.isEnabled())
    full_text = viewer._transcript_view.toPlainText()
    check("the full transcript (both phrases) is shown, not just the queried one", "first phrase" in full_text and "second phrase" in full_text)
    check("exactly one token is highlighted", len(viewer._transcript_view.extraSelections()) == 1)
    highlighted_text = viewer._transcript_view.extraSelections()[0].cursor.selectedText()
    check(
        "word-level data (parts) highlights just the covering word, not the whole phrase",
        highlighted_text == "phrase",
    )

    # Moving the highlight without rebuilding the text (a timeline move
    # within the same already-loaded transcript).
    tokens_before = viewer._tokens
    playhead_calls = []
    viewer.playhead_time_requested.connect(lambda ms: playhead_calls.append(ms))
    viewer.highlight_at(200)  # within seg_a, which has no parts -- falls back to the whole segment
    check("highlight_at doesn't rebuild the token list", viewer._tokens is tokens_before)
    check(
        "highlighting a point with no parts falls back to the whole segment",
        viewer._transcript_view.extraSelections()[0].cursor.selectedText() == "first phrase",
    )
    check("highlight_at alone doesn't move the timeline", playhead_calls == [])

    # Clicking a word selects it and reports its own absolute start time
    # -- "clicking on a word... should select it and move the viewer
    # playhead to it", per the user's own request.
    first_token = viewer._tokens[0]
    viewer._on_transcript_clicked(first_token.char_start)
    check("clicking a word highlights it", viewer._transcript_view.extraSelections()[0].cursor.selectedText() == "first phrase")
    check("clicking a word reports its own absolute start time", playhead_calls == [first_token.start_ms])
    viewer._on_transcript_clicked(10_000)  # past the end of the text
    check("clicking past the end of the text is a safe no-op, not an exception", True)

    viewer.clear()
    check("clearing drops the highlight", viewer._transcript_view.extraSelections() == [])
    check("clearing resets to the video-surface page even from the transcript page", viewer._media_stack.currentIndex() == 0)
    check("clearing disables the Sync Timeline button", not viewer._sync_button.isEnabled())

    check("the slider's live-drag signal is wired up", viewer._slider.receivers(viewer._slider.seek_requested) > 0)
    check(
        "the waveform's own drag-to-seek signal is wired up",
        viewer._waveform_view.receivers(viewer._waveform_view.seek_requested) > 0,
    )

    wview = module._WaveformView()
    wview.resize(200, 60)
    check("with no duration set, position math degenerates to 0", wview._ms_at_x(50) == 0)
    wview.set_duration(10_000)
    check("with no peaks known, the view's left edge maps to position 0 (plain linear fallback)", wview._ms_at_x(0) == 0)
    check("...the right edge to the full duration", wview._ms_at_x(200) == 10_000)
    check("...and the midpoint to half the duration", wview._ms_at_x(100) == 5_000)

    # TODO 5b2daf2: once real peaks are known, a click snaps to the
    # clicked bucket's own recorded offset_ms, not a linear
    # interpolation -- "clicking on/near a peak... doesn't always
    # result in syncing to that point", per the user's own report.
    # Two buckets over a 10s span, each peaking somewhere other than
    # its own nominal bucket-index position.
    wview.set_peaks([audio_waveform.Peak(0.5, 1234), audio_waveform.Peak(0.9, 8765)])
    check("clicking in the first bucket's pixel column snaps to its own real peak offset, not a linear guess", wview._ms_at_x(40) == 1234)
    check("clicking in the second bucket's pixel column snaps to its own real peak offset", wview._ms_at_x(150) == 8765)

    # -- TODO `5b2daf2`: _PaintedSeekBar, replacing the native QSlider --
    class _FakeSeekBarPress:
        def button(self):
            return Qt.MouseButton.LeftButton

        def position(self):
            return QPointF(50, 9)

        def accept(self):
            pass

    class _FakeSeekBarMove:
        def __init__(self, x):
            self._x = x

        def position(self):
            return QPointF(self._x, 9)

    class _FakeSeekBarRelease:
        def button(self):
            return Qt.MouseButton.LeftButton

    seek_bar = module._PaintedSeekBar()
    seek_bar.resize(200, 18)
    check("a fresh seek bar starts disabled", not seek_bar.isEnabled())
    seek_bar_calls = []
    seek_bar.seek_requested.connect(lambda ms: seek_bar_calls.append(("seek", ms)))
    seek_bar.drag_started.connect(lambda: seek_bar_calls.append(("started",)))
    seek_bar.drag_released.connect(lambda: seek_bar_calls.append(("released",)))
    seek_bar.mousePressEvent(_FakeSeekBarPress())
    check("pressing while disabled does nothing", seek_bar_calls == [])
    seek_bar.setEnabled(True)
    seek_bar.set_duration(10_000)
    seek_bar.mousePressEvent(_FakeSeekBarPress())
    check("pressing while enabled starts a drag and seeks to the press position", seek_bar_calls == [("started",), ("seek", round(50 / 200 * 10_000))])
    seek_bar_calls.clear()
    seek_bar.mouseMoveEvent(_FakeSeekBarMove(150))
    check("moving while dragging seeks live", seek_bar_calls == [("seek", round(150 / 200 * 10_000))])
    seek_bar_calls.clear()
    seek_bar.mouseReleaseEvent(_FakeSeekBarRelease())
    check("releasing ends the drag", seek_bar_calls == [("released",)])
    seek_bar_calls.clear()
    seek_bar.mouseMoveEvent(_FakeSeekBarMove(180))
    check("moving after release (no longer dragging) does nothing", seek_bar_calls == [])

    # Waveform painting caches its result on the Track, not recomputed
    # every paint.
    pix = QPixmap(400, module._RULER_ROW_PX)
    painter = QPainter(pix)
    audio_track = module.Track(kind="audio", entry=recording_catalog.Entry("audio", audio_path.name, 0, audio_path, None), start_ms=0, is_exact=True, end_ms=1000)
    wide_bar = QRectF(0, 0, 400, module._RULER_ROW_PX)
    w._ruler._paint_waveform(painter, wide_bar, audio_track)
    check("painting a wide-enough audio bar computes the waveform", audio_track.waveform_computed is True and audio_track.waveform)
    cached_waveform = audio_track.waveform
    w._ruler._paint_waveform(painter, wide_bar, audio_track)
    check("a second paint reuses the cached waveform, not a new list", audio_track.waveform is cached_waveform)
    narrow_track = module.Track(kind="audio", entry=audio_track.entry, start_ms=0, is_exact=True, end_ms=1000)
    narrow_bar = QRectF(0, 0, 10, module._RULER_ROW_PX)
    w._ruler._paint_waveform(painter, narrow_bar, narrow_track)
    check("a too-narrow audio bar skips computing a waveform at all", narrow_track.waveform_computed is False)
    painter.end()

    # Transcript truncated words: no crash, width-gated.
    pix2 = QPixmap(400, module._RULER_ROW_PX)
    painter2 = QPainter(pix2)
    w._ruler._paint_transcript_words(painter2, QRectF(0, 0, 300, module._RULER_ROW_PX), "a long sentence that should be elided to fit the available bar width")
    w._ruler._paint_transcript_words(painter2, QRectF(0, 0, 10, module._RULER_ROW_PX), "too narrow for any text at all")
    painter2.end()
    check("painting transcript words at both a wide and a narrow bar doesn't raise", True)

    # -- TODO `dd10108`: _MediaJobQueue, the generic throttle shared by
    # probing/thumbnailing/the viewer's own file opens --------------------
    queue_calls = []
    jq = module._MediaJobQueue(2)
    for i in range(5):
        jq.submit(lambda i=i: queue_calls.append(("start", i)))
    check("only max_concurrent jobs start immediately", queue_calls == [("start", 0), ("start", 1)])
    check("the rest wait", len(jq._pending) == 3)
    jq.release()
    check("releasing a slot starts the next pending job", queue_calls[-1] == ("start", 2))
    for _ in range(4):  # drains every slot still held by jobs 1/2/3/4 (job 0's own slot was freed above)
        jq.release()
    check("every job eventually starts", queue_calls == [("start", i) for i in range(5)])
    check("no pending jobs are left", jq._pending == [])
    check("every slot is eventually freed", jq._active == 0)
    jq.release()
    check("releasing with nothing active doesn't go negative or raise", jq._active == 0)

    # -- TODO `27cd3ad`: submit(..., priority=True) jumps the pending list --
    jq2 = module._MediaJobQueue(1)  # a single slot keeps every job but the first pending
    priority_calls = []
    jq2.submit(lambda: priority_calls.append("background-0"))
    jq2.submit(lambda: priority_calls.append("background-1"))
    jq2.submit(lambda: priority_calls.append("background-2"))
    check("background jobs beyond the single slot wait their turn", len(jq2._pending) == 2)
    jq2.submit(lambda: priority_calls.append("viewer"), priority=True)
    check("a priority job jumps to the front of the pending list", priority_calls == ["background-0"] and len(jq2._pending) == 3)
    jq2.release()  # frees background-0's slot -- the priority job should start next, not background-1
    check("the priority job starts before any background job still waiting", priority_calls == ["background-0", "viewer"])
    jq2.release()
    jq2.release()
    jq2.release()
    check(
        "the background jobs still all eventually run, just after the priority one",
        priority_calls == ["background-0", "viewer", "background-1", "background-2"],
    )

    # -- desk.video_thumbnail.build_argv (pure, no subprocess) --------------
    argv = video_thumbnail.build_argv("/usr/bin/python3", "/some/video.mp4", "/some/out", "thumb", [100, 2500, 4800])
    check(
        "build_argv shapes the child process's own argv",
        argv == ["/usr/bin/python3", video_thumbnail.__file__, "/some/video.mp4", "/some/out", "thumb", "100", "2500", "4800"],
    )

    # -- desk.media_metadata.store_thumbnail/thumbnail_path (TODO `dd10108`'s
    # own "cache thumbnails next to the metadata file" ask) ----------------
    thumb_media = recordings_dir / "thumbnail-cache-target.mp4"
    thumb_media.write_bytes(b"not a real video")
    stored_path = media_metadata.store_thumbnail(thumb_media, f"{thumb_media.name}.first.thumb.png", b"PNGDATA")
    check("store_thumbnail writes adjacent to the media file", stored_path == thumb_media.with_name(f"{thumb_media.name}.first.thumb.png"))
    check("thumbnail_path resolves it back", media_metadata.thumbnail_path(thumb_media, f"{thumb_media.name}.first.thumb.png") == stored_path)
    check("a never-written thumbnail name resolves to None", media_metadata.thumbnail_path(thumb_media, "nope.png") is None)

    # -- _on_thumbnail_process_finished: synthetic subprocess output (no real
    # decoding -- same "exercise the coordination logic, not real media"
    # posture every other test in this file already takes) -----------------
    thumb_video = recordings_dir / "thumbjob.mp4"
    thumb_video.write_bytes(b"not a real video")
    thumb_entry = recording_catalog.Entry("screen", thumb_video.name, 0, thumb_video, None)
    thumb_track = module.Track(kind="screen", entry=thumb_entry, start_ms=0, is_exact=True, end_ms=5_000)
    thumb_key = module._entry_key(thumb_entry)
    out_dir = tempfile.mkdtemp(prefix="verify-thumb-")
    red = QImage(4, 4, QImage.Format.Format_RGB32)
    red.fill(0xFF0000)
    red.save(os.path.join(out_dir, "thumb.0.png"), "PNG")  # "first" captured
    # (index 1, "last", times out in this synthetic run -- no file written)
    red.save(os.path.join(out_dir, "thumb.2.png"), "PNG")  # "middle" captured
    class _FakeProcess:
        def deleteLater(self):
            pass

    sentinel_process = _FakeProcess()
    w._thumbnail_processes[thumb_key] = sentinel_process
    active_before = w._media_queue._active
    w._media_queue._active += 1  # simulate this job having consumed a real slot
    w._on_thumbnail_process_finished(thumb_key, thumb_track, out_dir, ["first", "last", "middle"], sentinel_process)
    check("captured labels are stored on the track, a timed-out one is just absent", set(thumb_track.thumbnails) == {"first", "middle"})
    check("thumbnails are scaled to the ruler row height", all(img.height() == module._RULER_ROW_PX for img in thumb_track.thumbnails.values()))
    check("the queue slot was released", w._media_queue._active == active_before)
    check("the process entry was cleaned up", thumb_key not in w._thumbnail_processes)
    check("the subprocess's own temp out_dir was removed", not Path(out_dir).exists())
    stored_tag = media_metadata.get_tag(thumb_video, "video")
    check(
        "the metadata tag now references the captured thumbnails by filename",
        isinstance(stored_tag, dict) and set(stored_tag.get("thumbnails", {})) == {"first", "middle"},
    )

    # Calling finished again for the same (already-handled) key is a no-op,
    # same "already torn down" guard the old duration-probe code already had.
    w._on_thumbnail_process_finished(thumb_key, thumb_track, out_dir, ["first", "last", "middle"], sentinel_process)
    check("a second finish for the same key is a no-op (no double-release)", w._media_queue._active == active_before)

    # A fresh Track for the same (now-cached) file loads from the metadata
    # tag directly -- no subprocess, no queue slot consumed.
    thumb_track2 = module.Track(kind="screen", entry=thumb_entry, start_ms=0, is_exact=True, end_ms=5_000)
    pending_before = len(w._media_queue._pending)
    w._on_thumbnail_requested(thumb_track2)
    check(
        "a cache hit loads thumbnails directly, without touching the queue",
        set(thumb_track2.thumbnails) == {"first", "middle"} and len(w._media_queue._pending) == pending_before,
    )

    # -- ruler layout: which labels show, and in what order, as a bar
    # widens (TODO `dd10108`'s own "first ... plus optional last ...
    # plus optional middle" priority) --------------------------------------
    layout_track = module.Track(kind="screen", entry=thumb_entry, start_ms=0, is_exact=True, end_ms=5_000)
    layout_track.thumbnails = {"first": red, "middle": red, "last": red}
    # Already "requested" -- this is testing layout only; without this,
    # painting a wide-enough bar below would re-trigger a request that
    # (since thumb_entry's own path now has cached thumbnails from the
    # _on_thumbnail_process_finished test above) overwrites thumbnails
    # with that 2-label cached set, losing "last" and breaking this
    # section's own 3-label assumptions.
    layout_track.thumbnails_requested = True
    pix3 = QPixmap(400, module._RULER_ROW_PX)
    painter3 = QPainter(pix3)
    drawn = []
    real_draw_image = painter3.drawImage

    def _spy_draw_image(rect, image, *a, **kw):
        drawn.append(rect.x())
        return real_draw_image(rect, image, *a, **kw)

    painter3.drawImage = _spy_draw_image
    too_narrow = QRectF(0, 0, module._PREVIEW_MIN_WIDTH_PX - 5, module._RULER_ROW_PX)
    drawn.clear()
    w._ruler._paint_thumbnails(painter3, too_narrow, layout_track)
    check("a bar too narrow for even one thumbnail draws none", drawn == [])
    one_fits = QRectF(0, 0, module._PREVIEW_MIN_WIDTH_PX + 5, module._RULER_ROW_PX)
    drawn.clear()
    w._ruler._paint_thumbnails(painter3, one_fits, layout_track)
    check("only enough room for one draws just the first frame", len(drawn) == 1)
    two_fit = QRectF(0, 0, module._PREVIEW_MIN_WIDTH_PX * 2 + 5, module._RULER_ROW_PX)
    drawn.clear()
    w._ruler._paint_thumbnails(painter3, two_fit, layout_track)
    check("room for two draws first and last, not middle (priority order)", len(drawn) == 2)
    three_fit = QRectF(0, 0, module._PREVIEW_MIN_WIDTH_PX * 3 + 5, module._RULER_ROW_PX)
    drawn.clear()
    w._ruler._paint_thumbnails(painter3, three_fit, layout_track)
    check(
        "room for all three draws first, middle, last left-to-right in chronological order",
        len(drawn) == 3 and drawn == sorted(drawn),
    )
    painter3.end()

    no_thumbs_track = module.Track(kind="screen", entry=thumb_entry, start_ms=0, is_exact=True, end_ms=5_000)
    pix4 = QPixmap(400, module._RULER_ROW_PX)
    painter4 = QPainter(pix4)
    w._ruler._paint_thumbnails(painter4, three_fit, no_thumbs_track)
    check("painting a never-requested track's thumbnails requests them and marks it tried", no_thumbs_track.thumbnails_requested is True)
    painter4.end()

    w.close()
    w2.close()

# -- TODO 9a5c105: sessions -------------------------------------------------
with tempfile.TemporaryDirectory() as tmp_sessions:
    desk_dir3 = Path(tmp_sessions)
    service3 = RecorderService(launcher=lambda *a: None, app_locator=lambda: None)
    service3.configure(lambda: desk_dir3, None)
    current_context.set_recorder_service(service3)

    recordings_dir3 = service3.recordings_dir()
    now3 = time.time()
    old_screen = recordings_dir3 / "screen-20261101-100000.mp4"
    old_start = _touch_media(old_screen, offset_s=-7 * 86_400, with_sidecar=True)  # a week ago
    recent_screen = recordings_dir3 / "screen-20261123-100000.mp4"
    recent_start = _touch_media(recent_screen, offset_s=-60, with_sidecar=True)  # a minute ago

    w3 = module.build()
    check("the session picker starts with only (All recordings)", w3._session_picker.count() == 1)
    check("no session is active by default", w3._active_session_id is None)
    check("session-management buttons start disabled", not w3._update_bounds_button.isEnabled())

    # -- creating a session captures the current view --
    w3._ruler.set_view(old_start - 1_000, old_start + 2_000)
    original_get_text = qtw.QInputDialog.getText
    qtw.QInputDialog.getText = staticmethod(lambda *a, **k: ("Old Recording", True))
    try:
        w3._on_new_session_clicked()
    finally:
        qtw.QInputDialog.getText = original_get_text
    check("a new session appears in the picker", w3._session_picker.count() == 2)
    check("the new session is selected", w3._active_session_id is not None)
    on_disk = video_sessions.load_sessions(desk_dir3)
    check("the new session is persisted to disk", len(on_disk) == 1 and on_disk[0].name == "Old Recording")
    check("session-management buttons are enabled once one is active", w3._update_bounds_button.isEnabled())

    # -- the single-session view filters to overlapping tracks only --
    check("only the old recording is shown while that session is active", len(w3._tracks["screen"]) == 1 and w3._tracks["screen"][0].entry.name == old_screen.name)

    # -- an empty-overlap session says so, rather than looking just like "no recordings at all" --
    empty_session = video_sessions.Session(id=video_sessions.new_session_id(), name="Empty", start_ms=old_start - 100_000, end_ms=old_start - 90_000)
    video_sessions.save_sessions(desk_dir3, video_sessions.load_sessions(desk_dir3) + [empty_session])
    w3._active_session_id = empty_session.id
    w3.refresh()
    check("a session with no overlapping recordings says so", "Empty" in w3._banner.text())

    # -- update bounds re-captures the current view onto the active session --
    w3._ruler.set_view(recent_start - 1_000, recent_start + 2_000)
    w3._on_update_bounds_clicked()
    updated_on_disk = {s.id: s for s in video_sessions.load_sessions(desk_dir3)}
    check("updating bounds changes the active session's own extent", updated_on_disk[empty_session.id].start_ms == recent_start - 1_000)
    check("the view now overlaps the recent recording", len(w3._tracks["screen"]) == 1 and w3._tracks["screen"][0].entry.name == recent_screen.name)

    # -- rename --
    qtw.QInputDialog.getText = staticmethod(lambda *a, **k: ("Renamed Session", True))
    try:
        w3._on_rename_session_clicked()
    finally:
        qtw.QInputDialog.getText = original_get_text
    check("renaming updates the session's name on disk", any(s.name == "Renamed Session" for s in video_sessions.load_sessions(desk_dir3)))

    # -- picking "(All recordings)" clears the filter and re-fits --
    w3._session_picker.setCurrentIndex(0)
    check("picking All clears the active session", w3._active_session_id is None)
    check("picking All shows every recording again", len(w3._tracks["screen"]) == 2)

    # -- delete: the popup-opener service gates it, not a bare QMessageBox --
    w3._active_session_id = empty_session.id
    w3.refresh()
    current_context.set_popup_opener(None)
    check("deleting with no popup service registered is a safe no-op", w3._confirm("t", "m") is False)
    sessions_before_cancel = video_sessions.load_sessions(desk_dir3)
    current_context.set_popup_opener(lambda title, message, buttons, default: "Cancel")
    w3._on_delete_session_clicked()
    check("cancelling the delete confirmation keeps the session", video_sessions.load_sessions(desk_dir3) == sessions_before_cancel)
    current_context.set_popup_opener(lambda title, message, buttons, default: "Delete")
    w3._on_delete_session_clicked()
    check("confirming the delete removes the session from disk", not any(s.id == empty_session.id for s in video_sessions.load_sessions(desk_dir3)))
    check("deleting the active session falls back to (All recordings)", w3._active_session_id is None)
    current_context.set_popup_opener(None)

    # -- a session that vanishes from under this instance (deleted by
    # another) falls back cleanly on the next refresh, not an error --
    remaining = video_sessions.load_sessions(desk_dir3)
    w3._active_session_id = remaining[0].id
    w3.refresh()
    check("sanity: the session is active before it vanishes", w3._active_session_id == remaining[0].id)
    video_sessions.save_sessions(desk_dir3, [])
    w3.refresh()
    check("a session deleted from under this instance falls back to (All recordings)", w3._active_session_id is None)
    check("...and the picker reflects that too", w3._session_picker.currentData() is None)

    # -- widget-local storage persists the active session alongside the view --
    video_sessions.save_sessions(desk_dir3, [empty_session])
    w3._active_session_id = empty_session.id
    w3._ruler.set_view(empty_session.start_ms, empty_session.end_ms)
    storage3 = w3.get_widget_local_storage()
    check("storage includes the active session id", storage3.get("active_session_id") == empty_session.id)
    w4 = module.build()
    w4.set_widget_local_storage(storage3)
    check("a fresh widget restores the active session", w4._active_session_id == empty_session.id)
    check("...and the picker reflects it", w4._session_picker.currentData() == empty_session.id)

    w3.close()
    w4.close()

# -- crash safety, carried over from 9493c8d's own live-found bug: a
# recording whose duration never resolves (e.g. in-progress, no moov
# atom yet) sitting far outside another, tiny-span recording's time
# must never crash the process. Showing *everything* at once (this
# revision's whole point) makes this the normal case, not a
# constructed edge case -- even more reason to keep this check. Run in
# a SEPARATE PROCESS: confirmed (TODO 9493c8d) that the pre-fix
# OverflowError isn't just a catchable Python exception -- once
# paintEvent raises partway through issuing QPainter commands, the
# C++ painting state is left inconsistent and the process later
# aborts (SIGABRT) regardless of any Python-level try/except.
with tempfile.TemporaryDirectory() as tmp2:
    desk_dir2 = Path(tmp2)
    service2 = RecorderService(launcher=lambda *a: None, app_locator=lambda: None)
    service2.configure(lambda: desk_dir2, None)

    recordings_dir2 = service2.recordings_dir()
    now_path = recordings_dir2 / "screen-20261123-170000.mp4"
    _touch_media(now_path, offset_s=0, with_sidecar=True)  # "now", duration never probed below

    pool2 = service2.pool_dir()
    old_start_ms = int((time.time() - 60 * 86_400) * 1000)  # 60 days ago
    transcript_pool.append_segment(
        pool2,
        transcript_pool.Segment(session="rec-old", seq=0, start_ms=old_start_ms, end_ms=old_start_ms + 500, text="hi", final=True),
    )

    repro_script = f"""
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, {str(REPO_ROOT / "src")!r})
import desk.shell.window
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QPaintEvent
from PyQt6.QtCore import QRect
app = QApplication(sys.argv)
from desk.recorder_service import RecorderService
from desk.shell import current_context
import importlib.util
spec = importlib.util.spec_from_file_location("video_timeline_widget", {str(REPO_ROOT / "desk_widgets/video_timeline/widget.py")!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
service = RecorderService(launcher=lambda *a: None, app_locator=lambda: None)
service.configure(lambda: __import__("pathlib").Path({str(desk_dir2)!r}), None)
current_context.set_recorder_service(service)
w = module.build()
assert w._ruler.data_extent()[1] - w._ruler.data_extent()[0] < 10_000, "repro precondition: span should be tiny"
assert len(w._tracks["screen"]) == 1 and w._tracks["screen"][0].end_ms is None, "repro precondition: screen track should still be measuring"
assert w._tracks["screen"][0].start_ms - w._ruler.data_extent()[1] > 1_000_000_000, "repro precondition: start should be far outside the span"
w._ruler.resize(960, 200)
# Call paintEvent directly, with no .show()/processEvents() first:
# confirmed directly, twice over, that both of the more "realistic"
# -looking alternatives are false negatives in this offscreen setup --
# grab() on the *composite* widget doesn't reliably reach a laid-out
# child's own paintEvent at all (layout can resize the ruler out from
# under a manual .resize() before grab()'s internal render() pass),
# and show()+processEvents() before a manual paintEvent() call leaves
# the widget unable to get an active QPainter at all ("Paint device
# returned engine == 0"), which silently no-ops every painter call
# before the risky one is ever reached -- the *opposite* of what
# would have been reasonable to assume (that showing the widget first
# makes the repro more faithful, not less). A bare, never-shown
# widget's own paintEvent, called directly, is what actually,
# reliably exercises the same code path a real on-screen repaint
# would -- confirmed to both crash on the pre-fix code and not crash
# on the fix, repeatably.
w._ruler.paintEvent(QPaintEvent(QRect(0, 0, w._ruler.width(), w._ruler.height())))
print("REPRO_SURVIVED")
"""
    result = subprocess.run([sys.executable, "-c", repro_script], capture_output=True, text=True, timeout=30)
    check(
        "the far-apart repro's own preconditions held (tiny span, wildly-out-of-span, still-measuring track)",
        "AssertionError" not in result.stderr,
    )
    check(
        "showing every recording at once, including a far-apart one, no longer crashes the process",
        result.returncode == 0 and "REPRO_SURVIVED" in result.stdout,
    )

# -- Many recordings must not open many QMediaPlayers at once (opening ~30
# at once deadlocked Desk on load, inside AVFoundation's AVAsset.metadata).
with tempfile.TemporaryDirectory() as d:
    w = module.build()
    class _E:
        def __init__(self, i):
            self.name = f"x{i}.wav"; self.path = Path(d) / self.name; self.kind = "audio"; self.timestamp_ms = 1000; self.session = None
    for i in range(40):
        w._build_file_track(_E(i), ("audio", f"x{i}.wav", None))
    check("probe players are capped at _MAX_CONCURRENT_PROBES", len(w._duration_players) <= module._MAX_CONCURRENT_PROBES)
    check("the rest wait in the shared media-job queue", len(w._media_queue._pending) >= 40 - module._MAX_CONCURRENT_PROBES)
    first = next(iter(w._duration_players))
    w._on_duration_known(first, w._cache.get(first) or module.Track(kind="audio", entry=_E(0), start_ms=0, is_exact=False), 1000)
    check("a finished probe frees a slot for a queued one", len(w._duration_players) == module._MAX_CONCURRENT_PROBES and first not in w._duration_players)

print()
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
