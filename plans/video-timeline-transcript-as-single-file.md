# Video Timeline: conceptualize transcript as a single file (TODO `e16114d`) -- COMPLETED, but see Status

## Status

Implemented and verified headlessly: `verify_video_timeline_widget.py`
grew from 111 to 120 checks. Full `tests/verify/` suite (272
non-`disabled_` scripts) re-run clean.

**Live verification was not done** -- rendering/visual confirmation of
the ruler's new half-opacity full-span bar, and watching the embedded
viewer's highlight scroll into view, needs a real display; the placed
instance (`28c96d12`) will show `[STALE]` from this edit. Ask the user
to click it to rebuild and look.

## Summary

Requested directly by the user: redo how the Video Timeline widget
shows transcripts. Today (before this change) a transcript track was
painted and detailed strictly as a set of individual phrases
(segments) -- no continuous bar for the file itself, and the detail
table's own Details column showed the raw phrase text rather than
identifying the file the way every other kind's row does. Three
concrete changes, all from "conceptualize the transcript first as a
single file, like the others":

1. **Ruler painting**: the transcript track's own full
   `start_ms..end_ms` span (already resolved immediately -- `Track`'s
   own docstring) now gets the same bar treatment every other kind's
   track gets, just at 50% opacity so it reads as a backdrop; each
   individual phrase is still overlaid on top at full opacity with its
   own words, exactly as before.
2. **Detail table**: the Details column for a transcript row is now
   `name@time` -- the session identified the same way a file-kind row
   names its own file, qualified by the active phrase's own time --
   instead of the phrase's literal text.
3. **Embedded viewer**: a transcript row has no file to hand to
   `_DetailMediaViewer.set_file()`. It now shows the *whole* session's
   transcript text (every phrase, each its own timestamped line) with
   the phrase active at the query point highlighted and scrolled into
   view, instead of unconditionally clearing with "No media file for
   Transcript at this time."

## Design decisions

1. **`DetailRow` dataclass replaces the bare 5-tuple `_row_for_kind`
   used to return.** Needed because a transcript row now carries more
   than `path` ever did: the row's *whole* segments tuple (for the
   viewer's full-text display) and which one is active (for
   highlighting it). A typed class reads better than a 7-element tuple
   with half its fields `None` depending on kind. `path: Path | None =
   None` -- **unquoted** (`LEARNINGS.md`'s own entry on this: a quoted
   dataclass field annotation containing anything other than a bare
   dotted name crashes `@dataclass` itself in this project's widget
   -loading path, since `desk.shell.python_widget` never registers a
   `kind: "python"` widget's module in `sys.modules`). Hit this
   directly while writing the change -- confirmed the crash, then the
   fix, against the real widget-loading path
   (`tests/verify/verify_video_timeline_widget.py`'s own
   `importlib.util.spec_from_file_location` load, which reproduces it,
   unlike a normal `import`).
2. **The ruler's existing per-segment solid-fill loop is unchanged --
   only a new full-span fill is added before it**, using `QColor(color)`
   (a copy) with `setAlpha(128)`, not `color.setAlpha(128)` (a mutation
   of the shared per-kind `QColor` that the very next full-opacity
   `fillRect(bar, color)` call for each segment would otherwise also
   pick up).
3. **The embedded viewer's transport (play/slider/time) is disabled,
   not hidden, for a transcript row** -- same posture `clear()` already
   uses for "nothing to show," rather than restructuring the layout
   per-kind.
4. **Not changing the Start/Duration columns for a transcript row.**
   They still reflect the active *phrase's* own start/duration (as
   before), not the whole file's -- the user's own wording singled out
   the Details column ("the detail should be a filename@time"); Start/
   Duration's semantics weren't called out, so left alone rather than
   guessed at.
5. **Not changing when a transcript row counts as "(none)."** Still
   based on whether a segment covers the exact query point
   (`segment_covering`), same as before -- a query point that falls
   within the file's overall span but between two phrases still shows
   "(none)" and clears the viewer, rather than inventing a third state
   ("file active, no phrase") nobody asked for.

## Changes (`desk_widgets/video_timeline/widget.py`)

- `DetailRow` (new dataclass, near `Track`): `kind, details, start_text,
  duration_text, path=None, transcript_segments=(), transcript_highlight
  =None`.
- `_TimelineRuler.paintEvent`: transcript branch now fills the track's
  full span at alpha 128 before the existing per-segment solid-fill
  loop.
- `_DetailMediaViewer`: new `_transcript_view` (`QPlainTextEdit`,
  read-only, selectable -- content, not a label) as `_media_stack`
  index 2. New `set_transcript(segments, highlight, label)` and
  `_highlight_transcript_line(line_index)` (the latter builds a
  `QTextEdit.ExtraSelection`, sets its cursor's background, and calls
  `ensureCursorVisible()`). `clear()` now also clears the transcript
  view and its extra selections, and resets to page 0.
- `_row_for_kind`: returns a `DetailRow`; transcript branch's `details`
  is now `f"{track.entry.name}@{start_text}"` instead of
  `segment.text`, and carries `transcript_segments=track.segments`,
  `transcript_highlight=segment`.
- `_set_detail_rows`/`_on_detail_row_selected`: `self._detail_paths`
  renamed `self._detail_rows: list[DetailRow]`; selection dispatches to
  `_viewer.set_transcript(...)` for a transcript row with a covering
  phrase, `_viewer.set_file(...)` for a file-kind row with a path,
  `_viewer.clear(...)` otherwise -- same three-way shape the old
  `path is not None` check used, just keyed off the richer `DetailRow`.

## Verification

- Extended `verify_video_timeline_widget.py`:
  - Details-column format check updated from the raw phrase text to
    `name@time`.
  - Selecting a transcript row with a real covering phrase calls the
    (mocked) `set_transcript` with the track's own `segments` tuple,
    the matching `Segment`, and the same `name@time` label the table
    cell shows.
  - Direct, isolated `_DetailMediaViewer.set_transcript(...)` checks:
    switches to the transcript page, sets the label, disables
    play/slider, shows *both* phrases' text (not just the queried
    one), highlights exactly one line (via `extraSelections()`) whose
    selected text is the queried phrase and not the other one.
    `clear()` drops the highlight and returns to the video-surface
    page.
  - The pre-existing "selecting a transcript row (no file) clears the
    viewer" check (at a query point with no covering phrase) still
    passes unchanged -- confirms the new behavior only kicks in when a
    phrase actually covers the point.
- Full `tests/verify/` suite re-run clean.
