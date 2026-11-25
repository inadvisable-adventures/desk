# Video Timeline: queue priority + waveform detail cap (TODO `27cd3ad`) -- COMPLETED, but see Status

## Status

Implemented and verified headlessly: new `verify_audio_waveform.py`
(12 checks). `verify_video_timeline_widget.py` grew from 158 to 167.
Full `tests/verify/` suite (273 non-`disabled_` scripts, +1 for the
new file) re-run clean.

**Live verification was not done** -- same reasoning as TODO
`dd10108`'s own Status section (this follow-on touches the same
real-subprocess/real-media-decode surface).

## Summary

Two follow-on requests after TODO `dd10108`:

1. The embedded viewer's own file-open should jump to the front of
   the shared media-job queue, ahead of whatever background duration
   -probing/thumbnail-capture work is already waiting -- the user is
   actively waiting on this one specifically.
2. Longer audio files should be shown at a lower level of detail --
   "it's likely not possible to show 20min worth of waveform in that
   small of a space" (the user's own words).

## Design decisions

1. **`_MediaJobQueue.submit` grows a `priority` keyword rather than a
   second queue/method.** `priority=True` does `self._pending.insert(0,
   start)` instead of `append`; `_pump()`'s own pop-from-front logic
   needed no change. Only reorders among jobs still *waiting* for a
   slot -- doesn't preempt one already running, which would mean
   killing an in-flight duration probe or thumbnail subprocess just to
   make room, a much bigger (and riskier) change than "go to the front
   of the line."
2. **The waveform fix caps the *read* per bucket, not the requested
   bucket count.** The user's own framing ("lower level of detail...
   not possible to show 20min... in that small space") reads as
   "approximation is fine, even expected, for a long file" -- but the
   actual cost driver is `compute_peaks` reading and `struct.unpack`
   -ing the *entire* file's raw PCM data regardless of how few output
   buckets were asked for (a 20-minute 16-bit-PCM recording is on the
   order of 100 MB of raw frames). Rather than asking the caller to
   request fewer buckets (which wouldn't reduce that cost at all, and
   would also reduce detail for short files that don't need it), the
   fix lives inside `compute_peaks` itself: each bucket reads at most
   `_MAX_FRAMES_PER_BUCKET` (4096) frames from its own start,
   `wave.setpos()`-seeking past the remainder instead of reading and
   discarding it. Total I/O becomes `bucket_count *
   _MAX_FRAMES_PER_BUCKET` frames at most, independent of the file's
   own length.
3. **A short file is unaffected.** Every existing caller's own test
   fixtures (both widgets' own verify scripts) have bucket spans far
   below 4096 frames, so `window_frames == bucket_frames` for them --
   identical behavior and output to before this change. Only a file
   long enough for its own bucket span to exceed the cap gets the
   lower-detail treatment, which is exactly the "longer files... lower
   level of detail" the user asked for.
4. **One shared fix benefits both call sites.** `compute_peaks` is
   used by this widget's own ruler bars (`_paint_waveform`) and by
   `desk_widgets/recordings/widget.py`'s preview waveform -- fixing it
   once in `desk.audio_waveform` fixes both, rather than needing a
   parallel fix in each widget.

## Changes

- `desk_widgets/video_timeline/widget.py`:
  - `_MediaJobQueue.submit(self, start, *, priority: bool = False)`.
  - `_load_row_into_viewer`'s file-kind full-load branch now calls
    `self._media_queue.submit(_start, priority=True)`.
- `src/desk/audio_waveform.py`: `compute_peaks` rewritten to read via
  `wave.setpos()` + a capped `readframes()` per bucket instead of one
  `readframes(n_frames)` call for the whole file up front;
  `_MAX_FRAMES_PER_BUCKET = 4096` (new module constant).

## Verification

- New `tests/verify/verify_audio_waveform.py`: basic correctness
  (bucket values match known quiet/loud synthetic samples), graceful
  `None` for a missing/malformed/zero-frame/wrong-sample-width file,
  multi-channel de-interleaving, and -- the one genuinely new behavior
  -- a synthetic file whose single giant bucket (`bucket_count=1`) has
  a quiet leading window followed by a *much louder* tail within that
  same bucket: `compute_peaks` reports only the quiet leading value,
  directly proving the loud tail was never read, not just that the
  function didn't crash on a big file. A second check confirms a
  multi-bucket long file (several buckets each individually over the
  cap) still finds a genuinely loud *middle* bucket correctly --
  confirming the cap doesn't break bucketing itself, only how much of
  each bucket gets examined.
- `verify_video_timeline_widget.py`: `_MediaJobQueue.submit(...,
  priority=True)` tested in isolation (jumps the pending list, starts
  before earlier-queued background jobs once a slot frees, those
  still eventually run afterward), and through `_load_row_into_viewer`
  itself (filled the real queue to capacity with filler jobs first, to
  prove the ordering holds end-to-end, not just against the bare
  queue). Had to explicitly reset `w._media_queue`'s own `_active`/
  `_pending` to a clean baseline before this test -- every earlier
  viewer-load test in this script mocks `_viewer.set_file` directly,
  which never emits the real `load_finished` signal, so those jobs'
  queue slots were never actually released; not a bug in the
  production code, just mock fallout within the test's own bookkeeping.
- Full `tests/verify/` suite re-run clean.
