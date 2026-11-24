"""The Video Timeline widget (desk_widgets/video_timeline/, TODO 9493c8d):
read-only alignment of a recording's screen/camera/audio/transcript on
one shared time axis. No real DeskRecorder.app and no real video
decoding needed -- a QMediaPlayer pointed at a non-decodable placeholder
file never fires durationChanged for real, so this exercises the
alignment math (frame0_ms sidecar resolution, ruler layout/hit-testing,
playhead seek/highlight, widget-local storage) by driving the duration
-known and playhead-seek paths directly, the same way
verify_recordings_widget.py accepts not exercising real playback."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import desk.shell.window  # noqa: E402,F401  (must precede QApplication)

from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from desk import recording_catalog, transcript_pool  # noqa: E402
from desk.recorder_service import RecorderService  # noqa: E402
from desk.shell import current_context  # noqa: E402
from desk.shell.qt_controls import PaintedComboBox  # noqa: E402

spec = importlib.util.spec_from_file_location("video_timeline_widget", REPO_ROOT / "desk_widgets/video_timeline/widget.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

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


# --- no service at all ---
current_context.set_recorder_service(None)
w = module.build()
check("without a service the widget says so", "not available" in w._banner.text())
check("every picker is a PaintedComboBox, not a raw QComboBox", all(isinstance(c, PaintedComboBox) for c in w._pickers.values()))
check("play is disabled with nothing picked", not w._play_button.isEnabled())
w.close()

with tempfile.TemporaryDirectory() as tmp:
    desk_dir = Path(tmp)
    service = RecorderService(launcher=lambda *a: None, app_locator=lambda: None)
    service.configure(lambda: desk_dir, None)
    current_context.set_recorder_service(service)

    recordings_dir = service.recordings_dir()
    screen_path = recordings_dir / "screen-20261120-100000.mp4"
    exact_screen_start = _touch_media(screen_path, offset_s=-100, with_sidecar=True)
    camera_path = recordings_dir / "camera-20261120-100001.mp4"
    approx_camera_mtime_ms = int((time.time() - 90) * 1000)
    _touch_media(camera_path, offset_s=-90, with_sidecar=False)

    pool = service.pool_dir()
    seg1_start = exact_screen_start + 5_000
    seg2_start = exact_screen_start + 15_000
    transcript_pool.append_segment(
        pool,
        transcript_pool.Segment(session="rec-1", seq=0, start_ms=seg1_start, end_ms=seg1_start + 2_000, text="hello", final=True),
    )
    transcript_pool.append_segment(
        pool,
        transcript_pool.Segment(
            session="rec-1", seq=1, start_ms=seg2_start, end_ms=seg2_start + 2_000, text="world", final=False
        ),
    )

    w = module.build()
    check("the screen picker found the screen entry", w._pickers["screen"].count() == 2)  # "(none)" + 1
    check("the transcript picker found the transcript session", w._pickers["transcript"].count() == 2)

    # -- effective_start_ms: sidecar vs. mtime fallback --
    screen_entry = next(e for e in recording_catalog.scan(service) if e.kind == "screen")
    camera_entry = next(e for e in recording_catalog.scan(service) if e.kind == "camera")
    screen_start, screen_exact = module.effective_start_ms(screen_entry)
    camera_start, camera_exact = module.effective_start_ms(camera_entry)
    check("a sidecar's start time is used verbatim", screen_start == exact_screen_start)
    check("a sidecar-backed track is marked exact", screen_exact is True)
    check("a missing sidecar falls back to file mtime", abs(camera_start - approx_camera_mtime_ms) <= 1000)
    check("a mtime-fallback track is marked approximate", camera_exact is False)

    # -- picking a screen entry builds its track --
    w._pickers["screen"].setCurrentIndex(1)
    app.processEvents()
    track = w._tracks["screen"]
    check("picking an entry builds a Track with the right start", track.start_ms == exact_screen_start)
    check("a track's end is unknown until duration is known", track.end_ms is None)
    check("play stays disabled while end_ms is unknown", not w._play_button.isEnabled())

    # Found live (a real placed instance against an actual in-progress
    # DeskRecorder session): a track whose own start is near the left
    # edge of the span -- true of whichever track happens to define
    # span_start, "measuring…" or not -- painted its own "measuring…"/
    # "~" text directly on top of that row's fixed label, since both
    # started at x=0. Regression check: the time axis itself (where
    # ms_to_x places anything) must never start to the left of the
    # reserved label column.
    w._ruler.resize(1000, 200)  # a width _recompute_span/paintEvent alone wouldn't otherwise need
    check(
        "the time axis starts clear of the fixed label column (no label/measuring-text overlap)",
        w._ruler.ms_to_x(w._ruler.span()[0]) >= module._LABEL_COLUMN_PX,
    )

    w._on_duration_known("screen", 30_000)
    check("durationChanged resolves end_ms = start + duration", w._tracks["screen"].end_ms == exact_screen_start + 30_000)
    check("play becomes enabled once a track has a known span", w._play_button.isEnabled())
    span_start, span_end = w._ruler.span()
    check("the ruler's span matches the one known track", (span_start, span_end) == (exact_screen_start, exact_screen_start + 30_000))

    # -- picking the transcript track extends the span and is exact immediately --
    w._pickers["transcript"].setCurrentIndex(1)
    app.processEvents()
    transcript_track = w._tracks["transcript"]
    check("a transcript track's start is its earliest segment, not a file mtime", transcript_track.start_ms == seg1_start)
    check("a transcript track's end is its latest segment", transcript_track.end_ms == seg2_start + 2_000)
    check("a transcript track is exact with no sidecar involved", transcript_track.is_exact is True)
    check("segment_covering finds the segment containing a point", module.segment_covering(transcript_track.segments, seg1_start + 500) is not None)
    check("segment_covering finds nothing between segments", module.segment_covering(transcript_track.segments, seg1_start + 3_000) is None)

    # -- ruler hit-testing round-trips --
    w._ruler.resize(1000, 200)
    mid_ms = seg1_start + 500
    x = w._ruler.ms_to_x(mid_ms)
    check("ms_to_x/x_to_ms round-trip within a pixel", abs(w._ruler.x_to_ms(x) - mid_ms) <= 2)

    # -- seeking moves the playhead, highlights the covering segment --
    w._on_ruler_playhead_moved(mid_ms)
    check("seeking sets the playhead", w._playhead_ms == mid_ms)
    check("seeking inside a segment highlights it", len(w._transcript_view.extraSelections()) == 1)
    w._on_ruler_playhead_moved(seg1_start + 3_000)
    check("seeking between segments clears the highlight", len(w._transcript_view.extraSelections()) == 0)

    # -- a track not covering the current playhead is paused, not errored --
    far_past = exact_screen_start - 10_000
    w._playhead_ms = far_past  # bypass the ruler's own clamping to probe _seek_to directly
    w._seek_to(far_past)
    check("seeking outside a file track's span doesn't raise", True)

    # -- widget-local storage round-trips the picks, not the playhead --
    storage = w.get_widget_local_storage()
    check("storage remembers both picks", set(storage.get("picks", {})) == {"screen", "transcript"})
    w2 = module.build()
    w2.set_widget_local_storage(storage)
    app.processEvents()
    check("a fresh widget restores the screen pick", w2._pickers["screen"].currentData() is not None and w2._pickers["screen"].currentData().name == screen_entry.name)
    check("a fresh widget restores the transcript pick", w2._pickers["transcript"].currentData() is not None and w2._pickers["transcript"].currentData().session == "rec-1")
    w2_span_start, _w2_span_end = w2._ruler.span()
    check(
        "a fresh widget starts paused at the beginning of its span, not the old seek position",
        w2._playhead_ms == w2_span_start,
    )

    # -- de-picking a track removes it cleanly --
    w._pickers["screen"].setCurrentIndex(0)  # "(none)"
    app.processEvents()
    check("de-picking a track removes it", "screen" not in w._tracks)
    check("de-picking a track stops its player", "screen" not in w._players)

    w.close()
    w2.close()

# -- a real crash, reported live: two picked tracks from very different
# real-world times (the four pickers are independent -- nothing stops
# this) can put a still-"measuring…" track's own start astronomically
# far outside the current (tiny) span, which used to overflow Qt's
# 32-bit drawLine/drawText int arguments (OverflowError) once the
# resulting pixel coordinate passed roughly +/-2.1 billion.
#
# Run in a SEPARATE PROCESS, not inline: confirmed directly that the
# pre-fix code doesn't just raise a catchable Python OverflowError --
# once PyQt's paintEvent override raises partway through issuing
# QPainter commands, the C++ painting state is left inconsistent and
# the whole process later aborts (SIGABRT), regardless of whether
# Python code here wraps the call in a try/except. A subprocess crash
# is reported as a nonzero/negative return code, not an exception this
# process could catch -- which also means this is the only way to keep
# the regression from taking the rest of this script's own checks down
# with it.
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
w._pickers["screen"].setCurrentIndex(1)
app.processEvents()
w._pickers["transcript"].setCurrentIndex(1)
app.processEvents()
assert w._ruler.span()[1] - w._ruler.span()[0] < 10_000, "repro precondition: span should be tiny"
assert w._tracks["screen"].start_ms - w._ruler.span()[1] > 1_000_000_000, "repro precondition: start should be far outside the span"
w._ruler.resize(960, 200)
w.grab()  # forces a real paintEvent, not just a scheduled update()
w._ruler.set_playhead(w._tracks["screen"].start_ms)  # the user's exact crash site
w.grab()
print("REPRO_SURVIVED")
"""
    result = subprocess.run([sys.executable, "-c", repro_script], capture_output=True, text=True, timeout=30)
    check(
        "the far-apart repro's own preconditions held (tiny span, wildly-out-of-span start)",
        "AssertionError" not in result.stderr,
    )
    check(
        "painting a wildly-out-of-span track no longer crashes the process",
        result.returncode == 0 and "REPRO_SURVIVED" in result.stdout,
    )

print()
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
