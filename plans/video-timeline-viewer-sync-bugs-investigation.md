# Video Timeline viewer sync bugs: investigation + fixes (TODO `5b2daf2`) -- COMPLETED, but see Status

## Status

Investigated first (no fixes), then picked back up on direct request
and implemented all four. Verified headlessly: `verify_audio_waveform
.py` grew from 12 to 16 checks; `verify_video_timeline_widget.py` grew
from 167 to 175; `verify_recordings_widget.py` grew from 38 to 40. Full
`tests/verify/` suite re-run clean (see the commit for the exact
count).

**Live verification was not done** for (c) or (d) specifically --
both were flagged during investigation as needing real visual/
interaction confirmation, which this session still can't provide. The
fixes for both are nonetheless principled, not guesses: (c) is now
provably correct for the exact mechanism identified (a direct test
proves a peak buried mid-bucket reports its own real timestamp, not
the bucket's start); (d) replaces the one remaining native control in
this viewer with a custom-painted equivalent, the same fix this
project already made for the analogous `QComboBox` bug, so the whole
category of "native control desyncs from the canvas's own zoom" no
longer applies to it regardless of how it looked before. Ask the user
to click the placed instance's `[STALE]` badge and confirm all four
live: select overlapping/touching words, drag-select a phrase, click
near a few different waveform peaks, and watch the new seek bar's own
handle at both ends of playback.

What follows is the original investigation (unchanged), with a new
"Implementation" subsection added under each bug.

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

### Implementation

New module-level `_token_covering(tokens, ms)`: half-open
(`start_ms <= ms < end_ms`) for every token except the very last one
in the list, whose own end stays inclusive (so clicking exactly at the
end of the transcript still matches something). `highlight_at` now
calls this instead of a bare `next()` scan. Re-ran the exact repro
from the investigation above against the fix: clicking "world" now
stays highlighted as "world" through the round-trip (previously
reverted to "hello"). Deliberately left `segment_covering` (a
different, pre-existing function with the same theoretical class of
boundary-tie issue, used for the detail table's own Start/Duration
columns) unchanged -- it wasn't the mechanism reproduced here, and
touching it risks a different, not-yet-reported surface; worth its
own look if it's ever actually observed misbehaving.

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

### Implementation

`_ClickableTranscriptView` now also hooks `selectionChanged`, emitting
a new `selection_changed_at(char_offset)` with `textCursor()
.selectionStart()` whenever the selection is non-empty. `selectionStart
()` is already defined by Qt to be the lower of the selection's own two
ends regardless of which direction it was made in, so this is "the
earliest point selected" with zero extra min/max logic needed, and it
covers every way Qt's own text editing already lets a selection
change -- a mouse drag (either direction), double-click-to-select-a
-word, Shift+Arrow -- for free, with no separate handling of each
input method. `_DetailMediaViewer` wires both `position_clicked` (the
existing plain-click signal) and the new `selection_changed_at` to the
same `_on_transcript_clicked` handler.

Hit one real bug while wiring this up, not just in the investigation:
`_highlight_token`'s own `setTextCursor(cursor)` call (to visually
select and scroll to a token) *itself* fires `selectionChanged`, which
fed straight back into the new handler and recursed until
`RecursionError`. Fixed with a small re-entrancy guard
(`_ClickableTranscriptView.set_highlight_cursor`, a
`_programmatic_selection` flag) so a *programmatic* selection change
never re-emits `selection_changed_at`. Confirmed directly: a
synthetic drag-selection spanning "world" and "foo" (two later words)
reports the earlier one's own start time, matching the user's own
spec exactly.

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

### Implementation

Went with "seek to the actual timestamp of the loudest sample" --
`desk.audio_waveform.compute_peaks` now returns a `Peak(value,
offset_ms)` per bucket instead of a bare `float`, where `offset_ms` is
the real, absolute-within-the-file timestamp of whichever sample
produced `value` (found via `max(range(len(samples)), key=...)`
instead of just `max(abs(s) for s in samples)`). Both `_WaveformView`
copies (`desk_widgets/video_timeline/widget.py` and
`desk_widgets/recordings/widget.py`'s own duplicate -- this function
is shared by both, so the API change touches both call sites) now
paint each spike at its own `offset_ms`-derived x position instead of
`bucket_index * bucket_width`, and `_ms_at_x` snaps a click to the
clicked bucket's own `offset_ms` instead of linearly interpolating.
The ruler's own per-track waveform bars (`_paint_waveform`) get the
same treatment, via `self.ms_to_x(track.start_ms + peak.offset_ms)`,
for visual consistency with the viewer (not strictly required by the
bug report, since ruler bars aren't click-to-seek, but cheap once the
unpacking changed anyway).

Directly proved this fixes the identified mechanism (not just "doesn't
crash"): a synthetic file with a single loud sample buried dead-center
in an otherwise-quiet bucket reports that exact sample's own timestamp,
not the bucket's start (`verify_audio_waveform.py`'s "a peak buried in
the middle of a bucket..." check). What's still unconfirmed is whether
this was the *only* source of "noticeably off" -- it's the one
concrete mechanism the investigation found and ruled nothing else out
(the coordinate math itself was already exact), so it's the right fix
for what's known, with the live-confirmation gap being "is there
anything else," not "is this wrong."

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

### Implementation

Went straight to that fix direction rather than tuning the native
control further: new `_PaintedSeekBar(QWidget)` (`desk_widgets/
video_timeline/widget.py` only -- `desk_widgets/recordings/widget.py`
still uses a plain `QSlider` for its own, unrelated player and wasn't
reported) replaces `self._slider` entirely. Same shape `_WaveformView`
already uses: a plain `QPainter` groove/fill/handle, `mousePressEvent`/
`mouseMoveEvent`/`mouseReleaseEvent` driving `seek_requested(ms)`
(continuous, like the old `sliderMoved`) plus `drag_started`/
`drag_released` (replacing `sliderPressed`/`sliderReleased`, needed
because this widget has no separate native "value" to read back on
release -- the last live `seek_requested` during the drag already set
it). `set_duration`/`set_position` replace `setRange`/`setValue`;
`setEnabled`/`isEnabled` are unchanged, inherited straight from
`QWidget`.

This removes the whole *category* of bug regardless of exactly how it
manifested before (handle-position math that has no notion of the
canvas's own zoom, same as the now-fixed `QComboBox` case) -- not a
guess at which specific symptom was "the" bug, since there wasn't a
live session available to pin that down more precisely.

## What was implemented

All four: (a) and (b) in `_ClickableTranscriptView`/`_TranscriptToken`
-adjacent code (`_token_covering`, `selection_changed_at`); (c) in
`desk.audio_waveform.compute_peaks` (now returns `Peak(value,
offset_ms)`) plus both `_WaveformView` copies; (d) in a new
`_PaintedSeekBar` replacing `_DetailMediaViewer`'s own `QSlider`. See
each bug's own "Implementation" subsection above for specifics.

## What's still not done

- Live/visual confirmation for (c) and (d) -- see each one's own
  Implementation note above for why the fixes are principled rather
  than guesses even without it.
- `segment_covering`'s own analogous touching-boundary tie-break (see
  (b)'s Implementation note) -- a different function, not the
  mechanism actually reproduced, left alone to avoid scope creep into
  an unreported surface.
