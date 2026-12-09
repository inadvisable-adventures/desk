# Video timeline widget: all-recordings overview revision (TODO `ffe443b`) -- COMPLETED

## Summary

Revise `desk_widgets/video_timeline/` (built for TODO `9493c8d`) per the
user's own updated spec, given live via a recorded voice note
(`.desk_temp/timecoded-transcripts/rec-1795481466939-18e7.txt`):

> Instead of just showing one of each thing, what I'm actually
> interested in is an overall view of what, where everything is on an
> actual recording timeline... we don't want to have it so that it
> will preview and have a play button and all that kind of stuff...
> the important thing is to be able to see at any given point what is
> showing in each of the things. And we want to be able to zoom and
> pan on the timeline.

Four changes to the shipped widget, in order of how much they touch:

1. **Show every recording, not one pick per kind.** Drop the four
   `PaintedComboBox` pickers; instead, lay out *every* screen/camera/
   audio recording and *every* transcript session that exists as its
   own bar, still grouped into the same four rows.
2. **Remove the playback mode entirely, for now.** No `Play` button,
   no visible decoded video, no shared playhead advancing anything.
   Explicitly deferred ("something we eventually want"), not dropped.
3. **Zoom and pan the timeline itself**, independent of the Workspace
   Canvas's own canvas-level zoom.
4. **A point-query readout**: click (or drag) anywhere on the timeline
   and see what each row's recording is *there* — a hover/query
   cursor, not a playhead.

## What carries over from `9493c8d`, unchanged

- `src/desk/recording_catalog.py` (`Entry`/`scan`) — still the source
  of truth for "what recordings exist."
- `effective_start_ms` (the `.frame0_ms` sidecar, falling back to file
  mtime with an `is_exact` flag) — still how a file-kind track's start
  is resolved.
- The `_SAFE_PX` clamp fix and its live-found lesson (a track whose
  span lies far outside the current view must never reach an
  unclamped pixel coordinate) — more load-bearing than before, now
  that *many* tracks with wildly different real times are shown at
  once by design, not just an unusual combination of picks.
- `Track`/`segment_covering` — reused, see below.

## What's removed

`_VideoSurface`, the two preview panes, `_audio_label`, `_play_button`,
`_play_timer`, `_toggle_play`, `_on_play_tick`, `_seek_to` (the
old playhead-drives-players logic), `_highlight_transcript`'s
`QPlainTextEdit`-based implementation, the four `PaintedComboBox`
pickers and their `_on_pick_changed`/`_teardown_track` machinery, and
the old widget-local storage shape (`picks`). `QAudioOutput` is gone
entirely — nothing plays anything.

## Design decisions

1. **`self._tracks` becomes `dict[str, list[Track]]`** (one list per
   kind), not one `Track` per kind. Rebuilt from `recording_catalog
   .scan()` on `refresh()`.
2. **Duration probing needs no visible surface or audio output at
   all.** The old widget needed a `QVideoSink`/`QAudioOutput` because
   it *played* the file; this one only needs to learn `duration_ms`
   per file-kind entry to size its bar. A bare `QMediaPlayer(self)`
   with `setSource(...)` and a `durationChanged` connection, no sink,
   no output, is enough — lighter weight, and the right one since
   there can now be many of these alive at once (one per screen/
   camera/audio entry), not at most three.
3. **Cache resolved tracks across `refresh()` calls, keyed by `(kind,
   name, session)`.** The 10 s auto-refresh timer carries over
   unchanged, but a full teardown/re-probe of every recording's
   duration every 10 s doesn't scale even at "not a mess"-sized
   recording counts. `refresh()` diffs the new scan against the
   cache: an already-known entry keeps its existing `Track` (and its
   already-resolved `end_ms`, if any) untouched; only a genuinely new
   entry gets a fresh probing `QMediaPlayer`. An entry that's vanished
   (file deleted) drops out and its player (if still probing) is
   stopped/`deleteLater`'d.
4. **The view window (`_view_start_ms`/`_view_end_ms`) is separate
   from the full data extent.** `ms_to_x`/`x_to_ms` scale against the
   *view* window, not `min/max` over every track — that's what makes
   zoom/pan meaningful. Initial view, once at least one track has a
   known span: fit the full data extent (every known `[start_ms,
   end_ms]`, same union logic as before, now across every track
   rather than up to four). A track still "measuring…" (duration
   pending/failed) doesn't block this — same as today, it just
   doesn't contribute an `end_ms` to the union.
5. **Zoom: mouse wheel, centered on the cursor.** Standard
   timeline-zoom UX: the ms under the cursor stays under the cursor
   after zooming. Clamp both directions — never zoom in past some
   minimum visible span (e.g. 1 s: finer doesn't help a human looking
   at a wall of files) and never zoom out past, say, 4x the full data
   extent (unbounded zoom-out is never useful and risks the same
   "astronomically large computed value" class of bug `_SAFE_PX`
   already guards against — clamping the *view window* itself here is
   a second, independent line of defense, not a replacement for the
   pixel-level clamp).
6. **Pan: click-drag, with a press/drag threshold to disambiguate
   from a query click.** On `mousePress`, record the press position
   and the view window at that moment. In `mouseMove`, once the
   cumulative movement exceeds a small pixel threshold (~4px), treat
   the gesture as a pan (shift the view window by the dragged pixel
   delta converted to ms) and suppress the eventual query-click. On
   `mouseRelease`, if the threshold was never crossed, it's a plain
   click: place the query cursor at that ms and update the readout.
   (Simpler than a separate pan-only modifier/button, and matches how
   most timeline/waveform editors already distinguish "click" from
   "drag to pan.")
7. **The point-query readout is a plain label, not a playhead.**
   `segment_covering`-style containment check per row: for
   screen/camera/audio, which track's `[start_ms, end_ms]` contains
   the query point (if any) — name it; for transcript, which
   session's segment (via the existing `segment_covering` helper)
   contains it — show its text. No seeking, no player state, nothing
   to pause/resume. Per `CLAUDE.md`, the readout is a label and so
   stays non-selectable.
8. **Tick labels show real wall-clock date/time, not "elapsed since
   span start."** The old single-session view's `_format_ms(ms -
   span_start)` relative-time ticks stop making sense once the shown
   recordings can span many separate days — ticks now use
   `format_time_iso`-style absolute timestamps (date only when the
   view spans more than a day, else just `HH:MM`), matching the
   user's "doesn't need to be by milliseconds" -- coarse, human-
   readable, not a stopwatch.
9. **Widget-local storage persists the view window**
   (`view_start_ms`/`view_end_ms`), not "picks" (there are none
   anymore). Missing/invalid on restore (e.g. no tracks resolved yet)
   falls back to "fit everything," same as a fresh placement.

## Affected files

- **Rewritten:** `desk_widgets/video_timeline/widget.py` (same file,
  substantially different widget).
- **Rewritten:** `tests/verify/verify_video_timeline_widget.py` (the
  picker-based checks no longer apply; new coverage for multi-track
  scanning/caching, zoom/pan math, and the query-point readout). Keep
  the subprocess-based `_SAFE_PX` regression test's *spirit* (a crash
  -safety check belongs here more than ever, given many-track-at-once
  is now the normal case, not an edge case) — rewritten against the
  new view-window model rather than deleted.
- No change to `src/desk/recording_catalog.py` or `effective_start_ms`.
- Not agent-visible, so no tempui changelog entry (unchanged from
  `9493c8d`).

## Step-by-step implementation

1. Replace `_TimelineRuler`'s per-track-dict model with
   `dict[str, list[Track]]`, add `_view_start_ms`/`_view_end_ms`
   (separate from the data-extent union), `ms_to_x`/`x_to_ms` against
   the view window, and the `_SAFE_PX` clamp (unchanged mechanism,
   reapplied to the new math).
2. Wheel-zoom and press/drag-threshold pan on `_TimelineRuler`, per
   decisions 5–6. A `view_changed` signal so the owning widget can
   persist it to widget-local storage.
3. A `query_requested(ms)` signal (renamed from the old
   `playhead_moved`) fired only on a real click (not a pan-drag),
   per decision 6.
4. Drop the pickers, preview panes, transport controls, and transcript
   text panel from `VideoTimelineWidget`; add the scan-and-cache
   `refresh()` (decision 3), the lightweight duration-probing
   `QMediaPlayer` wiring (decision 2), and the point-query readout
   label (decision 7) wired to the ruler's `query_requested`.
5. Widget-local storage: view window only (decision 9).
6. Rewrite `verify_video_timeline_widget.py`: multi-entry scanning and
   caching across a simulated `refresh()`, `effective_start_ms`
   exact/approximate resolution (unchanged, still worth covering
   directly), zoom-centered-on-cursor math, pan math and its
   click-vs-drag threshold, the query readout's containment logic for
   both a file-kind track and a transcript segment, widget-local
   storage round-tripping the view window, and the `_SAFE_PX`-style
   crash-safety subprocess repro updated for the new model (many
   tracks at wildly different times is now the default case to check,
   not a constructed edge case).
7. Update `TODO.md`: add `[planned: video-timeline-widget-overview-
   revision.md]` to `ffe443b` now; mark it `COMPLETED` with what
   shipped once implemented and verified (headless, and live against
   this project's own real recordings the same way `9493c8d` was).

## Explicitly out of scope here (per the user's own words)

- Any preview/playback UI ("something we eventually want" — a later,
  separate item when it's actually wanted).
- Slicing/moving pieces (TODO `aa42619`) and the compositing DSL (TODO
  `5e747da`) — unaffected by this revision beyond whatever `aa42619`'s
  own plan ends up needing to say about building on an overview-of-
  everything view rather than a single-session one; not pre-designed
  here.
- Virtualization/pagination for a very large recording count — the
  user's own words rule this out as a near-term concern.
