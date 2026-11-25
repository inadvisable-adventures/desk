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
    fallback already uses."""
    try:
        with wave.open(str(path), "rb") as handle:
            if handle.getsampwidth() != 2:
                return None
            channels = handle.getnchannels()
            n_frames = handle.getnframes()
            if n_frames <= 0:
                return None
            raw = handle.readframes(n_frames)
    except (OSError, wave.Error, EOFError):
        return None
    sample_count = len(raw) // 2
    if sample_count <= 0:
        return None
    samples = struct.unpack(f"<{sample_count}h", raw[: sample_count * 2])
    if channels > 1:
        samples = samples[::channels]  # one channel only -- "low-res" extends to this too
    if not samples:
        return None
    bucket_size = max(1, len(samples) // max(1, bucket_count))
    peaks = []
    for i in range(0, len(samples), bucket_size):
        chunk = samples[i : i + bucket_size]
        if not chunk:
            continue
        peaks.append(max(abs(s) for s in chunk) / 32768.0)
    return peaks
