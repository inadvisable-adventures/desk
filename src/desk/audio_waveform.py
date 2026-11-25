"""Peak-per-bucket audio waveform data.

Extracted from `desk_widgets/video_timeline/widget.py`'s own private
`_compute_waveform_peaks` (TODO `67fb7cd`) once `desk_widgets/
recordings/widget.py` needed the same thing for its own audio preview
-- the same "move a widget's private helper into `desk.*` once a
second widget needs it too" precedent `desk.recording_catalog`'s own
docstring already describes for `Entry`/`scan` (also extracted from
`recordings/widget.py`, for this same `video_timeline` widget, TODO
`9493c8d`). Unlike the `QMediaPlayer`/`_VideoSurface` playback
boilerplate those two widgets still each duplicate (widget directories
can't import each other's modules -- see `recordings/widget.py`'s own
docstring), this is plain, non-Qt logic with no reason not to live
here.
"""
import struct
import wave
from pathlib import Path

# A cap on how many frames are actually *read* per bucket (TODO
# `27cd3ad`), independent of how many frames a bucket spans. Without
# this, a bucket's own span grows with the file's own length for a
# fixed bucket_count -- a 20-minute recording's buckets are each tens
# of thousands of frames, when reading a much smaller leading window
# already represents that span just as usefully at the pixel widths
# this is ever drawn at (a timeline bar, or a small preview pane --
# neither can show 20 minutes of fine detail in a few hundred pixels
# regardless). Deliberately a lower level of detail for a long file,
# not a bug: this caps the *read*, not the requested bucket_count, so
# resolution in time is still whatever the caller asked for.
_MAX_FRAMES_PER_BUCKET = 4096


def compute_peaks(path: Path, bucket_count: int) -> list[float] | None:
    """Peak amplitude (0..1) per bucket, downsampled from the file's
    own raw PCM frames -- an approximated, low-res waveform, not an
    actual spectral/RMS analysis: a cheap peak-per-bucket scan is
    enough for a timeline bar or a preview-pane waveform. Plain `wave`
    (stdlib, already a dependency elsewhere -- `desk.audio_repair`/
    `desk.recorder_app.features`) reads it directly: every recording
    `desk.recorder_app.features.AudioFeature` writes is 16-bit PCM, the
    only format handled here. `None` (not an exception) for anything
    that doesn't parse that way or has no frames -- callers fall back
    to a plain color-fill bar / no waveform at all, the same
    graceful-degradation posture `effective_start_ms`'s own sidecar
    fallback already uses.

    Reads at most `_MAX_FRAMES_PER_BUCKET` frames from the *start* of
    each bucket, seeking (`setpos`) past the rest rather than reading
    and discarding it -- total I/O is `bucket_count *
    _MAX_FRAMES_PER_BUCKET` frames at most, independent of the file's
    own length, instead of the whole file every time (confirmed this
    matters: a 20-minute 16-bit-PCM recording is on the order of 100 MB
    of raw frames to read-and-unpack just to produce a few hundred
    output floats). A short file (every existing caller's own test
    fixtures) never hits the cap at all -- its own bucket span is
    already smaller than `_MAX_FRAMES_PER_BUCKET`, so this reads every
    frame in it exactly like before."""
    try:
        with wave.open(str(path), "rb") as handle:
            if handle.getsampwidth() != 2:
                return None
            channels = handle.getnchannels()
            n_frames = handle.getnframes()
            if n_frames <= 0:
                return None
            bucket_frames = max(1, n_frames // max(1, bucket_count))
            window_frames = min(bucket_frames, _MAX_FRAMES_PER_BUCKET)
            peaks = []
            frame = 0
            while frame < n_frames:
                handle.setpos(frame)
                raw = handle.readframes(min(window_frames, n_frames - frame))
                sample_count = len(raw) // 2
                samples = struct.unpack(f"<{sample_count}h", raw[: sample_count * 2]) if sample_count > 0 else ()
                if channels > 1:
                    samples = samples[::channels]  # one channel only -- "low-res" extends to this too
                peaks.append(max((abs(s) for s in samples), default=0) / 32768.0)
                frame += bucket_frames
    except (OSError, wave.Error, EOFError):
        return None
    return peaks if peaks else None
