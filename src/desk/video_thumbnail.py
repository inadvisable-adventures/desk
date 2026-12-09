"""Capturing still frames from a video file via a throwaway, separate OS
process (TODO `dd10108`) -- the safe alternative to grabbing a
`QVideoSink` frame in-process, which `LEARNINGS.md` confirms can segfault
the whole Desk process outright, or silently never deliver a frame at
all, depending on the file (found while first trying this in-process for
TODO `73bf5ee`'s own video-bar thumbnails, which shipped without them as
a result). Running the exact same `QMediaPlayer`/`QVideoSink` operation
in a disposable child process instead means a crash there only kills the
child -- Desk itself is unaffected -- and a hang is caught by the
caller's own process-level timeout (killing the `QProcess`), not
anything inside this script. This was `PARKINGLOT.md`'s own leading
next-step idea for this ("a separate-process snapshot"), originally
suggested as an `ffmpeg`/`ffprobe` call -- not used here since `ffmpeg`
isn't a dependency this project can assume is installed (`desk.speech`'s
own docstring: "no guarantee of ffmpeg installed and no package manager
available to install it"). Spawning a second Python process that uses
the exact same PyQt6 this process already depends on needs nothing new.

No `desk.*` imports in this module's own capture logic (`main`,
run only when invoked as a script) on purpose: the caller
(`desk_widgets/video_timeline/widget.py`) launches this file by its own
absolute path (`sys.executable <this file> ...`), never as `python3 -m
desk.video_thumbnail`, so the child process needs no `PYTHONPATH`/
`sys.path` setup at all -- just PyQt6, already a dependency of every
Desk process. `build_argv` (used by the parent, not the child) is the
one function in this module anyone imports.

Protocol: `python3 video_thumbnail.py <video-path> <out-dir> <stem> <ms> [<ms> ...]`.
Writes `<out-dir>/<stem>.0.png`, `<stem>.1.png`, ... -- one per `<ms>`
target that actually produced a frame, in the same order the targets
were given; a target that time out skips straight to the next one, so
the parent tells "this index wasn't captured" apart from "this file
has no later targets" by which numbered files exist, not by count.
Always exits 0 (even zero frames captured) wherever it exits normally
at all -- but the hard `os._exit` once capture is done (see `_finish`)
means a normal exit is never guaranteed anyway; the parent should judge
success by which output files exist, not the exit code.
"""
import os
import sys

_PER_TARGET_TIMEOUT_MS = 5_000


def build_argv(python_executable: str, video_path: str, out_dir: str, stem: str, timestamps_ms: list[int]) -> list[str]:
    """The `QProcess`/`subprocess` argv the parent should launch --
    pulled out as a plain function (no Qt, no subprocess spawn) so it's
    testable on its own, same reasoning `desk.audio_waveform.compute_peaks`
    and friends are plain functions their own widgets call into."""
    return [python_executable, __file__, video_path, out_dir, stem, *[str(int(ms)) for ms in timestamps_ms]]


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print("usage: video_thumbnail.py <video-path> <out-dir> <stem> <ms> [<ms> ...]", file=sys.stderr)
        return 2
    video_path, out_dir, stem = argv[0], argv[1], argv[2]
    timestamps = [int(a) for a in argv[3:]]
    os.makedirs(out_dir, exist_ok=True)

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # Same workaround every other QtMultimedia-touching widget here
    # already carries -- see desk_widgets/video_player/widget.py's own
    # copy of this comment for the FFmpeg-backend close-hang this
    # avoids. Less load-bearing here than elsewhere (this process hard
    # -exits the moment it's done -- see _finish -- so a close hang on
    # teardown can never actually happen), but there's no reason to
    # take a different backend's loading behavior on faith either.
    os.environ.setdefault("QT_MEDIA_BACKEND", "darwin")

    from PyQt6.QtCore import QTimer, QUrl
    from PyQt6.QtMultimedia import QMediaPlayer, QVideoSink
    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    player = QMediaPlayer()
    sink = QVideoSink()
    player.setVideoSink(sink)

    state = {"index": 0, "started": False}

    def _finish() -> None:
        # Hard-exit, not app.quit()/sys.exit(): closing a QMediaPlayer
        # that's actually played is the other already-documented hang
        # this process is otherwise immune to by simply never tearing
        # anything down -- it already wrote everything it needed to
        # disk, so there's nothing left to lose by skipping Qt's own
        # teardown path entirely.
        os._exit(0)

    def _start_target(index: int) -> None:
        if index >= len(timestamps):
            _finish()
            return
        player.setPosition(timestamps[index])
        QTimer.singleShot(_PER_TARGET_TIMEOUT_MS, lambda i=index: _on_target_timeout(i))

    def _on_target_timeout(index: int) -> None:
        if state["index"] == index:
            # Gave up on this one -- move on, don't let one bad
            # timestamp (e.g. past a shorter-than-expected real
            # duration) cost every target after it too.
            state["index"] += 1
            _start_target(state["index"])

    def _on_frame(frame) -> None:
        index = state["index"]
        if index >= len(timestamps):
            return
        image = frame.toImage()
        if image.isNull():
            return
        image.save(os.path.join(out_dir, f"{stem}.{index}.png"), "PNG")
        state["index"] += 1
        _start_target(state["index"])

    def _on_status(status) -> None:
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            if not state["started"]:
                state["started"] = True
                player.play()  # seeking while playing, not a play()-then-pause() flash -- see this module's own docstring
                _start_target(0)
        elif status in (QMediaPlayer.MediaStatus.InvalidMedia, QMediaPlayer.MediaStatus.NoMedia):
            _finish()

    sink.videoFrameChanged.connect(_on_frame)
    player.mediaStatusChanged.connect(_on_status)
    player.errorOccurred.connect(lambda *_: _finish())
    # An overall backstop in case loading itself never resolves either
    # way (the other already-documented failure mode: a real file that
    # never reaches a terminal MediaStatus at all under
    # QT_QPA_PLATFORM=offscreen).
    QTimer.singleShot(_PER_TARGET_TIMEOUT_MS * (len(timestamps) + 2), _finish)

    player.setSource(QUrl.fromLocalFile(video_path))
    app.exec()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
