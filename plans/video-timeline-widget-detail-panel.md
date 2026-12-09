# Video timeline widget: metadata table + embedded media viewer (TODO `a28aa17`) -- COMPLETED, but see Status

## Status

Implemented and headless-verified: `verify_video_timeline_widget.py`
grew from 95 to 101 checks (table/viewer behavior replacing the old
link-click checks), full `tests/verify/` suite (272 scripts) re-run
clean. **Live verification did not complete** -- the already-placed
instance (`28c96d12`) picked up the edit as `[STALE]`, but accepting
that rebuild is a canvas click only the user can make; no MCP tool
exposes it. Asked the user to click `[STALE]` to confirm the half/half
layout, row selection, and playback look/work right live.

## Summary

Requested directly by the user while discussing the already-placed
Video Timeline instance: clicking a file name in the old plain-text
readout (the clickable link TODO `73bf5ee` added) didn't surface a
preview for them. Replace that readout entirely with a taller bottom
area split in half: a metadata table (left) listing what's active, at
the queried point in time, for each of the four kinds, and an embedded
media viewer (right) that plays whichever file-kind row is selected --
selection replaces the link-click as the way to open a recording, and
playback happens inline instead of in a separate `video_player`
instance.

## Design decisions

1. **A `QTableWidget`, not continued free-text in a `QLabel`.** Four
   fixed rows (one per `TRACK_KINDS`, same order the ruler's own rows
   use), columns `Kind | Details | Start | Duration`. Built fresh on
   every `_update_detail_panel()` call (a query, a periodic `refresh()`,
   or a probe resolving a duration) from the same per-kind "what's
   active at this ms" lookup the old readout used, just split into
   columns instead of one formatted sentence. `NoEditTriggers`,
   single-row selection. The existing "~ marks an approximate start"
   legend (TODO `73bf5ee`) already sits right above it, so the Start
   column reuses that same `~` prefix convention directly instead of
   repeating "approximate" in prose.
2. **Selecting a row is the only way to open a recording now -- no
   more link/`video_player` hand-off.** `itemSelectionChanged` reads
   back which kind's row is current and, for a file-kind row with a
   resolved `end_ms` (i.e. the same "something is actually active
   here" condition the old readout required before rendering a link),
   loads `track.entry.path` into the new embedded viewer. A transcript
   row (no file) or a "(none)" row clears the viewer with an
   explanatory message instead of silently doing nothing.
3. **The embedded viewer is a small, duplicated copy of
   `desk_widgets/video_player/widget.py`'s own player -- not an
   import.** `desk_widgets/video_preview/widget.py`'s module docstring
   already states the precedent this follows ("Duplicated rather than
   imported across these two widgets' own separate modules... a small,
   self-contained view class per widget") -- each `widget.py` is loaded
   standalone via `importlib.util.spec_from_file_location`
   (`src/desk/shell/python_widget.py`), not a normal package import, so
   reaching into a sibling widget's module isn't the established shape
   here. Copies the same safety-critical pieces: `QVideoSink` + manual
   `QPainter` paint (never `QVideoWidget` -- its native surface doesn't
   composite inside this canvas's `QGraphicsProxyWidget` embed, confirmed
   directly when `video_player` was first built) and an explicit
   `player.stop()` in a captured-resources `destroyed` handler that
   never touches `self` (the already-documented FFmpeg-backend
   teardown hang both `video_player` and this widget's own duration
   -probing players already guard against). Trimmed down from the full
   player: no Open button, no `SingleFileWatcher` auto-reload, no
   "resume playing across a file swap" -- this is an ad hoc inspector
   next to the metadata, not a general-purpose player. Loads the file
   paused (matching how the old `video_player` hand-off never
   autoplayed either), not auto-playing audio the instant a row is
   selected.
4. **Selection survives the periodic `refresh()`/duration-resolving
   rebuild.** The table is rebuilt from scratch on every
   `_update_detail_panel()` call (every 10s, same as before), which
   would otherwise reset `currentRow()` to -1 and clear the viewer out
   from under anyone mid-playback. `_set_detail_rows` captures
   `currentRow()` before rebuilding, repopulates with `blockSignals`,
   and restores the same row index afterward without re-firing the
   selection handler (rows keep a fixed kind-to-index mapping, so "same
   index" means "same kind" across rebuilds).
5. **Layout: give the bottom area real stretch, not just whatever a
   label's own content height needed.** `self._ruler` keeps the lion's
   share (stretch `2`); the new `detail_row` (table + viewer side by
   side, stretch `1` each so they split the half/half the user asked
   for) gets stretch `1` in the outer `QVBoxLayout`, plus a
   `setMinimumHeight` on both halves so the area doesn't collapse at a
   small placed size. This is the "expand the height of the bottom
   area" ask -- previously that area was two non-stretching `QLabel`s
   sized only to their own text.

## Affected files

- `desk_widgets/video_timeline/widget.py`: new `_VideoSurface` (copied
  painting helper) and `_DetailMediaViewer` classes; replace
  `self._readout` + `_on_readout_link` with `self._detail_table` +
  `self._viewer` + `_on_detail_row_selected`; `_update_readout`
  rewritten as `_update_detail_panel`/`_row_for_kind`/`_set_detail_rows`;
  layout stretch changes. Module docstring's "No preview/playback
  here" sentence updated -- no longer true, the compositing/slicing
  TODOs it was keeping in scope stay deferred, but per-row playback is
  now in.
- `tests/verify/verify_video_timeline_widget.py`: replace the
  `_readout`/`_on_readout_link` checks with equivalents against
  `_detail_table`/`_viewer` (table contents per kind, row selection
  loading the viewer, selection surviving a `refresh()`).

Not agent-visible (no Bridge API/DSL change), so no tempui changelog
entry, matching every prior item on this widget.

## Step-by-step

1. Add the `QAbstractItemView`/`QHeaderView`/`QSlider`/`QTableWidget`/
   `QTableWidgetItem` and `QAudioOutput`/`QVideoSink` imports.
2. Add `_VideoSurface` (copied from `video_player`/`video_preview`).
3. Add `_DetailMediaViewer` (`set_file(path, label)`, `clear(message)`,
   transport row, captured-resources teardown).
4. Replace `self._legend`/`self._readout` wiring in
   `VideoTimelineWidget.__init__` with the caption label + table +
   viewer + `detail_row` layout; update the outer layout's stretch
   factors.
5. Rewrite `_update_readout` into `_row_for_kind` (per-kind lookup,
   returns `(kind, details, start_text, duration_text, path)`),
   `_set_detail_rows` (selection-preserving table rebuild), and
   `_update_detail_panel` (the caption + the four rows); update every
   call site (`_on_query`, `refresh()`, `_on_duration_known`). Remove
   `_on_readout_link` (no longer reachable).
6. Update the module docstring's now-stale "no preview/playback"
   sentence.
7. Update `tests/verify/verify_video_timeline_widget.py` for the new
   attribute names and behavior; add a check for selection surviving a
   `refresh()`.
8. Run the updated verify script, then the full `tests/verify/` suite.
