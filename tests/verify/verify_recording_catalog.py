"""desk.recording_catalog: enumerates DeskRecorder's finished screen/camera/
audio files plus transcript sessions (extracted from
desk_widgets/recordings/widget.py's own private _scan()/Entry, TODO
9493c8d, so desk_widgets/video_timeline/widget.py can share it instead
of a third hand-rolled copy). No Qt and no real DeskRecorder.app needed --
just a real filesystem and a real transcript pool."""
import os
import sys
import tempfile
import time
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from desk import recording_catalog, transcript_pool  # noqa: E402
from desk.recorder_service import RecorderError, RecorderService  # noqa: E402

passed = failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


def _touch(path: Path, mtime_offset_s: float) -> None:
    path.write_bytes(b"not a real media file")
    t = time.time() + mtime_offset_s
    os.utime(path, (t, t))


def _write_wav(path: Path, mtime_offset_s: float) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16_000)
        handle.writeframes(b"\x00\x00" * 10)
    t = time.time() + mtime_offset_s
    os.utime(path, (t, t))


# --- an unconfigured service (no current desk dir at all) ---
service = RecorderService(launcher=lambda *a: None, app_locator=lambda: None)
try:
    entries = recording_catalog.scan(service)
    check("an unconfigured service degrades to an empty scan, not an exception", entries == [])
except Exception as e:  # noqa: BLE001
    check(f"an unconfigured service degrades to an empty scan, not an exception (raised {e!r})", False)

# --- a real desk dir with files of every kind, plus a transcript session ---
with tempfile.TemporaryDirectory() as tmp:
    desk_dir = Path(tmp)
    service = RecorderService(launcher=lambda *a: None, app_locator=lambda: None)
    service.configure(lambda: desk_dir, None)

    recordings_dir = service.recordings_dir()
    _touch(recordings_dir / "screen-20261120-100000.mp4", mtime_offset_s=-300)
    _touch(recordings_dir / "camera-20261120-100001.mp4", mtime_offset_s=-200)
    _write_wav(recordings_dir / "audio-20261120-100002.wav", mtime_offset_s=-100)
    # A file that doesn't match any glob must not show up as an entry.
    (recordings_dir / "notes.txt").write_text("irrelevant")

    pool = service.pool_dir()
    transcript_pool.append_segment(
        pool, transcript_pool.Segment(session="rec-1", seq=0, start_ms=1, end_ms=2, text="hello", final=True)
    )

    entries = recording_catalog.scan(service)
    check("four entries were found (3 files + 1 transcript session)", len(entries) == 4)
    kinds = {e.kind for e in entries}
    check("every kind is represented", kinds == {"screen", "camera", "audio", "transcript"})
    check("the stray non-matching file produced no entry", not any(e.name == "notes.txt" for e in entries))
    # The transcript session file is written (mtime "now") after the three
    # recordings above, which were back-dated into the past via os.utime --
    # so it's the newest entry, and the most-back-dated screen file is the
    # oldest.
    check("newest entry sorts first", entries[0].kind == "transcript")
    check("oldest entry sorts last", entries[-1].kind == "screen")

    screen_entry = next(e for e in entries if e.kind == "screen")
    check("a file entry carries its real path", screen_entry.path == recordings_dir / "screen-20261120-100000.mp4")
    check("a file entry has no session id", screen_entry.session is None)

    transcript_entry = next(e for e in entries if e.kind == "transcript")
    check("a transcript entry carries its session id", transcript_entry.session == "rec-1")
    check("a transcript entry has no path", transcript_entry.path is None)

    # --- one half raising RecorderError degrades to just the other half ---
    # (the module's own docstring's stated contract). scan() only calls
    # .recordings_dir()/.pool_dir() on whatever's passed in, so a plain
    # duck-typed fake exercises each direction independently of
    # RecorderService's own desk_dir()-coupling between the two.
    class _RecordingsOnly:
        def recordings_dir(self):
            return recordings_dir

        def pool_dir(self):
            raise RecorderError("no pool configured")

    class _PoolOnly:
        def recordings_dir(self):
            raise RecorderError("no recordings dir configured")

        def pool_dir(self):
            return pool

    recordings_only_entries = recording_catalog.scan(_RecordingsOnly())
    check(
        "pool_dir() raising still yields the file-based entries",
        {e.kind for e in recordings_only_entries} == {"screen", "camera", "audio"},
    )
    pool_only_entries = recording_catalog.scan(_PoolOnly())
    check(
        "recordings_dir() raising still yields the transcript entry",
        [e.kind for e in pool_only_entries] == ["transcript"],
    )

print()
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
