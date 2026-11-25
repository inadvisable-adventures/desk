# Recordings widget: audio waveform + live playhead (TODO `67fb7cd`) -- COMPLETED, but see Status

## Status

Implemented and verified headlessly: `verify_recordings_widget.py` grew
from 27 to 38 checks (waveform display, the root-cause no-op-on
-unchanged-reselection fix checked via peaks-object identity across a
real `refresh()` call, a changed-`timestamp_ms` entry still reloading,
and the slider/waveform live-seek signal wiring); `verify_video_timeline_widget.py`
re-run unchanged (101 checks, via the `_compute_waveform_peaks` alias).
Full `tests/verify/` suite (272 non-`disabled_` scripts) re-run clean.

Tried, before settling on the design below, to verify directly (not
just read code) whether `setSource()` immediately followed by
`setPosition(0)` -- without `play()` -- could safely render an initial
video frame while still paused, as a lower-risk alternative to the
already-documented-unsafe `play()`-then-`pause()` flash. A bare,
`QT_QPA_PLATFORM=offscreen` probe script against a real recording never
got past `MediaStatus.LoadingMedia` in 10 pumped seconds, so it couldn't
confirm or rule out anything (new `LEARNINGS.md` entry on this). That
specific idea was dropped as a result (see "Explicitly not doing"
below) -- the shipped fix only relies on the already-proven-safe
`setPosition()` seek path (already exercised by the pre-existing
slider), not on any new, unverified frame-capture trick.

**Live verification was not done** -- this requires actually dragging a
playhead, watching a paused frame survive past 10s, and listening to
audio against a visible waveform, which (per this project's own
`development-process.md`) is either a canvas click/drag only the user
can make on an already-placed instance, or needs a `DeskProc` run that
only starts once the user clicks "Start" -- not appropriate to force in
a non-interactive session. Ask the user to exercise the Recordings
widget directly (reload/re-place it to pick up the change) to confirm
the waveform, the paused-frame fix, and live dragging all look/feel
right.

## Summary

Three changes to `desk_widgets/recordings/widget.py`, requested
directly by the user in one message:

1. Show a full waveform (whole file, not a short window) with a
   playback cursor for audio-file previews.
2. The current video/audio frame must stay visible while paused.
3. Playback must run uninterrupted until the user explicitly pauses
   (not reset every few seconds), and the playhead must be draggable
   live (continuous seek while dragging, not just on release).

## Root cause for (2) and (3)

`RecordingsWidget._refresh_timer` calls `refresh()` every
`REFRESH_INTERVAL_MS` (10s). `refresh()` rebuilds `self._list` from
scratch and, if the previously-current `(kind, name)` is still
present, calls `self._list.setCurrentRow(restore_row)` -- with signals
*not* blocked at that point, so this re-fires `_on_selection_changed`
-> `_show_entry()` with a freshly-built `Entry` object that is
value-equal to (but not the same object as) `self._current`.
`_show_entry()` had no fast path for "this is the same recording I'm
already showing": for a video/audio entry it unconditionally called
`self._video_surface.clear()` and `self._player.setSource(...)` again,
which (a) blanks the video frame immediately, even mid-pause, and (b)
restarts playback from position 0 (`setSource` resets position). So
any recording open for longer than ~10s uninterrupted would silently
reset, and a paused frame would go blank on the next tick -- matching
both (2) and (3)'s first half exactly. (`Entry` is already a frozen
dataclass, so `==` is cheap, structural equality -- confirmed via
`recording_catalog.Entry`'s definition.)

This is the same problem class TODO `a28aa17` (Video Timeline's
detail-panel viewer) already had to solve for its own periodic
`refresh()` rebuilding a `QTableWidget` -- same fix shape (make the
redundant re-selection a no-op) applies here.

## Changes

### 1. `src/desk/audio_waveform.py` (new)

Extract `desk_widgets/video_timeline/widget.py`'s private
`_compute_waveform_peaks(path, bucket_count)` into a shared,
non-Qt `compute_peaks(path, bucket_count) -> list[float] | None`
function here -- same "move a widget's private helper into `desk.*`
once a second widget needs it too" precedent `desk.recording_catalog`
already documents for `Entry`/`scan` (also extracted from this same
`recordings` widget, for this same `video_timeline` widget, TODO
`9493c8d`). `video_timeline/widget.py` keeps a module-level alias,
`_compute_waveform_peaks = audio_waveform.compute_peaks`, exactly like
`recordings/widget.py` already aliases `Entry`/`_scan` -- so
`tests/verify/verify_video_timeline_widget.py`'s existing
`module._compute_waveform_peaks(...)` calls need no change, and
`wave`/`struct` imports move with the function.

### 2. `desk_widgets/recordings/widget.py`

- **`_show_entry()` fast path**: if `entry is not None and entry ==
  self._current`, update `self._current = entry` and return --
  skipping the player/surface/transcript reload entirely. Since
  `Entry` equality includes `timestamp_ms` (file/pool mtime), a
  genuine on-disk change (e.g. `_repair_sample_rate`'s WAV rewrite, or
  a transcript session gaining a new segment) still has a different
  mtime and so still reloads -- only an unchanged re-selection (the
  periodic-refresh case) is skipped.
- **`_WaveformView(QWidget)`** (new, same file, alongside
  `_VideoSurface`): paints a peak-per-bucket waveform plus a playback
  -position cursor line; `set_peaks()`, `set_duration()`,
  `set_position()`. Mouse press/move emit a `seek_requested(int ms)`
  Qt signal continuously while the button is held, giving live
  playhead dragging the same way (3) asks for.
- **Media pane restructure**: a `QStackedLayout` inside the media pane
  switches between `_video_surface` (screen/camera) and the new
  `_WaveformView` (audio), with the existing transport bar (play
  button, slider, time label) shared underneath both -- unchanged for
  video, newly populated for audio. `_show_entry()` computes
  `audio_waveform.compute_peaks()` for an audio entry's `path` and
  calls `set_peaks()`/`set_duration()` on it.
- **Live playhead dragging**: connect `self._slider.sliderMoved` (not
  just `sliderReleased`) to a handler that calls
  `self._player.setPosition(value)` immediately -- continuous seek
  while dragging, matching the behavior the slider's own
  press/release handlers already use on release. Connect
  `_WaveformView.seek_requested` to the same `setPosition()` call.
  `_on_position_changed()` keeps guarding the slider's own
  `setValue()` against fighting a user drag (existing
  `_slider_being_dragged` flag, unchanged), but now unconditionally
  also calls `self._waveform_view.set_position()` and updates the time
  label, so the cursor and clock track a drag live through either
  control.

### Explicitly not doing

**Not** attempting to force an initial video frame to render before
the user ever presses Play (e.g. via `setSource()` immediately
followed by `setPosition(0)`, or a `play()`-then-`pause()` flash).
`LEARNINGS.md` (the Video Timeline thumbnail investigation) found that
coaxing a single frame out of a `QMediaPlayer`/`QVideoSink` outside of
genuine, event-loop-pumped playback is confirmed unsafe on this exact
stack -- one real recording delivered zero frames after 6+ seconds of
real `play()`, a larger one segfaulted the whole process -- and found
no safe alternative beyond `durationChanged` alone. The root-cause fix
above already covers the realistic complaint (pausing mid-playback
goes blank within ~10s); the never-yet-played initial state continuing
to show black (same as before this change) is an accepted, safe
tradeoff rather than risking a repeat of that crash. If this is later
revisited, it needs its own direct, in-process verification against a
real recording first (the offscreen/headless `QT_QPA_PLATFORM=offscreen`
environment this repo's `tests/verify/` scripts run under was tried
during this investigation and never even reached `LoadedMedia` for a
real screen recording in 10s, so it can't stand in for that
verification either).

Also not touching `desk_widgets/video_player/widget.py` or
`desk_widgets/video_timeline/widget.py`'s own detail viewer, even
though the first shares the exact same "frame blanks/resets" shape
(same duplicated `_VideoSurface`/`QMediaPlayer` boilerplate, no
periodic refresh to trigger it there) -- out of scope, the user asked
specifically about the Recordings widget.

## Verification

- Extend `tests/verify/verify_recordings_widget.py`:
  - A real WAV fixture (not the existing garbage-bytes one) with known
    samples -- waveform peaks are computed and non-empty, and the
    waveform page of the media stack is shown for an audio selection.
  - Selecting the already-current row again (simulating what
    `refresh()`'s restore-selection does) does not reset
    `self._player`'s source/position -- call `_show_entry()` twice with
    equal `Entry` values and assert `setSource` wasn't invoked the
    second time (e.g. by setting a position, re-invoking, and checking
    position/source identity survives).
  - A changed `Entry` (different `timestamp_ms`, same kind/name) still
    reloads.
  - `sliderMoved` and the waveform's `seek_requested` both call
    `self._player.setPosition()` live (not only on release).
- `tests/verify/verify_video_timeline_widget.py` should pass unchanged
  (alias preserves its existing `module._compute_waveform_peaks` calls)
  -- re-run it directly to confirm.
- Run the full `tests/verify/` suite afterward.
- Live verification (actually dragging a playhead, watching a paused
  frame survive 10+ seconds, listening to audio against a visible
  waveform) requires a canvas click/drag only the user can make if the
  Recordings widget is already placed -- note in Status if skipped.
