# Persisted paths are project-relative (COMPLETED) -- TODO d16c5eb

## Summary
Built-in widgets that save a file path in their widget-local storage must
store it relative to the current Desk's directory when it is inside the
project, so `.desk` files stay portable between checkouts and machines.

## Inventory (step 1)
Every `get_widget_local_storage` in `widgets/*/widget.py` and every
`kind: "html"` built-in:
- Path-valued: `markdown`, `editor`, `git_diff` (`{"path": ...}`).
- Not path-valued: `job_runner`, `desk_proc_runner` (status/detail),
  `claude_desk` (model/permission mode), `event_recorder` (recorded
  groups), `stack` (titles/notes), `scratch` (set only), `side_by_side`
  (delegates to its children, so it is covered by them).
- No built-in `kind: "html"` widget uses saved state. `markdown_old_basic`
  no longer exists.
- Widgets with no persisted state (`console`, `image_viewer`,
  `svg_editor`, `sheet`, `project_files`, ...) store nothing.

## Rule (step 2)
Inside the project: stored relative, POSIX form. Outside the project: stored
as-is (absolute); those widgets already show `[EXTERNAL]`, and refusing or
warning would lose the user's open file for no gain.

## Implementation (step 3)
`src/desk/persisted_path.py` gains `persist_path()`; `resolve_persisted_path()`
resolves relative values against `current_context.get_current_desk_directory()`
(set before any widget is placed) and still accepts old absolute values, which
are re-saved relative by the next save. The three widgets use the pair.

## Verification (step 4)
`tests/verify/verify_persisted_paths_project_relative.py`: helper behavior plus,
per widget, legacy absolute restore -> relative re-save, round trip, outside
path kept absolute.

Not agent-visible (no documented state format changed): no changelog entry.
