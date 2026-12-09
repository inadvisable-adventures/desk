# Video Timeline: Sync Timeline button + two-way position sync (TODO `5c6110a`) -- COMPLETED, but see Status

## Status

Implemented and verified headlessly: `verify_video_timeline_widget.py`
grew from 120 to 139 checks. Full `tests/verify/` suite (272
non-`disabled_` scripts) re-run clean.

**Live verification was not done** -- actually dragging/clicking in a
real session (watching the timeline move when "Sync Timeline" is
clicked, watching the viewer reseek as the timeline is dragged,
clicking a transcript word) needs a real display; the placed instance
(`28c96d12`) will show `[STALE]` from this edit.

## Summary

Requested directly by the user, three related asks for the Video
Timeline widget's embedded player (`_DetailMediaViewer`):

1. A **"Sync Timeline" button** on the player: moves the *timeline*
   position to the same point in time as the viewer's own current
   playback position.
2. The **opposite direction**: when the timeline moves while a media
   file is selected, the viewer's position should update to match
   where it would be on the timeline -- "if the currently selected
   media file is the same file as the new timeline position, there
   should not be any change" (read as: don't *reload* it -- no
   restart/flicker -- just move the position; a genuinely different
   file does load).
3. **The same applies to transcripts**: "playback" is highlighting
   individual words when per-word timing exists
   (`desk.transcript_pool.Segment.parts`), falling back to whole
   phrases otherwise, and clicking a word/phrase selects it and moves
   the (timeline) playhead to it.

## Design decisions

1. **`DetailRow.track` (new field) is the single piece of state that
   makes "same recording" answerable.** It's the active `Track` object
   itself (file-kind or transcript), and `Track` instances are
   long-lived -- cached in `VideoTimelineWidget._cache`, reused across
   `refresh()` -- so identity comparison (`is`) is both correct and
   free, no need to compare paths/session ids by value.
2. **One shared method, `_load_row_into_viewer(r, ms, reseek_only=...)`,
   for both directions.** An explicit row pick
   (`_on_detail_row_selected`, `reseek_only=False`) always does a full
   load (at the query point's own offset -- a deliberate new
   selection, unlike a mere timeline move, so starting it already
   positioned at the current query point is more useful than always
   restarting at 0). A timeline move (`_sync_viewer_to_query`, called
   from `_on_query`, `reseek_only=True`) reseeks/re-highlights in place
   when `r.track is self._viewer_track`, otherwise falls through to
   the same full load.
3. **Two-way wiring all flows through `_on_query`.** A ruler click, the
   viewer's "Sync Timeline" button (`_on_viewer_sync_requested`), and a
   transcript word click (`_viewer.playhead_time_requested`) all land
   there -- so all three re-sync the viewer the same way, and none of
   them can loop back into itself (`seek_to`/`highlight_at`/
   `set_transcript` don't re-emit anything).
4. **The viewer stays "dumb" about absolute time.** It only knows its
   own local position (`current_position_ms()`) or, for a transcript,
   absolute token times (segment/part times already are absolute
   wall-clock ms, no conversion needed) -- `VideoTimelineWidget` is the
   only thing that knows a `Track`'s own `start_ms` offset, so "Sync
   Timeline" emits a bare `sync_requested()` and lets the caller do the
   arithmetic, rather than threading `start_ms` into the viewer.
5. **Word-level highlighting via a `_TranscriptToken` list, built once
   per `set_transcript` call, searched by char-offset (click) or ms
   (highlight).** One token per `Segment.parts` entry when a segment
   has any, the whole segment otherwise -- exactly `segment_covering`'s
   own existing "prefer parts, fall back to the whole segment" rule,
   applied at render time instead of only at "which segment is active"
   time.
6. **`_ClickableTranscriptView(QPlainTextEdit)` is a small subclass,
   not an event filter.** There's nothing else this view needs from a
   click, so overriding `mousePressEvent` directly (and still calling
   `super()` for normal text-view behavior -- selection, cursor
   placement) is simpler than installing a filter.
7. **Hit, then fixed, the exact `pyqtSignal(int)` 32-bit-wraparound
   bug `LEARNINGS.md` already documents** for
   `_TimelineRuler.query_requested`: `playhead_time_requested`
   originally declared `pyqtSignal(int)`; a real epoch-ms value (~1.8
   trillion) silently wrapped to a small positive int instead of
   raising, caught by the very test written to confirm the click
   -to-timeline wiring. Fixed the same way that entry's own fix did:
   `pyqtSignal(object)`.
8. **Not autoplaying, and not changing the Sync Timeline button's
   availability logic beyond "a file is loaded."** It's enabled for
   video/audio, disabled for a transcript or an empty viewer -- a
   transcript has no single continuous position to report.

## Changes (`desk_widgets/video_timeline/widget.py`)

- `DetailRow`: new `track: Track | None = None` field, set in
  `_row_for_kind` for both the file-kind and transcript match
  branches.
- `_TranscriptToken` (new dataclass): `start_ms, end_ms, char_start,
  char_end`.
- `_ClickableTranscriptView(QPlainTextEdit)` (new): `position_clicked
  = pyqtSignal(int)` (a character offset -- always small, `int` is
  fine here), emitted from an overridden `mousePressEvent`.
- `_DetailMediaViewer`:
  - `sync_requested = pyqtSignal()`, `playhead_time_requested =
    pyqtSignal(object)`.
  - New "Sync Timeline" `QPushButton` in the transport row, enabled
    only when a file is loaded (`set_file`), disabled by
    `set_transcript`/`clear`.
  - `seek_to(position_ms)` (plain `setPosition()`, no reload) and
    `current_position_ms()` (`self._player.position()`).
  - `set_transcript(segments, ms, label)` -- `ms`, not a `Segment`
    object, so it can resolve to a specific token (part or whole
    segment) rather than only "which segment." Builds `self._tokens`
    while constructing the display text, then calls `highlight_at(ms)`.
  - `highlight_at(ms)` -- moves the highlight to whichever token
    covers `ms`, without rebuilding `self._tokens` or the text.
  - `_on_transcript_clicked(char_offset)` -- looks up the token at that
    offset, highlights it, emits `playhead_time_requested(token
    .start_ms)`.
- `VideoTimelineWidget`:
  - `self._viewer_track: Track | None` (new state): what's currently
    loaded into the viewer.
  - `self._viewer.sync_requested.connect(self._on_viewer_sync_requested)`,
    `self._viewer.playhead_time_requested.connect(self._on_query)`.
  - `_on_query`: now also calls `self._sync_viewer_to_query(ms)` after
    rebuilding the detail panel.
  - `_on_viewer_sync_requested` (new): `self._on_query(self
    ._viewer_track.start_ms + self._viewer.current_position_ms())`,
    a no-op if nothing's loaded or it's a transcript.
  - `_sync_viewer_to_query` (new) / `_load_row_into_viewer` (new, see
    "Design decisions" #2 above) / `_on_detail_row_selected` (rewritten
    to call the shared helper).

## Verification

- Extended `verify_video_timeline_widget.py`:
  - Moving the timeline within the currently-selected recording's own
    span reseeks (`seek_to`), doesn't reload (`set_file` not called
    again), and `_viewer_track` identity is unchanged.
  - Moving it to a point covered by a genuinely different recording
    (a fresh fixture, `screen3` -- `screen2` itself gets `unlink()`ed
    elsewhere in this same script) reloads (`set_file` called) and
    `_viewer_track` switches.
  - "Sync Timeline" computes `track.start_ms + current_position_ms()`
    correctly, and is a no-op when the tracked row is a transcript.
  - A transcript word click (`playhead_time_requested.emit(...)`)
    moves `_query_ms` to that exact (large, epoch-ms) value -- this is
    the check that caught the `pyqtSignal(int)` wraparound bug.
  - Isolated `_DetailMediaViewer` checks: Sync Timeline button
    enabled/disabled correctly per content kind; `seek_to`/
    `current_position_ms` don't raise; `set_transcript` with a segment
    that has `parts` highlights just the covering word (not the whole
    phrase), falls back to the whole segment for one that doesn't;
    `highlight_at` moves the highlight without rebuilding
    `self._tokens` (checked by list identity) and without itself
    emitting `playhead_time_requested`; clicking a token highlights it
    and reports its own start time; clicking past the end of the text
    is a safe no-op.
- Full `tests/verify/` suite re-run clean.
