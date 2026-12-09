# Video timeline widget: read-only view (TODO `9493c8d`) -- COMPLETED

## Summary

Add a new project widget, `desk_widgets/video_timeline/`, that shows a
single recording's screen video, camera video, standalone audio, and
transcript laid out on one shared horizontal time axis, positioned by
when each was *actually* recorded rather than just listed or
concatenated. Read-only: no slicing/moving pieces (that's TODO
`aa42619`) and no compositing DSL (that's TODO `5e747da`). Picking
which recording to view, previewing it, and seeking are all this item
needs to deliver.

This is the first of the three TODO items from the video-timeline-
widget idea parked (then un-parked) in `PARKINGLOT.md`/`TODO.md`.

## What already exists (no new capture/storage work needed)

Confirmed directly against source, not assumed from the PARKINGLOT
note:

- **No shared "session" id ties a screen file, a camera file, and a
  transcript together.** `RecorderService.start` (`src/desk/
  recorder_service.py:286-316`) stamps each feature independently
  (`time.strftime("%Y%m%d-%H%M%S")` at the moment *that* feature
  starts) into `recordings_dir() / f"{feature}-{stamp}.{ext}"`
  (`screen-*.mp4`, `camera-*.mp4`, `audio-*.wav`). Transcription gets
  its own unrelated id (`new_recording_id`) used only as the
  transcript-pool filename. There is nothing in the data model today
  that says "these four files belong to the same recording session" —
  this widget has to let the user associate them by picking, not by
  looking up a stored link.
- **Exact alignment exists, but as a sidecar, not the filename
  timestamp.** `VideoFeature`/`AudioFeature` (`src/desk/recorder_app/
  features.py:399-428`, `773-805`) write `<output path>.frame0_ms`:
  the epoch-ms wall-clock moment (`int(time.time() * 1000)`) the first
  real frame/sample actually arrived — not file mtime, which can lag
  by an unpredictable amount (permission prompts, encoder startup).
  This sidecar is the thing to read for a track's true start time;
  `src/desk/audio_repair.py:41-49` already relies on it the same way
  for a different purpose. The sidecar may be missing for an older
  recording made before it existed — fall back to file mtime in that
  case and say the alignment is approximate.
- **Transcript timestamps are already true epoch ms, same clock.**
  `src/desk/transcript_pool.py`'s `Segment.start_ms`/`end_ms` (whole
  utterance) and each `Part.start_ms`/`end_ms` (whisper's own finer
  sub-chunks, preferred when non-empty, per that module's own
  docstring) use the identical `time.time()`-derived epoch-ms clock as
  the video/audio sidecars (confirmed: `desk.widget_logs.now_ms()` is
  `time.time_ns() // 1_000_000`, and the recorder app's own
  `_first_frame_ms`/`_first_sample_ms` are `int(time.time() * 1000)`)
  — no conversion needed to place a transcript segment on the same
  axis as a video/audio track.
- **Nothing enumerates "what recordings exist" as an API.**
  `desk_recorder_status` only reports the live app's current feature
  state, not history; `desk_read_transcript` with no `session` lists
  transcript sessions but has no screen/camera/audio equivalent. The
  only existing code that does this scan is `desk_widgets/recordings/
  widget.py`'s private `_scan()`/`Entry` (globs `recordings_dir()` for
  the three file patterns, calls `transcript_pool.list_sessions`,
  sorts by mtime).
- **Video playback in a `kind: "python"` widget is settled, proven
  code, not something to redesign.** `desk_widgets/video_player/
  widget.py` and `desk_widgets/recordings/widget.py` both use a
  `QMediaPlayer` + `QVideoSink` wired to a small `_VideoSurface(QWidget)`
  that paints frames itself via `QPainter`/`fit_rect` — `QVideoWidget`
  is confirmed broken (no frame ever appears) once embedded in the
  Workspace Canvas's `QGraphicsProxyWidget`. Both carry the same
  `QT_MEDIA_BACKEND=darwin` import-time guard and the same
  capture-the-resources-not-self teardown closure, for a confirmed
  FFmpeg-backend close hang (`LEARNINGS.md`). This widget needs the
  same three pieces, verbatim in spirit.
- **No timeline/ruler/scrubber control exists anywhere in the repo.**
  `src/desk/shell/qt_controls/` only has `canvas_popup.py`,
  `painted_branches.py`, `painted_combo.py`. This widget is the first
  thing that needs a multi-track, time-positioned ruler — it has to be
  built from scratch, custom-painted (per `python-widget-conventions.md`'s
  general warning about native controls desyncing from a zoomed
  `QGraphicsProxyWidget`, which applies to anything bespoke here too,
  not just the native-widget cases that doc calls out by name).

## Affected files

- **New:** `desk_widgets/video_timeline/widget.json`,
  `desk_widgets/video_timeline/widget.py`.
- **New:** `src/desk/recording_catalog.py` — extracted from
  `desk_widgets/recordings/widget.py`'s private `_scan()`/`Entry` (see
  "Design decisions" below), so the new widget doesn't hand-roll a
  third copy of the same glob-and-sort logic.
- **Changed:** `desk_widgets/recordings/widget.py` — switch to
  importing `Entry`/`scan` from `desk.recording_catalog` instead of
  its own private copy; behavior unchanged.
- **New:** `tests/verify/verify_video_timeline_widget.py`.
- **New:** `tests/verify/verify_recording_catalog.py` (the extracted
  module's own direct coverage, independent of either widget).
- Not agent-visible (no new Bridge API, MCP tool, or tempui DSL
  surface — a project widget, like `video_player`/`recordings`
  already are), so no tempui changelog entry needed, per
  `development-process.md`.

## Design decisions

1. **"Session" is a UI-time grouping, not a stored concept.** Rather
   than inventing a session abstraction the data model doesn't have
   (and that TODO `5e747da`/`aa42619` may want to define properly once
   there's a real compositing DSL to serve), this widget presents four
   independent pickers — Screen, Camera, Audio, Transcript — each a
   `PaintedComboBox` (per `python-widget-conventions.md`; never a raw
   `QComboBox`) populated from `recording_catalog.scan()`, newest
   first, with a leading "(none)" entry. Any subset can be chosen; the
   timeline draws one track per non-"(none)" pick. This matches what
   the data actually supports today (independent files, aligned only
   by true time) instead of pretending a session link exists.
2. **Extract `desk.recording_catalog` instead of a third hand-rolled
   scan.** `desk_widgets/recordings/widget.py`'s own docstring
   explains *why* its `QMediaPlayer`/`_VideoSurface` boilerplate is
   duplicated rather than imported (widget directories can't import
   each other's modules) — but `_scan()`/`Entry` has no such
   constraint, since `src/desk/` is exactly where shared, non-Qt-widget
   logic already lives (`transcript_pool`, `recorder_service`,
   `audio_repair`). Pulling it out to `src/desk/recording_catalog.py`
   (unchanged behavior) and having both widgets import it avoids a
   third copy of the same glob/sort code and gets this logic its own
   direct test coverage. The `_VideoSurface`/`QMediaPlayer` boilerplate
   stays duplicated in the new widget, matching the existing,
   already-justified precedent — not in scope to change that pattern
   here.
3. **True-start-time resolution, one helper, used per track:**
   `effective_start_ms(entry) -> tuple[int, bool]` (ms, `is_exact`) —
   reads `<path>.frame0_ms` when the entry has a `path` (screen/camera/
   audio) and it exists, else falls back to `entry.timestamp_ms` (file
   mtime, already what `recording_catalog.scan()` computes) with
   `is_exact=False`; a transcript entry's "start" is simply its
   earliest segment's `start_ms` (always exact, same clock, no
   sidecar involved). `is_exact=False` tracks get a visible "~"
   marker in their track label — don't silently present a guess as
   precise.
4. **A track's end time needs real duration, which isn't known until
   the file is opened.** Unlike start time (sidecar or mtime, both
   available instantly), a video/audio track's length is only known
   once `QMediaPlayer.durationChanged` fires after `setSource`. Each
   chosen screen/camera/audio entry therefore gets its own background
   (non-audible, no visible surface needed) `QMediaPlayer` purely to
   learn `duration_ms`; the track draws as "measuring…" until that
   fires, then becomes a fixed bar at `[start_ms, start_ms +
   duration_ms]`. A transcript track's extent is simply
   `[first segment start_ms, last segment end_ms]` — already known
   from `transcript_pool.read_collapsed` with no extra load. Playback
   preview (below) can reuse one of these same players rather than
   opening a second one for the same file.
5. **The ruler/timeline control is local to this widget, not promoted
   to `src/desk/shell/qt_controls/`.** `qt_controls` exists specifically
   to replace a *native* Qt control that misbehaves under canvas zoom
   (`PaintedComboBox` for `QComboBox`, etc.) — this is a bespoke,
   multi-track time visualization with no native counterpart, and TODO
   `aa42619` (the editable follow-up) is explicitly scoped as "on top
   of" this same widget, so the control's natural home is inside
   `desk_widgets/video_timeline/widget.py` where that follow-up will
   extend it directly, not in the shared Desk-wide control library.
   Single-file, matching every existing `desk_widgets/<name>/`
   example's `"entry": "widget.py"` convention (`python_widget.py`
   loads `widget.py` via `importlib.util.spec_from_file_location` as a
   standalone module with no package context, so a sibling importable
   file isn't a drop-in option without extra machinery not already
   proven anywhere in this repo — not worth introducing for one
   widget).
6. **Timeline layout:** a horizontal pixel-per-ms scale fit to the
   union of all chosen tracks' `[start_ms, end_ms]` spans (plus a
   small margin), one row per track (fixed order: Screen, Camera,
   Audio, Transcript — transcript row renders individual segment
   bars, hover/click shows that segment's text, rather than one solid
   bar), a vertical playhead line, and a time-ruler row with a few
   tick labels (`HH:MM:SS`, reusing the `_format_ms`-style helper
   already in `recordings`/`video_player`). Custom-painted
   (`QPainter` in `paintEvent`), consistent with every other
   zoom-embedded custom control in this repo (`painted_branches.py`,
   `_VideoSurface` itself) — not a native-widget composition.
7. **One shared playhead drives every chosen track's preview
   together.** Clicking/dragging anywhere on the ruler sets a single
   `playhead_ms` (absolute epoch ms); each video/audio player seeks to
   `playhead_ms - track_start_ms` (clamped to its own
   `[0, duration_ms]`, and a player whose track doesn't cover that
   point just pauses/shows nothing rather than erroring); the
   transcript panel scrolls to and highlights whichever segment's
   `[start_ms, end_ms]` contains `playhead_ms`. A single "Play"
   button advances the shared playhead at real speed (a `QTimer`
   driving `playhead_ms += elapsed`, not relying on only one player's
   own position signal, since not every track is guaranteed present).
8. **Video preview panes:** two `_VideoSurface` instances side by side
   (Screen, Camera) when both are chosen, collapsing to one or zero
   as applicable — not the `recordings` widget's single-at-a-time
   `QStackedLayout`, since the whole point here is seeing screen *and*
   camera together. Audio has no visual surface (a level/position
   indicator is enough — a thin progress bar is fine, no need for a
   waveform in this first version). Transcript gets its own scrolling
   text panel with the current segment highlighted (bold or
   background tint), reusing `format_time_iso` for any displayed
   timestamps like `recordings`/`video_player` already do.
9. **Widget-local storage:** remember the four picked entries (kind +
   name/session, same shape `recordings/widget.py` already persists
   for its one current selection) so a reload restores the same view;
   don't persist `playhead_ms` (starting paused at the beginning of
   the union span on restore is fine, simpler, and avoids a stale
   mid-seek state after the underlying files may have changed).

## Step-by-step implementation

1. **Extract `src/desk/recording_catalog.py`**: move `Entry`,
   `_RECORDING_GLOBS`, and `_scan` (renamed `scan`, public) out of
   `desk_widgets/recordings/widget.py` verbatim (behavior unchanged).
   Update that widget to `from desk import recording_catalog` and call
   `recording_catalog.scan(service)` / `recording_catalog.Entry`.
2. **`tests/verify/verify_recording_catalog.py`**: direct coverage of
   `scan()` against a temp dir (no service at all → `[]`; files of
   each kind + a transcript session → sorted newest-first; a
   `RecorderError` from either half degrades to just the other half,
   mirroring the existing docstring's stated contract). Re-run
   `verify_recordings_widget.py` unchanged to confirm the refactor
   didn't change that widget's behavior.
3. **`desk_widgets/video_timeline/widget.json`**: `{"name": "Video
   Timeline", "kind": "python", "entry": "widget.py", "capabilities":
   [], "default_size": {"width": 980, "height": 640}}`.
4. **`desk_widgets/video_timeline/widget.py`**, building up in this
   order (each step independently checkable headlessly):
   a. Four `PaintedComboBox` pickers populated from
      `recording_catalog.scan(current_context.get_recorder_service())`,
      filtered per kind, "(none)" first and default; a "Refresh"
      button re-scans (preserving current picks where the entries
      still exist, same pattern `recordings.refresh()` already uses).
   b. `effective_start_ms(entry)` helper (sidecar-or-mtime /
      first-segment-start, per decision 3 above) plus unit-style
      coverage of it directly in the verify script (no Qt needed for
      this part).
   c. Background `QMediaPlayer`s (one per chosen screen/camera/audio
      entry) to learn `duration_ms`; recompute each track's
      `[start_ms, end_ms]` once known; recompute the shared pixel-per-
      ms scale from the current union of spans whenever a pick or a
      duration changes.
   d. The custom-painted ruler/track widget: draws the time axis, one
      row per track with its bar(s) positioned by real time, and the
      playhead line; mouse press/drag on it updates `playhead_ms` and
      calls a single `_seek_to(playhead_ms)` that pushes the new
      position to every present player and the transcript panel.
   e. The two `_VideoSurface` preview panes (Screen/Camera, shown only
      when picked) and the transcript text panel with current-segment
      highlighting, all driven by the same `_seek_to`.
   f. Shared-playhead "Play"/"Pause" transport (the `QTimer`-driven
      advance from decision 7), with the same `QT_MEDIA_BACKEND=darwin`
      import guard and capture-resources-not-self teardown closure
      the other two video widgets already use.
   g. `get_widget_local_storage`/`set_widget_local_storage` for the
      four picks (decision 9).
5. **`tests/verify/verify_video_timeline_widget.py`**: headless
   (`QT_QPA_PLATFORM=offscreen`), modeled on
   `verify_recordings_widget.py` — a real filesystem, a real
   `RecorderService` pointed at a temp dir, real screen/camera/audio
   placeholder files (not necessarily decodable; this test exercises
   scanning, picking, `effective_start_ms` resolution including the
   sidecar-present/sidecar-missing branches, and the pixel-per-ms/
   union-span math) and a real transcript pool with a few segments.
   Assert: pickers populate and default to "(none)"; picking an entry
   with a `.frame0_ms` sidecar uses it over mtime and marks itself
   exact, picking one without falls back to mtime and marks itself
   approximate; the ruler's computed layout (track rects, in test-only
   accessor terms, not pixel-perfect painting) matches the expected
   union span once a fake `durationChanged` is driven by hand (a test
   double / direct signal emission, since no real decodable video is
   available offscreen); clicking the ruler at a given x maps to the
   expected `playhead_ms`; the transcript panel highlights the segment
   containing a given `playhead_ms`; widget-local storage round-trips
   the four picks. No real video decoding or real audible playback is
   asserted — same limitation `verify_recordings_widget.py`/
   `verify_video_player_widget.py` already accept and state plainly.
6. Update `TODO.md`'s `9493c8d` entry with `[planned: video-timeline-
   widget-readonly-view.md]` and commit the plan + `TODO.md` together,
   per `development-process.md`'s Planning workflow, before writing
   any widget code.
7. Implement, run the new verify scripts plus the full
   `tests/verify/` suite, update `LEARNINGS.md` if anything
   surprising turns up (e.g. about `QMediaPlayer` duration timing
   without a visible surface, or ruler hit-testing under canvas zoom),
   mark `9493c8d` `COMPLETED` in `TODO.md` with what actually shipped,
   and commit.

## Explicitly out of scope here

- Slicing or moving any piece on the timeline (TODO `aa42619`).
- Writing, reading, or even naming the video-compositing DSL (TODO
  `5e747da`) — this widget's "session" picks are a UI-only grouping
  with no persisted representation of their own.
- A waveform rendering for the Audio track (a plain position
  indicator is enough for a first, read-only version).
- Grouping heuristics that guess which screen/camera/transcript files
  "belong together" by proximity in time — the four independent
  pickers (decision 1) are the whole mechanism; an auto-suggest could
  be a later, separate improvement if it turns out to matter in
  practice, but isn't needed to satisfy this item's own scope.
