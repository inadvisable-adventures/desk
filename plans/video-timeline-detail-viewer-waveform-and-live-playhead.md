# Video Timeline detail viewer: audio waveform + live playhead (TODO `2d6f8bd`) -- COMPLETED, but see Status

## Status

Implemented and verified headlessly: `verify_video_timeline_widget.py`
grew from 101 to 111 checks. Full `tests/verify/` suite (272
non-`disabled_` scripts) re-run clean.

**Live verification was not done** -- same reasoning as TODO
`67fb7cd`'s own plan: exercising it for real (dragging the playhead,
watching a waveform render for a real recording) is a canvas
interaction only the user can make on the already-placed instance
(`28c96d12`), which already shows `[STALE]` from this edit. Ask the
user to click it to rebuild and try the waveform/dragging.

## Summary

Follow-up to TODO `67fb7cd` (Recordings widget: audio waveform preview
+ live playhead dragging): the user asked directly for "similar
functionality" in the Video Timeline widget's own embedded player,
`_DetailMediaViewer` (added by TODO `a28aa17`, the metadata-table +
inline-viewer replacement for the old clickable-file-link hand-off).

Two of the three original asks carry over cleanly:

1. **Audio waveform preview.** `_DetailMediaViewer` had no waveform at
   all for an audio row -- just a black `_VideoSurface` with no video
   frame to show, for the entire duration of playback.
2. **Live playhead dragging.** Its `QSlider` only seeked on
   `sliderReleased`, same gap as the Recordings widget had.

The third -- "don't reset after a few seconds, keep playing until
pause" -- does **not** apply here. That bug in the Recordings widget
was root-caused to its periodic `refresh()` re-selecting the
already-current list row with signals *not* blocked, re-firing
`_on_selection_changed` -> `_show_entry()` into the same
`setSource()`/`clear()` path as a genuinely new selection.
`_DetailMediaViewer`'s own table, by contrast, was already built
defensively against exactly this (TODO `a28aa17`'s own design
decision #? -- see `_set_detail_rows`'s docstring): restoring the
previously-selected row after a routine rebuild happens with
`self._detail_table.blockSignals(True)`, specifically so
`_on_detail_row_selected` (and therefore `_viewer.set_file()`) never
re-fires just because the surrounding metadata text refreshed. Checked
directly: `verify_video_timeline_widget.py` already had a check for
this ("a routine rebuild doesn't reload the still-selected file"),
still passing unchanged. So "the current frame/audio stays put and
keeps playing through a refresh" was already true here; nothing to fix
for that part.

## Changes (`desk_widgets/video_timeline/widget.py`)

- **`_WaveformView`** (new): a direct duplicate of
  `desk_widgets/recordings/widget.py`'s own `_WaveformView` -- paints
  peak-per-bucket waveform data plus a position cursor, and emits
  `seek_requested(ms)` continuously on mouse press/drag. Duplicated
  rather than imported, same as `_VideoSurface` already is across
  `video_player`/`recordings`/`video_timeline` -- widget directories
  can't import each other's modules (each `widget.py` is loaded via
  `importlib.util.spec_from_file_location`, not a package import).
  `desk.audio_waveform.compute_peaks` (the actual peak-computation
  math, non-Qt) is already shared from TODO `67fb7cd`, so only the Qt
  painting/signal class itself needed duplicating here.
- **`_DetailMediaViewer`**: gained a `_media_stack` (`QStackedLayout`)
  swapping `_waveform_view` in for `_surface` depending on the
  selected row's kind. `set_file(path, label, kind)` -- a new `kind`
  parameter, since the caller (`_on_detail_row_selected`) already has
  it from `self._detail_paths[row]` -- computes
  `audio_waveform.compute_peaks()` and shows the waveform page for
  `kind == "audio"`, the video-surface page otherwise. `clear()` also
  clears the waveform and resets to the video-surface page.
- **Live seek**: `self._slider.sliderMoved` and
  `self._waveform_view.seek_requested` both now connect to a new
  `_on_seek_requested(position_ms)` that calls `self._player
  .setPosition()` immediately -- same shape as the Recordings widget's
  own fix. `_on_duration_changed`/`_on_position_changed` additionally
  feed the waveform view's `set_duration()`/`set_position()`.
- `_WAVEFORM_BUCKET_COUNT = 400` (new constant, same value/reasoning as
  the Recordings widget's own): the detail viewer computes peaks once
  up front in `set_file()`, before the waveform pane is necessarily
  laid out to its final size, unlike the timeline ruler's own
  `_WAVEFORM_PX_PER_BUCKET` (computed lazily at paint time, once a
  bar's real width is known).

### Not changed

`_on_detail_row_selected`'s existing behavior of never autoplaying a
newly-selected row (loads paused, matching the old link-click
hand-off) is unchanged -- the user asked for "similar functionality"
to the Recordings widget fix, which also never added autoplay.

## Verification

- Extended `verify_video_timeline_widget.py`:
  - `set_file`'s existing mock (used in the row-selection/refresh
    -survival tests) updated to accept the new `kind` argument.
  - A real small WAV (the same fixture already used for the ruler's
    own bar-waveform tests) selected directly via
    `_DetailMediaViewer.set_file(path, name, "audio")`: waveform page
    shown, peaks non-empty; selecting a video file afterward switches
    back to the video-surface page; `clear()` resets to it too.
  - Slider/waveform live-seek signal wiring present (`receivers()`).
  - `_WaveformView._ms_at_x` position-mapping math (no duration -> 0,
    edges, midpoint) -- same checks as the Recordings widget's own
    test file.
- Full `tests/verify/` suite re-run clean.
