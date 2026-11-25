# Video Timeline viewer sync bugs: investigation (TODO `5b2daf2`)

## Status

**Investigation only -- no fixes applied**, per the user's own explicit
request ("investigate all of them before making any fixes"). This
plan documents root-cause findings for all four bugs and, for each,
how confident that finding is and what's left to confirm. The next
step is for the user (or a follow-up TODO item once prioritized) to
decide which fix(es) to proceed with -- this plan doesn't propose a
specific implementation for any of them, only diagnoses.

## The four bugs, as filed

(a) Selecting a word/phrase in the transcript (not just a bare click)
    should sync the same way clicking it does. For now: the earliest
    time among what's selected is the point to sync to.
(b) Clicking different points in time in the transcript doesn't
    always move the playhead in a reasonable direction.
(c) Clicking on/near a peak in a waveform doesn't always sync to that
    point -- sometimes noticeably off.
(d) The embedded viewer's own slider doesn't seem scaled properly; it
    moves off the end.

## (b) Transcript click-direction bug -- CONFIRMED, reproduced directly

**Root cause**: `_TranscriptToken.start_ms`/`end_ms` ranges are
inclusive at *both* ends (`_DetailMediaViewer.highlight_at`:
`t.start_ms <= ms <= t.end_ms`). Two tokens that touch at a shared
boundary timestamp -- entirely normal for continuous speech, since
whisper's own adjacent sub-chunks (`desk.transcript_pool.Part`) are
commonly stamped with one ending exactly where the next begins -- both
satisfy that check for `ms` equal to the shared boundary. `next()`'s
first-match-wins semantics then always resolves the tie toward
whichever token comes *first* in `self._tokens` (chronologically
earlier), regardless of which one the user actually clicked.

Concretely: click word B (starts at `ms=1000`, right where word A
ends) -> `_on_transcript_clicked` highlights B correctly, immediately,
and emits `playhead_time_requested(1000)` -> this round-trips through
`VideoTimelineWidget._on_query(1000)` ->
`_sync_viewer_to_query(1000)` -> (same transcript file, so)
`_load_row_into_viewer`'s reseek-only branch -> `self._viewer
.highlight_at(1000)` -> re-searches `self._tokens` for whichever one
covers `ms=1000` -- finds token A first (its own range is `[0, 1000]`,
also satisfied) and highlights *that* instead, silently reverting the
user's own click a moment later. This is exactly "doesn't always move
... in a reasonable direction": the highlight visibly snaps backward
to the previous word right after a forward click, whenever the clicked
word happens to start exactly where the previous one ends.

**Reproduced directly** (no GUI/live session needed -- pure
`_DetailMediaViewer` construction, offscreen):

```python
part_a = transcript_pool.Part(text="hello", start_ms=0, end_ms=1000)
part_b = transcript_pool.Part(text="world", start_ms=1000, end_ms=2000)  # touches part_a's own end exactly
seg = transcript_pool.Segment(..., parts=(part_a, part_b))
viewer = module._DetailMediaViewer()
viewer.set_transcript((seg,), 0, "...")
tok_b = viewer._tokens[1]
viewer._on_transcript_clicked(tok_b.char_start)
# -> highlighted text is "world" (correct)
viewer.highlight_at(tok_b.start_ms)
# -> highlighted text is "hello" (BUG: snapped back to the previous word)
```

This confirms the mechanism exactly; a fix (not applied here) would
need a tie-break rule for touching boundaries -- e.g. treat ranges as
half-open (`start_ms <= ms < end_ms`, with the *last* token's own
range inclusive at its end) so a shared boundary belongs to exactly
one token, not both.

## (a) Transcript selection -- feature gap, not a hidden bug

`_ClickableTranscriptView` (the `QPlainTextEdit` subclass backing the
transcript pane) only overrides `mousePressEvent`: it calls
`super().mousePressEvent(event)` (so normal text selection/cursor
behavior still happens) and then unconditionally emits
`position_clicked` with the character offset *at the press point*.
Nothing in this widget listens for `selectionChanged`, handles
`mouseReleaseEvent` to read back the final selection, or reacts to a
keyboard-driven selection (Shift+Arrow, double-click-to-select-a-word
extended by a further shift-click, etc.). So today:

- A plain click already "works" (it's the only thing wired up at all).
- A click-and-drag to select a phrase only ever reports the *press*
  position, not the final selection -- if the user drags backward
  (presses on a later word, drags left to an earlier one), the
  reported position is the later (press) point, not the earlier one
  actually selected, which is the opposite of what's being asked for.
- Double-click-to-select-a-word happens to "accidentally" work (the
  second press of a double-click fires at the same position the word
  selection lands on), but a drag-extended or keyboard-extended
  selection has no equivalent handling at all.

**Not a hidden bug to root-cause** -- the user's own message already
states the desired behavior directly: "selecting a word/phrase...
should be the same as clicking on it; for now, the earliest time
selected is the point in time that should be synced." The fix
direction (not implemented here) is to additionally react to
`QPlainTextEdit`'s own selection state (most likely `selectionChanged`,
or `mouseReleaseEvent` for the mouse-drag case plus keyboard event
handling for Shift+Arrow) and compute the earliest token whose
character range overlaps the current `textCursor().selectionStart()`/
`selectionEnd()` span, rather than only ever looking at a single press
point.

## (c) Waveform click-to-sync precision -- plausible, reasoned, not live-confirmed

Checked the pixel<->ms mapping itself first, since that's the kind of
thing that's often an off-by-one: it isn't. `_WaveformView.paintEvent`
draws peak `i`'s line at `x = i * (width / len(peaks))`; `_ms_at_x`
maps a click at pixel `x` to `ms = (x / width) * duration`. Composing
them: clicking exactly on peak `i`'s own drawn line maps to `ms = i /
len(peaks) * duration` -- precisely that bucket's own *start* time,
consistently on both the paint side and the click side. No mismatch
there.

The more likely explanation is a resolution/granularity property of
the bucketed representation itself, not a coordinate bug: a bucket's
peak *value* (height) is the loudest sample found anywhere across that
bucket's own time span (or, since TODO `27cd3ad`'s own read cap, across
a bounded leading window of it) -- but it's drawn, and seeks to, that
bucket's *start*, not the true timestamp of whichever sample inside it
was actually loudest. For a short/zoomed-in file this is imperceptible
(each bucket spans very little time), but for a longer file or a
coarser view, each bucket can span a meaningfully long real-world
span -- clicking a visually tall spike can seek noticeably earlier
than the sound it represents, if that sound actually occurred later
within the bucket's own span.

Checked whether TODO `27cd3ad`'s own read-cap change could be the
direct cause: it isn't, on its own -- the cap changes which sample
*within* a bucket produces the displayed peak value, not which bucket
a given pixel maps to for seeking, so the seek-granularity issue above
predates that change and would exist even without it (the cap just
means the *examined* sample is drawn from an even narrower leading
slice of an already-coarse bucket, which could make the effect more
pronounced for a long file specifically, without being the root cause
by itself).

**Needs live confirmation**: this is a reasoned hypothesis from reading
the code, not something verified against a real waveform and real
clicks (this repo's own headless test convention can't exercise real
audio playback or real mouse interaction under the Workspace Canvas's
own zoom either). Worth checking live before deciding on a fix (e.g.
"seek to the actual timestamp of the loudest sample" vs. "accept the
bucket's own start as its granularity and don't call it a bug past
some reasonable resolution").

## (d) Viewer slider scaling -- leading hypothesis, not live-confirmed

Checked for a logic-level bug first and didn't find one: `QSlider`'s
own range (`setRange(0, duration_ms)`) is well within 32-bit `int`
range for any realistic recording (even hours long), values are
clamped automatically by Qt on `setValue()`, and the
drag/live-seek/release handlers (`_on_slider_pressed`/
`_on_seek_requested`/`_on_slider_released`) don't do anything that
could push a value outside the slider's own declared range.

The leading candidate instead is a category of bug this project has
already hit and documented before: a **native control's own
handle-position math desyncing from its visual position once embedded
in the Workspace Canvas's own zoom transform** --
`LEARNINGS.md`'s combo-box popup-placement investigation, and
`python-widget-conventions.md`'s own warning that a native `QComboBox`
scales oddly and a native `QTreeView`'s expand/collapse arrows detach
from their rows under this exact embedding model. `QSlider` is the one
remaining *native* (not custom-painted) control in this viewer --
`_WaveformView` and `_TimelineRuler` both already sidestep this
category of bug entirely by painting themselves with a plain
`QPainter`, the same reasoning their own docstrings already give for
why. A native slider's own handle-drag hit-testing and rendering are
provided by the platform style, which has no notion of the canvas's
own pan/zoom -- exactly the shape of mismatch already confirmed for
`QComboBox`.

TODO `dd10108`'s own `self._slider.setMaximumHeight(18)` (added to fix
a *different*, already-filed complaint -- the handle's own circular
part being visually obscured by the newly-added Sync Timeline button)
is a plausible aggravating factor on top of that: shrinking a native
control below its style's own comfortable height can change how that
style computes/renders the handle, and could make a pre-existing,
previously-subtle zoom desync more visible. Not treated as the sole
cause, since the underlying native-control-under-zoom category
predates that change and affects other native controls in this project
regardless of their size.

**Needs live confirmation** (this is squarely the kind of bug
`LEARNINGS.md`'s own combo-box entry says a passing headless check or
geometry getter can't catch -- it was only confirmed there via real
screen pixels/live interaction). If confirmed, the likely eventual
fix direction is replacing the native `QSlider` with a custom-painted
equivalent -- the same migration `PaintedComboBox` already made for
exactly this reason -- rather than tuning the native one further.

## What wasn't done (deliberately)

- No code changes to `desk_widgets/video_timeline/widget.py` for any
  of the four bugs.
- No live/visual verification attempted for (c) or (d) -- both are
  flagged above as needing it before a fix is designed, not just
  implemented.
- No new TODO items spun off for the fixes themselves yet; that's a
  decision for whoever prioritizes next, once this investigation is
  reviewed.
