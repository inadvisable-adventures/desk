"""desk.audio_waveform.compute_peaks -- peak-per-bucket waveform data
shared by desk_widgets/recordings/widget.py and desk_widgets/
video_timeline/widget.py. TODO `27cd3ad` added a per-bucket read cap
(_MAX_FRAMES_PER_BUCKET) so a long recording doesn't need its whole
file read just to produce a low-res preview -- this file's own focus,
on top of the basic correctness already exercised indirectly by both
widgets' own verify scripts."""
import struct
import sys
import tempfile
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from desk import audio_waveform  # noqa: E402

passed = failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


def _write_wav(path: Path, samples, *, channels: int = 1, framerate: int = 16_000) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(framerate)
        handle.writeframes(struct.pack(f"<{len(samples)}h", *samples))


with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)

    # -- basic correctness (short file -- never hits the windowing cap) --
    quiet_then_loud = [100] * 4000 + [32000] * 4000
    short_path = tmp / "short.wav"
    _write_wav(short_path, quiet_then_loud, framerate=16_000)
    peaks = audio_waveform.compute_peaks(short_path, 2)
    check("a short file produces the requested bucket count", peaks is not None and len(peaks) == 2)
    check("peaks are normalized to 0..1", peaks is not None and all(0.0 <= p.value <= 1.0 for p in peaks))
    check("a short file's own quiet bucket reflects its real (low) peak", abs(peaks[0].value - 100 / 32768.0) < 0.01)
    check("a short file's own loud bucket reflects its real (high) peak", abs(peaks[1].value - 32000 / 32768.0) < 0.01)

    # -- TODO `5b2daf2`: each Peak carries *where* (offset_ms) the loudest
    # sample actually is, not just its magnitude -- the whole point being
    # that a caller seeks/draws there instead of at the bucket's own
    # nominal start, which can be meaningfully different for a bucket
    # spanning real time. Bucket 0 here is all-quiet (every sample tied
    # at 100), so its own peak is (by construction) the *first* sample in
    # it -- offset_ms should be ~0, not some arbitrary later tie-broken
    # index. Bucket 1 is all-loud the same way, so its own peak is at the
    # start of *its* own span, 0.25s in (4000 samples / 16_000 Hz).
    check("bucket 0's peak offset is at (or near) the start of its own span", peaks[0].offset_ms < 5)
    check("bucket 1's peak offset is at (or near) the start of its own span, not bucket 0's", abs(peaks[1].offset_ms - 250) < 5)

    # The real test: a peak buried in the *middle* of a bucket's own
    # span (quiet, then one loud spike, then quiet again, all one
    # bucket) must report *that spike's own timestamp*, not the
    # bucket's start -- this is the whole point of TODO `5b2daf2`'s own
    # fix ("clicking on/near a peak... doesn't always sync to that
    # point"): a caller seeking to offset_ms now lands exactly on the
    # spike, not wherever the bucket happens to begin.
    buried_samples = [100] * 2000 + [32000] + [100] * 1999  # one single loud sample, dead center
    buried_path = tmp / "buried.wav"
    _write_wav(buried_path, buried_samples, framerate=16_000)
    buried_peaks = audio_waveform.compute_peaks(buried_path, 1)  # one bucket covering the whole file
    expected_ms = round(2000 / 16_000 * 1000)
    check(
        "a peak buried in the middle of a bucket reports its own real timestamp, not the bucket's start",
        buried_peaks is not None and len(buried_peaks) == 1 and abs(buried_peaks[0].offset_ms - expected_ms) < 2,
    )
    check("...and still reports the loud value itself", buried_peaks is not None and abs(buried_peaks[0].value - 32000 / 32768.0) < 0.01)

    # -- graceful degradation: None, not an exception --
    check("a non-existent file is None", audio_waveform.compute_peaks(tmp / "nope.wav", 10) is None)
    bogus = tmp / "bogus.wav"
    bogus.write_bytes(b"not actually a wav file")
    check("a malformed WAV is None", audio_waveform.compute_peaks(bogus, 10) is None)
    empty_wav = tmp / "empty.wav"
    with wave.open(str(empty_wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16_000)
    check("a zero-frame WAV is None", audio_waveform.compute_peaks(empty_wav, 10) is None)
    wrong_width = tmp / "wrong_width.wav"
    with wave.open(str(wrong_width), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(1)  # 8-bit -- unhandled
        handle.setframerate(16_000)
        handle.writeframes(b"\x01" * 100)
    check("an unhandled sample width is None", audio_waveform.compute_peaks(wrong_width, 10) is None)

    # -- multi-channel: only every Nth sample (one channel) is examined --
    stereo_path = tmp / "stereo.wav"
    # Left channel quiet, right channel loud, interleaved -- if this
    # weren't being de-interleaved, the max would reflect the loud
    # (right) channel instead.
    interleaved = []
    for _ in range(2000):
        interleaved += [50, 30000]
    _write_wav(stereo_path, interleaved, channels=2)
    stereo_peaks = audio_waveform.compute_peaks(stereo_path, 1)
    check("multi-channel reads only one (the first) channel", stereo_peaks is not None and abs(stereo_peaks[0].value - 50 / 32768.0) < 0.01)

    # -- TODO `27cd3ad`: a long file's own bucket is read via a bounded
    # leading window, not read in full -- proven by making the LATER
    # part of a single giant bucket loud and confirming it's invisible --
    cap = audio_waveform._MAX_FRAMES_PER_BUCKET
    long_samples = [100] * (cap * 3) + [32000] * (cap * 3)  # quiet window, then a loud tail within the SAME bucket
    long_path = tmp / "long.wav"
    _write_wav(long_path, long_samples)
    long_peaks = audio_waveform.compute_peaks(long_path, 1)  # bucket_count=1 -> the whole file is one giant bucket
    check(
        "a long file's single giant bucket reflects only its own leading window, not its later (louder) tail",
        long_peaks is not None and len(long_peaks) == 1 and abs(long_peaks[0].value - 100 / 32768.0) < 0.01,
    )

    # Confirm the cap is actually doing something -- without it, this
    # same file's one bucket would have to reflect the loud tail too.
    check(
        "the capped read is genuinely lower detail (misses the loud tail entirely)",
        long_peaks is not None and long_peaks[0].value < 32000 / 32768.0 / 2,
    )

    # A file long enough to span several buckets, each individually
    # longer than the cap, still gets one real peak value per bucket
    # (not collapsed/skipped) and the loud bucket is still found.
    multi_bucket_samples = [100] * (cap * 2) + [32000] * (cap * 2) + [100] * (cap * 2)
    multi_path = tmp / "multi.wav"
    _write_wav(multi_path, multi_bucket_samples)
    multi_peaks = audio_waveform.compute_peaks(multi_path, 3)
    check(
        "a long file with several over-the-cap buckets still finds the loud middle one",
        multi_peaks is not None and len(multi_peaks) >= 3 and max(p.value for p in multi_peaks) > 0.9 and multi_peaks[0].value < 0.1,
    )

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
