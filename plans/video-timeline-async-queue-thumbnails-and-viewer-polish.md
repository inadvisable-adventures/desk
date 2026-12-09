# Video Timeline: async job queue, real thumbnails, viewer polish (TODO `dd10108`) -- COMPLETED, but see Status

## Status

Implemented and verified headlessly: `verify_video_timeline_widget.py`
grew from 120 to 158 checks; `verify_media_metadata.py` grew from 29 to
36. Full `tests/verify/` suite (272 non-`disabled_` scripts) re-run
clean.

**Live verification was not done.** This round is riskier to ship
unverified than the previous few: it spawns real child processes
against real video files for the first time in this widget's history.
Ask the user to click the placed instance's `[STALE]` badge and,
ideally, watch a real screen/camera recording actually grow a
thumbnail on its bar after a few seconds, confirm the viewer's
"Loading…" placeholder appears and clears normally, and confirm
switching rows lands the viewer at the right initial position.

## Summary

Six related asks from the user, all about the Video Timeline widget:

1. Load previews and metadata async in a throttled queue, max 4 at a
   time, with placeholders while waiting.
2. Bring back real screen/camera thumbnails (first frame, plus
   optional last, plus optional middle, each only if it fits) using
   that same queue.
3. Shrink the embedded viewer's progress bar -- it didn't fit next to
   the "Sync Timeline" button (TODO `5c6110a`), and the slider's own
   handle was getting visually obscured.
4. Cache thumbnails next to the metadata file and reference them
   there.
5. Loading video/audio into the viewer uses the same queue +
   placeholder as (1).
6. Switching table rows shows the viewer initially positioned at the
   same point as the timeline playhead.

(2) and (4) are really one feature (capture + cache); (1) and (5) are
the same queue applied to two different call sites; (3) is an
unrelated, small UI fix; (6) depends on (5) being done correctly
(seeking has to happen *after* a now-deferred load actually finishes).

## Why thumbnails needed a subprocess at all

TODO `73bf5ee` tried to ship exactly this and couldn't: grabbing a
`QVideoSink` frame in-process by calling `.play()` on a real
`QMediaPlayer` is confirmed unsafe on this stack (`LEARNINGS.md`) --
one real recording delivered zero frames after 6+ seconds of genuinely
-advancing playback, a larger one segfaulted the whole process
outright. `PARKINGLOT.md`'s own leading next-step idea was "a
separate-process snapshot (`ffmpeg`/`ffprobe` or similar)". Not
literally `ffmpeg`: `src/desk/speech.py`'s own docstring already
documents "no guarantee of ffmpeg installed and no package manager
available to install it" for this project, and `which ffmpeg` on this
machine confirms it isn't even on `PATH` here. Spawning a second
Python process that does the exact same `QMediaPlayer`/`QVideoSink`
work PyQt6 (already a real dependency of every Desk process) needs
nothing new installed, and isolates the crash the same way: a bad file
only takes down the disposable child, never Desk itself.

## Design decisions

1. **`_MediaJobQueue` is generic, not probe-specific.** A job is a
   zero-arg callable; the queue only tracks how many are "active" and
   pumps the pending list on `release()`. This is what let duration
   probing, thumbnail capture, and the viewer's own file-open all share
   one `max_concurrent=4` budget instead of three separate counters
   that could still collectively open 12 `QMediaPlayer`s at once.
2. **`desk.video_thumbnail` has no `desk.*` imports.** It's launched by
   its own absolute file path (`sys.executable <file> <args>`), never
   as `python3 -m desk.video_thumbnail`, so the child process needs no
   `PYTHONPATH` setup -- the only thing it needs is PyQt6, which every
   Desk process already has. `build_argv` (the one thing the parent
   imports from it) is a plain function, testable without spawning
   anything.
3. **The child plays forward and seeks while playing, not
   `play()`-then-immediately-`pause()`.** The specific pattern
   `LEARNINGS.md` flags as unsafe is the "flash" -- play just long
   enough to grab one frame, then pause, repeated per file in a tight
   loop (what TODO `73bf5ee`'s own probing-at-scale context was doing).
   This script instead starts playback once and leaves it running,
   using `setPosition()` to jump between targets -- the same operation
   the slider/waveform's own live-drag seeking already relies on
   (TODO `67fb7cd`), just happening to run in a subprocess here. Isn't
   proven safer on its own merits than the flash was, but it doesn't
   matter: a crash in the *child* can't take Desk down, which is the
   actual problem being solved.
4. **`Track.thumbnails` is a dict (`"first"`/`"middle"`/`"last"` ->
   `QImage`), not a positional list.** Painting needs to know *which*
   labels are present (to lay out chronologically and pick a priority
   subset when the bar's too narrow for all of them), not just how
   many.
5. **Thumbnail priority when space is short is first, then last, then
   middle** -- read directly from the nesting in the user's own
   wording ("first frame ... plus optional last frame ... plus
   optional middle frame"). Whichever subset is chosen is still always
   laid out left-to-right in chronological order.
6. **The metadata tag records thumbnail *filenames*, not just which
   labels exist.** `store_thumbnail`/`thumbnail_path` take an explicit
   filename rather than reconstructing a naming convention, so a
   later read is self-describing even if the convention changes later.
7. **The viewer's "Loading…" placeholder covers the queue-wait, not
   the open itself.** A local file's own `QMediaPlayer` open is
   normally fast once it starts; the real delay (if any) is waiting
   for a free slot in `_media_queue`. `show_loading()` is called by
   `VideoTimelineWidget` *before* submitting to the queue; once a slot
   is granted and `set_file()` actually runs, the viewer switches
   straight to the real media page.
8. **`set_file()` takes a `position_ms` and seeks once the file is
   actually ready (`mediaStatusChanged`), not immediately.** This is
   what makes (6) hold even though the open is now deferred -- seeking
   synchronously right after `set_file()` returns (the TODO `5c6110a`
   -era shape) would race the file not being seekable yet.
9. **`VideoTimelineWidget._viewer_track` is only updated once a queued
   viewer-load closure actually *runs*, not at submit time.** Otherwise
   a timeline move landing while a load is still queued could
   incorrectly treat the not-yet-loaded file as already current and
   issue a `seek_to()` against stale/wrong state.

## Known, accepted tradeoffs (scope cuts, not oversights)

- **A queued-but-not-yet-started job for a now-deleted entry isn't
  surgically cancelled.** `refresh()`'s old cleanup removed a specific
  pending probe by key; the generic queue only holds opaque closures,
  with no per-job key to search for. It just runs later against a path
  that no longer exists and fails/no-ops the same way an *already
  in-flight* job already has to tolerate (`errorOccurred`, a probe
  timeout) -- wasted work, not an incorrect result.
- **Rapid row-flipping before a queued viewer load resolves can submit
  a duplicate load**, and can under-count the queue's own active total
  by one until that viewer is used again. `_DetailMediaViewer` tracks
  exactly one pending load's worth of state (`_load_pending`/
  `_pending_seek_ms`); two overlapping `set_file()` calls share that
  single flag, so whichever one resolves first fires `load_finished`
  for both. Rare in practice (local-file opens are normally fast; the
  window is small), and self-heals the next time that viewer loads
  anything.

Both were accepted explicitly rather than building per-job-id tracking
into the generic queue, which would have made it much less generic for
a benefit that only matters under rapid, overlapping interaction.

## Verification

- `verify_media_metadata.py`: `store_thumbnail`/`thumbnail_path`
  round-trip adjacent and (inside the existing read-only-directory
  fixture) fallback, overwrite, and "never written" -> `None`.
- `verify_video_timeline_widget.py`:
  - `_MediaJobQueue` exercised directly: throttling, draining the
    pending list across multiple `release()`s, releasing with nothing
    active doesn't go negative.
  - `video_thumbnail.build_argv`'s exact argv shape.
  - `_on_thumbnail_process_finished` against synthetic output files (no
    real decoding) -- captured labels stored and scaled, a timed-out
    label is just absent, the queue slot releases, the temp dir is
    cleaned up, the metadata tag is written, a second finish for the
    same key is a no-op.
  - A cache hit (`_on_thumbnail_requested` against an entry with an
    already-stored tag) loads directly, no queue/subprocess touched.
  - Ruler layout: 0/1/2/3 thumbnails shown at increasing bar widths,
    the priority-then-chronological-order rule.
  - The viewer's own "Loading…" placeholder, `load_finished`, and
    `position_ms`-deferred-seek behavior (isolated `_DetailMediaViewer`
    construction).
  - The full timeline <-> viewer round trip (reseek-in-place vs.
    reload-to-a-different-track) still passes against the new queued
    `set_file()` path.
  - **Found and fixed**: painting the ruler anywhere in this large test
    file now incidentally requests a real thumbnail capture for any
    screen/camera track -- patched `VideoTimelineWidget
    ._start_thumbnail_job` out at the class level for the whole file
    (see `LEARNINGS.md`'s new entry on this) rather than hunting down
    every incidental paint call.
- Full `tests/verify/` suite re-run clean.
