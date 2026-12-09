# Video timeline widget: tool modes, moving ticks, file links, bar previews (TODO `73bf5ee`) -- COMPLETED (video thumbnails not shipped, see Status)

## Status

Shipped: mouse tool modes (Pan / Box Zoom), moving "nice-interval" ruler
ticks, clickable file-name links in the readout, the audio waveform
preview, and transcript truncated-words preview. **Not shipped: the
video first/last-frame thumbnail (decision 5b).** Confirmed directly,
twice, that calling `.play()` on a real `QMediaPlayer` purely to grab
one `QVideoSink` frame is not safe in this environment -- a real
recording either delivered zero frames after several genuinely
-progressing seconds, or segfaulted the whole process outright (see
`LEARNINGS.md`'s own entry on this). The coordination logic
(`VideoTimelineWidget._on_thumbnail_frame`) is implemented and tested
against a synthetic frame, but never wired to a real player; see the
matching `PARKINGLOT.md` item for the leading next-step idea
(a separate-process snapshot).

## Summary

Five user-requested additions to `desk_widgets/video_timeline/`
(revised in TODO `ffe443b`):

1. Two mouse tool modes: **Pan/Zoom** (today's default: drag pans,
   wheel zooms) and **Box Zoom** (drag draws a selection rectangle;
   on release, the view zooms to it; the box itself is never
   persisted/redrawn after release).
2. Explain the `~` marker (answered directly in chat; also made
   self-explanatory in the UI, not just tribal knowledge).
3. Ruler ticks move with pan/zoom instead of sitting at fixed pixel
   positions with only their labels updating.
4. A matched file-kind recording's name in the point-query readout
   becomes a clickable link that opens it in a preview widget.
5. Static, by-type previews drawn inside a bar, only once it's wide
   enough for the content to be legible: a waveform (audio), first/
   last frame (video), truncated words (transcript, already has a
   bar per segment).

## (2) What `~` means, answered directly

A track's start time is normally **exact**: for a file (screen/camera/
audio), it's read from the real `<path>.frame0_ms` sidecar
(`desk.recorder_app.features`' own record of the wall-clock moment
the first real frame/sample arrived); for a transcript, it's always
its own earliest segment's `start_ms`. `~` marks the one case where
that's not available -- an older recording made before DeskRecorder
wrote that sidecar at all -- so the widget falls back to the file's
own mtime instead, which can be off by however long permission prompts
or encoder startup took. It is **not** a general "something's wrong"
marker; it only ever means "this one track's start is a guess, not a
measurement." Fixing the self-explanatory half: add a one-line caption
under the ruler (dismissable-free, just always-present, like the
default readout line) and mention "(approximate start)" in the query
readout for a `~` track, so the symbol isn't the only place this is
ever explained.

## (1) Mouse tool modes

Two toolbar buttons, `Pan` / `Box Zoom`, mutually exclusive
(manual two-button radio, not `QButtonGroup` -- this project has no
existing precedent for it and two buttons don't need the machinery).
`_TimelineRuler.set_tool_mode("pan" | "box_zoom")`.

- **A plain click (below the drag threshold) always queries**,
  regardless of mode -- unchanged from today, in both modes.
- **Pan mode**, past the threshold: today's existing pan-by-drag
  behavior, unchanged.
- **Box Zoom mode**, past the threshold: draws a translucent
  selection rectangle (full row height, horizontal extent only)
  following the drag; on release, sets the view to
  `[x_to_ms(min), x_to_ms(max)]` (clamped to `_MIN_VIEW_SPAN_MS`
  minimum, same clamp zoom already respects), turns off `_auto_fit`
  (same as any other manual view change), and **does not keep the
  box drawn** -- it's a one-shot "zoom to this," not a persisted
  selection, per the user's own words.
- Wheel-zoom keeps working in both modes (the user only described
  Box Zoom as changing what *drag* means, not the wheel).

## (3) Ticks that move with pan/zoom

Today's bug: `tick_count` (5) evenly-spaced *fractions of the current
view* are drawn at the same pixel positions every repaint, with only
each tick's *ms label* changing as the view moves -- so the gridlines
themselves never move, which looks wrong once you're actually
panning/zooming (confirmed exactly the complaint: "fixed positions
with updating labels is confusing").

Fix: ticks live at fixed, "nice" **moments in time**, not fixed
fractions of the view. A small `_nice_tick_interval_ms(view_span_ms)`
picks from a fixed ladder of human intervals (1/2/5/10/15/30s,
1/2/5/10/15/30min, 1/2/3/6/12h, 1/2/7d, ...) targeting roughly 4-10
visible ticks; the first tick is the smallest multiple of that
interval `>= view_start_ms`, then every interval after that `<=
view_end_ms` gets its own line + label via the *unchanged* `ms_to_x`.
Since the ms values themselves don't move, their on-screen position
(via `ms_to_x`, which already reflects the live view) naturally slides
as the view pans/zooms -- standard ruler behavior, no new state needed
beyond the interval-picking function itself.

## (4) Clickable file links in the readout

The point-query readout (`_update_readout`) becomes rich text: a
matched **file-kind** (screen/camera/audio) track's name renders as
`<a href="file://<abs path>">name</a>`; a matched transcript segment's
quoted text stays plain (it has no single file the user would expect
"open" to mean). `QLabel.setTextFormat(Qt.TextFormat.RichText)` +
`linkActivated` connected to a handler that parses the path back out
of the href (`QUrl(href).toLocalFile()`) and opens it via
`desk.shell.current_context.get_centered_widget_opener()` -- already
exists and already does exactly this ("places `widget_id` centered in
the view, `path` passed through to the new instance's own
`set_file`"), called with `widget_id="video_player"` (plays screen/
camera video *and* audio-only files fine -- `video_player`'s own
`set_file` has no kind restriction, only its *Open* file-picker's
filter is video-only). No new `current_context` hook needed -- this
is exactly what one already exists for. `setTextInteractionFlags
(Qt.TextInteractionFlag.LinksAccessibleByMouse)` (not
`NoTextInteraction`) so the link is clickable but the surrounding text
still isn't selectable, keeping `CLAUDE.md`'s "labels aren't
selectable" rule for everything that isn't the link itself. No opener
registered (headless/no live `DeskWindow`) is a silent no-op, not an
error -- same posture the Scratch "Send to agent" button's own hook
check already uses.

## (5) Static bar previews, by type, space-permitting

Each only drawn once the bar's own pixel width clears a legibility
floor (`_PREVIEW_MIN_WIDTH_PX`, same constant for all three -- no
need for per-type tuning yet); below that, today's plain color-fill
bar is all that's shown, unchanged.

- **Audio: a low-res waveform.** `wave` (stdlib, already a dependency
  elsewhere here -- `desk.audio_repair`/`desk.recorder_app.features`
  use it directly, no new dependency) reads the file's own raw PCM
  frames once, downsamples to roughly one bucket per 2px of the bar's
  *current* width (peak amplitude per bucket -- cheap, no numpy
  needed for mono 16-bit PCM: `struct.unpack`/slicing), drawn as a
  thin vertical bar per bucket inside the track's rect. Cached per
  track (keyed by path) the first time it's computed, not recomputed
  every paint; a file that fails to parse as a plain WAV (unlikely
  given `AudioFeature`'s own fixed format, but defensive) just keeps
  the plain color fill, logged, not a crash.
- **Video: first (and last, if there's room) frame.** The *existing*
  duration-probing `QMediaPlayer` for a screen/camera entry already
  has no visible surface -- add one `QVideoSink` to it (still no
  `QAudioOutput`, still never shown on its own) purely to capture a
  frame once, converted to a small cached `QImage` (downscaled once,
  not redrawn full-res every paint) via `desk.geometry.fit_rect` into
  the bar's rect, same "no distortion, centered" scaling
  `image_viewer`/the old playback surfaces already use. First frame:
  `player.play()` immediately after `setSource`, grab the first frame
  `videoFrameChanged` delivers, then `pause()` -- the same
  `QVideoSink` the thumbnail re-wires already did the capture; no
  second player needed. Last frame is optional (explicitly, in the
  user's own words) -- attempted once `duration_ms` is known, by
  seeking back near the end and capturing one more frame from the
  same sink/player; if that doesn't pan out cleanly it's fine to ship
  without it, first-frame is the one that must work.
- **Transcript: truncated words.** Already has one bar per segment
  (not per track) -- `QFontMetrics(painter.font()).elidedText(segment
  .text, Qt.TextElideMode.ElideRight, available_width)` drawn inside
  that segment's own rect once it clears the width floor. No caching
  needed (cheap, computed from data already in memory).

## Affected files

- `desk_widgets/video_timeline/widget.py` (all five).
- `tests/verify/verify_video_timeline_widget.py` (new coverage per
  feature; the existing 38 checks' behavior is unchanged by any of
  this and must still pass).

## Step-by-step

1. Tool-mode toggle buttons + `_TimelineRuler.set_tool_mode`/box-zoom
   drag-and-release handling (decision 1).
2. `_nice_tick_interval_ms` + ruler repaint switched to it (decision 3).
3. `~`-track caption + readout wording (decision 2).
4. Readout rich-text + `linkActivated` + `get_centered_widget_opener`
   wiring (decision 4).
5. Waveform computation/cache + paint (decision 5a).
6. Video thumbnail capture (reusing the duration-probing player) +
   cache + paint (decision 5b).
7. Transcript elided text (decision 5c).
8. Verify: headless coverage for each decision above (tool-mode
   switching and box-zoom math; the nice-interval function directly,
   across several span magnitudes; the readout's link href and the
   opener being called with the right widget_id/path, with and
   without a registered opener; the waveform/thumbnail caches
   populate and are reused, not recomputed, across repaints; elided
   text is only drawn once a segment bar clears the width floor).
   Full `tests/verify/` suite re-run. Live placement against this
   project's own real recordings, same as `ffe443b`/`9493c8d`.
