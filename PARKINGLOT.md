# Parking Lot

This file captures thoughts and TODO items that arise during work on other things, to be revisited later. Items here are not prioritized or planned — they are reminders to come back to something. When ready to act on an item, move it to `TODO.md` and remove it from here.

## Items

- **Agent-synthesized input events, scoped to a user-approved widget instance**

  From `../FEEDBACK/FEEDBACK-DESK-visual-debugging-techniques-for-widget-geometry-bugs-2026-10-09-1606.md`
  (TODO `b9c7828`). The feedback's request: there is no documented way
  for an agent to *synthesize* a pointer/keyboard event against a placed
  widget instance -- only to observe one via screenshot after a human
  produces it. The visual-debugging loop therefore still needs the user
  to move the mouse before every screenshot is informative. It suggested
  a `deskproc`-style `synthesize_pointer_event(instance_id, ...)` (scoped
  the way `deskproc.screenshot_widget` is) so an agent can drive the
  interaction *and* observe the result with no human in the loop.

  **Safety constraint (decided with the user, overrides the feedback's
  "no-sandboxing" framing):** letting an agent click in Desk in general
  is unacceptable. Claude's own permission and question prompts are
  widgets on the canvas, so general input injection would let an agent
  approve its own permission requests. Instead, synthetic events are
  scoped to particular widget instances, and each grant needs the user's
  explicit permission **per agent, per widget instance, per Desk
  session**. The grant is held in memory only: never written to disk, not
  in the `.desk` file, and gone when the session ends. (Same
  live-confirmation family as the `introspect` capability's per-request
  confirmation, but remembered for the session rather than asked every
  call, and keyed on the agent as well as the instance.) Calls without a
  live grant are refused with an error that says how to get one.

  Design notes from the analysis so far (none decided beyond the above):
  - **Coordinates:** widget-local, matching `desk_screenshot_widget`
    (`frame.grab()` is independent of canvas zoom), so an agent can read
    pixel (x, y) off a screenshot and use it directly. Say so in the
    tool docs, including that `max_width` downsampling changes the
    screenshot's scale but not the coordinate space.
  - **Delivery:** prefer real Qt events through the canvas (post a
    `QMouseEvent` to the `QGraphicsView` viewport at the position the
    widget-local point maps to), not JS `dispatchEvent` (untrusted,
    skips real hit-testing) and not straight to the widget. The bug that
    prompted the feedback varied with Desk's own canvas zoom, so only the
    through-canvas path would have reproduced it. Cost: the widget must
    be on screen and unoccluded (the agent calls `desk_reveal_widget`
    first); otherwise a clear error. A direct-to-widget mode (works
    offscreen, skips the canvas-zoom layer) could come later.
  - **Scope of a first version:** pointer (move, press/release, click,
    double-click, wheel, drag) and keyboard (key, text) in one tool taking
    an `events` array, so hover-then-click and drags are one call.
  - **One-call loop:** an optional `screenshot_path`/`max_width` on the
    same call, waiting for Chromium to repaint before capturing.
  - **Surface:** an MCP tool first (the agent-in-a-session case); a
    `deskproc` form only if wanted.
  - **Never grantable:** the Claude (`claude_desk`) widget and any
    permission/question prompt widget -- an instance an agent could use
    to approve its own requests -- regardless of user grant. Native
    dialogs (`QMessageBox`) are separate windows that widget-targeted
    events can't reach anyway.

  Open design questions: how the grant prompt is shown and how an
  "agent" is identified for the per-agent key (session id?); revoke
  affordance (a list of live grants, per-grant revoke); whether a grant
  expires on its own (idle timeout) or only at session end; how
  `kind: "html"` and `kind: "python"` widgets differ in event delivery.
  Once resolved, `b9c7828`'s doc line saying no such tool exists (item 4
  of "Debugging a widget's own rendering/geometry visually" in
  `tempui-custom-widgets.md`) needs updating, with a tempui changelog
  entry, and the feedback file can move to `../FEEDBACK/implemented/`.

- **Subprocess-isolated `kind: "python"` transforms with their own
  project-scoped dependencies**

  Discussed alongside TODO `742ba0a` (adding `pypdf` as an optional
  Desk dependency): `kind: "python"` transforms run in-process
  (`desk_services/transforms/service.py`'s `_load_transform_module`/
  `_run_python`, via `importlib`), so any library a transform imports
  has to already be in whichever venv is running Desk itself -- a
  project can never bring its own transform-only dependency today. The
  more general alternative to growing Desk's own dependency list per
  format (`pypdf` for PDFs, and whatever comes next) would be letting
  a transform optionally run in a subprocess against a project-scoped
  venv/dependency list instead of always running in Desk's own
  interpreter -- so a project could declare and install its own
  transform dependencies without Desk's `pyproject.toml` ever needing
  to change. Deliberately not pursued now (real, unscoped design work,
  and doesn't help today's concrete need) -- `742ba0a` ships the
  narrower `pypdf`-as-optional-extra fix instead. Would likely reuse
  the same underlying "managed external subprocess" primitive proposed
  from two other angles in
  `../FEEDBACK/FEEDBACK-DESK-batch-ingestion-job-concept-2026-08-03-1634.md`/
  `../FEEDBACK/FEEDBACK-DESK-external-service-dependency-concept-2026-08-03-1634.md`
  (the external-service one is now parked as the non-desk service dependency
  item in this file; the batch-ingestion one is not yet moved into
  `TODO.md`/`PARKINGLOT.md` -- see `investigations/feedback_review.md`) -- worth designing together
  with those rather than in isolation, if/when this gets picked up.

- **Browser widget's back/forward buttons can get stuck stale
  (enabled/disabled state, not the underlying navigation itself)**

  Surfaced while verifying TODO `e35bcf0` (contained pop-ups) —
  confirmed present identically on the pristine, pre-`e35bcf0` widget
  too, so it's unrelated to that fix, not a regression from it.
  `BrowserWidget._on_url_changed` (`widgets/browser/widget.py`) calls
  `_update_nav_buttons()`, which reads `self._view.history()
  .canGoBack()/.canGoForward()` synchronously at that moment. Confirmed
  directly: right after two real navigations, `history().canGoBack()`
  already correctly returns `True`, but `_back_button.isEnabled()` is
  stuck `False` — nothing re-syncs it later, since `_update_nav_buttons`
  is only ever called from inside `_on_url_changed`. Clicking Back
  itself still works fine (the underlying `QWebEngineHistory` state is
  correct) — only the *button's own enabled/disabled UI state* can lag
  or get stuck wrong, presumably because `urlChanged` can fire before
  `QWebEngineHistory` has fully settled for that navigation. Likely
  fix: also refresh nav-button state from `loadFinished` (or another
  signal that reliably fires after history has settled), not just
  `urlChanged` alone -- not designed/verified yet.

- **Packaging & distribution**

  App bundling (e.g. PyInstaller) and installation/run instructions, so
  Desk can be distributed to and run by someone without a Python dev
  environment already set up.

  Moved here from `TODO.md` (was `TODO b66dfac`, `PENDING`) — blocked on
  two questions unresolved since early in this project (originally
  `design-docs/architecture.md`'s own Open Questions):
  - **Distribution target**: a PyInstaller-bundled standalone app, a
    pip-installable package with a console-script entry point, or
    something else?
  - **Platform scope**: macOS-only for now (matching where all
    development/verification has actually happened so far), or
    cross-platform (Linux/Windows) from the first packaged release?

  `plans/packaging-and-distribution.md` has a sketch of what's affected
  once these are answered. When ready to act on this, move it back to
  `TODO.md` with the answers.

- **Hot reload (`PythonWidgetHost._rebuild`) doesn't fully preserve a widget's own state**

  Two known consequences of `PythonWidgetHost._rebuild` (fired when a
  widget's own `widget.py` is edited/saved) re-running `build()` to
  make a fresh instance without fully restoring everything that was
  true of the old one:

  - **A child dialog can be torn down mid-edit.** Surfaced while
    investigating TODO 62e8b05 (see
    `plans/fix-todo-editor-caret-focus-freeze.md`). `_ItemDialog` is
    parented to `TodoWidget` (`widgets/todo/widget.py`). If
    `widgets/todo/widget.py` itself is edited/saved while the item
    editor is open (plausible during active development on this
    widget), the hot-reload machinery (via `WidgetWatcher`) tears down
    and replaces the old `TodoWidget`, which would tear down the open
    `_ItemDialog` (a Qt child) along with it — silently closing the
    editor, discarding any unsaved text, mid-edit. Not fixed — doesn't
    match TODO 62e8b05's actual reported symptom (a transient caret
    blink, not the whole editor vanishing), and is unconfirmed (found
    by code inspection, not reproduced). Worth revisiting if a "the
    item editor closed by itself" report ever comes in for real.
  - **Post-build binding (session/source-file) is lost, and could
    migrate onto widget-local storage instead.** A general limitation
    shared by every widget kind that relies on DeskWindow binding
    something into it *after* `build()`: the Temporary UI widgets
    (`_bind_temp_ui_widget` → `set_source_file`) and the claude widget
    (`_bind_claude_widget` → `start_session`, TODO 1d7331b). `_rebuild`
    does *not* re-run DeskWindow's post-build binding — so a temp-UI
    widget loses its source file, and a claude widget comes back as a
    blank shell with no `claude` relaunch (the previous PTY/session is
    gone regardless, since a rebuild makes a brand-new
    `TerminalWidget`). Developer-only edge case (only happens while
    actively editing that widget's code). Could be fixed generally by
    having `PythonWidgetHost` remember and replay whatever binding
    DeskWindow applied, or by having DeskWindow re-bind on the
    broker's `widget_changed` signal. Separately: TODO `fb76057` built
    a general "widget-local storage" mechanism (`WidgetState.state:
    dict`, `get_widget_local_storage()`/`set_widget_local_storage()`)
    originally motivated by the Markdown/Editor widgets remembering
    their open file (now done, TODO `02eda20`) — the existing per-kind
    `_bind_temp_ui_widget`/`_bind_claude_widget` special-cases above
    could migrate onto this same mechanism instead of their current
    bespoke wiring, which might incidentally fix the hot-reload loss
    too, but isn't decided or scoped yet.

  Not decided — parking to revisit as its own design discussion, or
  the next time either symptom is hit for real.

- **Editing a Claude (Desk) widget's own hosting `widget.py` mid-session destroys its own conversation, with no way for the new session to know what the old one was doing**

  A live instance of this exact problem: while implementing TODO
  `a762501`, edits landed in `widgets/claude_desk/widget.py` itself --
  the file defining *this very widget*'s own running session -- which
  triggered `PythonWidgetHost._rebuild`'s hot-reload (`WidgetWatcher`),
  tearing down the old `ClaudeSession` and starting a brand-new one
  with no memory of what the session that had just been running was
  doing (see the "Hot reload ... doesn't fully preserve a widget's own
  state" item just above -- this is a concrete, now-confirmed instance
  of its second bullet, "session ... binding is lost"). The user had to
  notice the stray uncommitted changes via `git status`/`git log` after
  the fact and manually tell the new session what TODO item and file
  changes to pick back up -- nothing in the new session itself carried
  that context forward. Worth investigating a real fix rather than just
  re-noting the loss: candidates include persisting enough of the old
  session's own state (a summary/checkpoint, or the raw transcript)
  somewhere `_rebuild`'s replacement widget/`ClaudeSession` could pick
  back up from (see the widget-local-storage migration idea in the item
  above); detecting specifically that the file just saved is the
  widget's *own* currently-active hosting file and either deferring the
  rebuild until the session is idle, or auto-injecting a "you were just
  hot-reloaded because your own hosting code changed -- here's what
  changed and, if recoverable, what you were doing" resume prompt (via
  `--resume`/the persisted session id, see
  `plans/claude-widget-session-resume.md`); or something else entirely.
  Not designed -- parking to think through properly rather than
  accepting silent context loss as permanent, especially since this
  widget is routinely used to work on Desk's own code (including its
  own `widget.py`), making this exact collision likely to recur.

  **Recurred, repeatedly, immediately** (still implementing TODO
  `a762501`): the user tried resuming the in-Desk session multiple
  times to keep going, and each attempt to actually edit
  `widgets/claude_desk/widget.py` again triggered the same
  self-hot-reload, killing that attempt too -- confirming this isn't a
  one-off but a real blocker for using this widget to edit its own
  source at all. The user gave up working inside Desk for this item
  and came back out to a non-Desk-hosted session (this one) instead,
  specifically to avoid the loop. Sharpens the urgency here beyond "an
  interesting edge case" -- until something in the "candidates" list
  above ships, this widget cannot reliably be used to develop itself,
  which (as already noted) is exactly the kind of work it's routinely
  used for.

- **`WidgetSpawnMenu._activate_item` has the same emit-then-close
  use-after-delete shape TODO c8f6fb3 just fixed in `_DeskListPopup`**

  Both are `Qt.WindowType.Popup` + `WA_DeleteOnClose` widgets whose
  `_activate_item` emits a signal and only then calls `self.close()`.
  TODO c8f6fb3 confirmed directly that this ordering crashes
  (`RuntimeError: wrapped C/C++ object ... has been deleted`) if anything
  downstream of the emitted signal shows a modal dialog before returning
  — the modal steals active-window status, which auto-closes the still
  -open Popup, and its `WA_DeleteOnClose` gets processed by the modal's
  own nested event loop while the emitting object is still on the call
  stack. `WidgetSpawnMenu.widget_chosen` doesn't currently lead to any
  modal dialog, so it hasn't actually crashed — but that's circumstantial
  (a property of what `DeskWindow._on_widget_add_requested`/
  `_place_widget` happen to do today), not structural. Worth applying the
  same "close before emit" reordering there too if this widget's
  downstream behavior ever grows a confirmation dialog, or proactively
  as a hardening pass.

- **`DeskWindow.switch_desk` has the same `_load_desk_widgets`-before-
  `_refresh_picker` ordering bug TODO 1a051d1 fixed in `__init__`**

  TODO 1a051d1 fixed `DeskWindow.__init__` constructing saved widgets
  (via `_load_desk_widgets`) before `_refresh_picker()` ever ran — the
  only place that populates `current_context`'s current-desk-directory —
  which made a saved `TodoWidget` always see no directory at boot.
  `switch_desk` (`src/desk/shell/window.py`) has the *identical* line
  order: `self._load_desk_widgets(new_desk)` runs before
  `self._refresh_picker()`. That fix was scoped to the specific reported
  regression (boot-time) and never touched this second call site — so
  switching *to* a Desk with a saved `TodoWidget` (or any future
  `python` widget that reads `current_context` at construction, like the
  code editor's Desk-directory-aware Open button, TODO 14d14e7) still
  sees the *previous* Desk's directory, not the one just switched to.
  Not fixed here (found while implementing TODO 14d14e7, not itself
  reported) — same one-line reorder as TODO 1a051d1's fix would apply;
  worth doing proactively or the next time a "wrong directory after
  switching Desks" symptom is reported for real.

- **Process/TODO-tracking meta-questions: ownership protocol, file
  organization, `TODO.md` formatting, and a per-project glossary**

  Several related, unresolved questions about how this project's own
  process/work-tracking materials (`TODO.md`, `PARKINGLOT.md`,
  `LEARNINGS.md`, `plans/`, etc.) should work, raised alongside the
  personal-info audit / new-repo decision above — to think through
  together next time work tracking comes up, rather than deciding
  piecemeal:

  - **Ownership/in-progress protocol.** Right now an item just gets
    `[planned: <file>.md]` appended in place in `TODO.md` while it's
    being worked. Should an item instead get *moved out* of `TODO.md`
    entirely while active — e.g. into an `in_progress_plan/` (or
    similar) folder — so `TODO.md` only ever shows not-yet-started
    work, and the "this is currently claimed/being worked" state is
    visible from the *filesystem* (a file existing in that folder)
    rather than a marker inside a shared file?
  - **Process-file organization.** Should `TODO.md`, `PARKINGLOT.md`,
    `LEARNINGS.md`, `plans/`, etc. (all the "process" scaffolding, as
    opposed to the app's own source) move out of the repo root into
    one subdirectory? Or should none of it be committed at all — e.g.
    live under `.desk_temp/` (already gitignored per TODO a02b001)
    instead of being tracked in git history in the first place?
  - **Bigger question: is a flat Markdown file even the right
    substrate for this**, or should "work item tracking" be a real
    database or a local microservice that can actually dole out/claim
    work items (supporting real ownership, concurrent agents,
    querying, etc.) instead of file-based conventions enforced only by
    `development-process.md`? If so, do we vibecode that microservice
    ourselves, and does it become a feature *of Desk* (a built-in
    work-item-tracking service other tools/agents can talk to), or
    stay a separate, standalone tool?
  - **`TODO.md` formatting.** Three narrower, `TODO.md`-specific
    questions:
    - **Blank lines between entries.** `TODO.md` doesn't render
      properly in an ordinary Markdown viewer because there's no
      blank line between one item and the next (Markdown treats
      adjacent non-blank lines as one paragraph). Checked whether
      adding blank lines between entries would break the TODO
      widget's parsing (`src/desk/todo_file.py`, `parse_todo_file`):
      it wouldn't — an item's boundary is found by regex-matching the
      *start* of the *next* item (`ITEM_START_RE`), not by
      blank-line separation, so an added trailing blank line would
      just become part of the preceding item's own preserved
      `raw_text` and round-trip unchanged. Safe to do; not yet done.
    - **Archiving old items.** Should old (`COMPLETED`/`SUPERSEDED`)
      items start moving out of `TODO.md` into some kind of archive,
      now that the file has grown quite long?
    - **`required-direct-prior: []`/`priority-direct-prior: []`
      instead of file order.** Right now both an item's priority (its
      position in the file, top to bottom) and any dependency it has
      on another item are expressed the same way: physical ordering
      in the file — conflating "must come after" (a real dependency)
      with "happens to be prioritized after" (just a preference), and
      making a pure priority change a cut-and-paste move instead of a
      simple edit. Idea: give each item explicit
      `required-direct-prior: [<id>, ...]` (hard dependencies — this
      item cannot start before those finish) and
      `priority-direct-prior: [<id>, ...]` (soft ordering preference)
      lists instead, so reprioritizing is an edit to these lists
      rather than moving the item's text block, and true dependencies
      are distinguished from mere priority. Would need working out
      how the TODO widget/`development-process.md`'s own
      "Prioritizing TODO Items" section would use these lists to
      determine actual work order, and how required-vs-priority
      interacts when they conflict.
  - **Per-project glossary and active memory management.** For both
    Desk (the app) and this project's own development process: a
    per-project glossary, and reorganizing process materials so they
    don't consume context when irrelevant to the task at hand. More
    active memory management generally — possibly with dedicated
    tools for working with memory, connecting to `LEARNINGS.md`,
    and/or some kind of online shared "useful learnings" tool.

  Not decided — parking here to revisit as a real design discussion
  rather than deciding piecemeal mid-task. Connects to the "new repo
  under Inadvisable Adventures without in-repo TODO tracking" decision
  in the personal-info-audit item above, which may end up being the
  actual resolution to several of these at once.

- **Desk extensibility: formalizing DSLs, "domain" packages, and
  widget-composition ("crystallization") packaging**

  Several related, cross-referencing ideas about how far Desk's own
  extensibility goes and what the authoring surface for it should look
  like — likely facets of the same underlying design space, parked
  together to be thought through as one discussion rather than
  piecemeal:

  - **Claude authoring its own temp-UI DSL/interpreter code; should
    temp-UI widgets be real widgets too?** Open design question around
    the Temporary UI feature (TODO a02b001) and its follow-ons
    (Question / Lightning Round widgets). Right now the temp-UI DSL
    and its interpreters are hand-written parts of Desk's own
    codebase; a temp-UI "widget kind" (`question`, `lightning_round`)
    is a real widget under `widgets/`. How do we handle Claude writing
    its *own* temp-UI DSL and adding the interpreter code for it —
    an agent inventing a new temp-UI construct and the code that
    renders/handles it, rather than only emitting instances of the
    fixed, pre-built DSL keywords? Should all temp-UI widgets be
    actual (first-class, under `widgets/`) widgets too, or should some
    remain purely DSL-driven/ephemeral — what distinguishes "this
    deserves to be a real widget" from "this is a one-off temp-UI
    construct"? Interacts with the general widget contract (`build()
    -> QWidget`, hot reload, `instance_id`) and with how much of Desk
    an agent is allowed/expected to extend at runtime vs. via
    committed code. Also connects to a separate, narrower question:
    how should Claude *watch for* a temp-UI response (moved here from
    `TODO.md`, was `1d22456`) — when an agent poses a question via
    Temporary UI, the user's chosen answer is appended back to that
    same file as an `Answer` line, and the open problem is how the
    agent notices that answer arrived without polling in an ad-hoc
    way. Should this be packaged as a Claude Code **skill** (a
    documented "ask via temp-UI, then wait for the answer" capability)
    rather than bespoke per-agent watching logic — and if so, does it
    block/poll the file, use a file watcher, or something else? These
    may want to be designed together as "the agent ⇄ Desk temp-UI
    protocol" rather than in isolation.
  - **"Domain" packages.** A "domain" package could bundle together
    whatever a particular use case needs — widgets, extensions to any
    known DSL, entirely new DSLs, and agent instructions for using
    them — as one distributable, installable unit, rather than each
    of those being separately authored/wired into Desk by hand. This
    probably requires formalizing "DSL" as a real concept in Desk
    first (right now the tempui DSL is a fixed, hand-written set of
    keywords/interpreters in `src/desk/temp_ui.py`, not a general
    mechanism other DSLs could plug into). Two sub-parts that
    formalization would likely need: a DSL for *specifying* a DSL
    (possibly with embedded code for its interpreter/behavior) — a
    meta-DSL a domain package author writes to define a new DSL's
    keywords/grammar/semantics, rather than hand-writing Python
    interpreter code the way tempui's own keywords are today; and a
    DSL for *specifying widgets* themselves, as a more declarative
    alternative to hand-authoring `widget.json` + a `build()` function
    (or, for `DefineWidget`, hand-authoring/base64-inlining raw HTML).
  - **Concrete candidate data DSLs.** If/once the DSL formalization
    above happens, candidate new DSLs to build on it: a file/stream
    format DSL, a syntax DSL (e.g. a grammar), a database DSL
    (schema/queries?), and a disk layout DSL.
  - **Widget-composition/packaging ("crystallization").** Let a group
    of widgets be composed/packaged into a standalone "app" that
    doesn't need every one of Desk's own built-in tools available to
    it — a re-architected, packaged subset rather than the full Desk
    environment.

  Not designed — a large, open-ended set of directions, parked
  together as a design space to think about rather than a scoped
  task.

- **New widget: editor-with-view (a side-by-side of the editor + the
  markdown viewer)**

  A concrete instance of the side-by-side container widget (TODO
  `d28885f`): the code editor widget on one side and the markdown
  renderer widget (TODO `6bf83a9`) on the other, so editing a Markdown
  file shows a live rendered preview beside it. Blocked on the markdown
  renderer widget existing first (it already does) and, for a *live*
  preview, on the two communicating — e.g. via the container's
  mediated-event-based messaging (TODO `d28885f`), or simply by both
  pointing at the same file with the viewer's file watcher picking up
  saves.

- **SVG Viewer widget: in-widget zoom/pan**

  It currently only fits the SVG to the widget's own size (aspect
  -preserved). For a large or detailed diagram, independent zoom/pan
  within the widget (distinct from the Workspace Canvas's own zoom of
  the whole widget frame) would help. This rendering now lives in the
  Image Viewer widget rather than a standalone SVG Viewer widget (see
  `design-docs/svg-viewing-and-editing.md`, TODOs `4d21e7c`/`7076af5`)
  — still out of scope for those items, worth its own TODO if it comes
  up.

- **A generalized mechanism for "check immediately before create, abort
  recoverably if it already exists"**

  TODO `4716585` applied this pattern by hand at each file/directory
  -creation call site in the New Desk flow specifically (`.desk_temp`,
  `.gitignore`, `development-process.md`, the `.desk` file itself) --
  re-verify existence right before the actual create/write, treat
  "already there" as a normal, recoverable branch rather than
  clobbering or crashing. Every other widget that creates a new file
  (Markdown's "Save As", Stack's "Save as Markdown", any future one)
  either needs the same hand-written check or currently doesn't have
  it at all. Worth designing a small, reusable helper/pattern for this
  instead of re-deriving the same three-line shape at each call site --
  e.g. something like `create_if_absent(path, write_fn) -> bool`
  (returns whether it actually created vs. found existing), or a
  context-manager shape. Not designed yet; revisit once there's a
  second or third widget that would clearly benefit, to avoid guessing
  at the right generalization from just one example.

- **Locked widgets still show the resize-edge cursors**

  A locked widget's edges shouldn't do anything (resizing is disabled
  while locked), but the custom edge-resize mouse cursors still appear
  when hovering there, which is misleading -- it looks like resizing is
  still available. Should be suppressed while the widget is locked.

- **Context-menu clicks/taps that fall through an unhandled widget
  should not reach the Desk underneath**

  A right-click (or equivalent context-menu gesture) that a widget
  doesn't itself handle currently appears to fall through to the
  Workspace Canvas below it, presumably opening/triggering the Desk's
  own context menu. It should instead just be ignored/swallowed at the
  widget boundary when the widget doesn't handle it, not passed through
  to the Desk.

- **A visible inner outline around a widget's content area**

  There's currently no visual boundary marking where a widget's frame
  ends and its actual content begins. An inner outline around the
  content area (distinct from the widget frame's own outer border)
  would make that boundary clear.

- **`kind: "html"` widget robustness and docs (from the hex_flower
  blank-page investigation)**

  A cluster of related findings/suggestions from
  `investigations/hex_flower_blank_page.md` (TODO `4ab5875`, investigating
  `widgets/hex_flower`'s blank page). The root-cause fix (a same-origin
  cookie, `TokenAuthMiddleware`/`_token_from_scope` in
  `src/desk/server/app.py`) plus per-instance `QWebEngineProfile`
  isolation is now TODO `a5f66cc`, **implemented and verified** (real
  end-to-end coverage in
  `tests/verify/verify_kind_html_auth_token_and_profile_isolation.py`
  confirms a real multi-file widget -- `index.html` with an external
  `<script src>` -- now loads correctly). Documenting the token
  requirement turned out to be two separate gaps, not one: `a5f66cc`
  only updated `design-docs/architecture.md` (Desk's own internal
  doc); the docs actually shown to agents working *inside* other
  projects (`tempui-*.md`, generated from `src/desk/temp_ui.py`) still
  had a *different*, now-stale claim (that no browser storage persists
  a widget's page across a reload) -- caught and fixed separately as
  TODO `e42469e`. Both are done; the remaining items below are
  follow-ups sequenced after those two land, augmented with pointers
  found while implementing them (mostly file:line references and
  scoping notes, not full designs):

  - **Reconsider `DefineWidget`'s single-inlined-file requirement,
    once the above is fixed.** Inlining everything into one
    base64-encoded HTML document is convenient for an agent to author
    quickly, but stops working well for anything non-trivial (as
    `hex_flower`, ported from a real multi-file TypeScript project,
    illustrates). Once the auth gap above no longer forces this, worth
    reconsidering whether `DefineWidget` could support a small set of
    named files (e.g. an HTML entry plus a script and a stylesheet)
    instead of one inlined document. Depends on the item above.

    The auth gap is now closed (confirmed above), so this item's own
    stated precondition is satisfied -- it's unblocked, not just
    "worth reconsidering" anymore. Notes for whoever picks it up:
    - **Authoring-time multi-file already works; it's specifically
      the *served/runtime* artifact that's single-file.** "Authoring
      from real source" (`_CUSTOM_WIDGETS_DOC` in `temp_ui.py`)
      already lets an author split TypeScript across several `.ts`
      files (a `tsconfig.json` `"files"` array controls concatenation
      order, TODO `3fc5331`) -- `build_widget.py` compiles and
      concatenates them into one inlined document before encoding.
      Don't conflate that (already solved) with this item, which is
      about the *materialized*/served widget itself being more than
      one HTTP-fetchable file.
    - **The concrete code that would need to change**:
      `desk.custom_widgets.materialize()` (`src/desk/custom_widgets.py`)
      currently does exactly one thing --
      `(target_dir / "index.html").write_text(html)` -- decoding a
      single `html_b64` blob to a single file. Supporting multiple
      runtime files means teaching `CustomWidgetDefinition`
      (`temp_ui.py:1539`, currently just
      `keyword`/`label`/`html_b64`/`capabilities`) and the
      `DefineWidget` DSL's own line format
      (`_CUSTOM_WIDGETS_DOC`'s `Html<TAB>base64-chunk` lines) to carry
      more than one named file, and `materialize()` to write all of
      them out. The actual HTTP serving needs no new work --
      `ServerHandle.mount_html_widget` already mounts a materialized
      widget's directory via plain `StaticFiles(..., html=True)`, the
      identical mechanism ordinary `widgets/<id>/` widgets use, and
      `a5f66cc`'s cookie fix already covers sub-resource requests
      through that same mount point.
    - **This runs into the same "two copies that can silently
      diverge" tension a completely separate FEEDBACK item already
      raised.**
      `../FEEDBACK/FEEDBACK-DESK-promoted-widget-source-of-truth-2026-08-04-1321.md`
      (not yet triaged into `TODO.md`/here as of this note) argues
      that a promoted widget's `.desk`-file entry should store a
      *reference* to its source (or a content hash) plus a
      `.desk_temp/`-cached build, rather than freezing a base64 blob
      at promote time -- exactly the design question multi-file
      `DefineWidget` would also need to answer (a multi-file baked
      -blob-in-the-`.desk`-file gets worse, not better, as file count
      grows). Worth designing together, not independently. That same
      FEEDBACK item also documents a **confirmed, currently-live bug**
      in `_relocate_promoted_widget_source`
      (`src/desk/shell/window.py:2118`) -- it looks up a promoted
      widget's source directory by the tempui DSL `keyword`
      (CamelCase, e.g. `PdfViewer`) when the real convention names the
      directory in kebab-case (`pdf-viewer`), so relocation silently
      no-ops for nearly every real-source widget today. Fix that first
      (or at least be aware of it) before building more promotion
      -time logic on top of the same code path.
    - **A structurally different alternative exists and may be worth
      comparing against before committing to multi-file `DefineWidget`
      specifically**: `desk.widgets.discover_widgets`
      (`src/desk/widgets.py:65`) is already kind-agnostic
      (`VALID_KINDS = ("python", "html")`) and takes a plain
      `widgets_dir` argument -- the only reason project-level, real
      (non-`DefineWidget`) `kind: "html"` widgets don't exist today is
      that nothing calls `discover_widgets` against a project
      directory (`DEFAULT_WIDGETS_DIR` in `src/desk/server/app.py:18`
      is hardcoded to Desk's own repo root). The same
      promoted-widget-source-of-truth FEEDBACK item proposes exactly
      this: a second `discover_widgets(project_dir / "desk_widgets")`
      call, making ordinary multi-file `kind: "html"` widgets
      first-class from the start, no base64/tempui round-trip, no
      promotion step, no relocation bug to hit. If that lands, it may
      reduce (or eliminate) the actual need for `DefineWidget` itself
      to grow multi-file support -- worth deciding which problem is
      actually being solved (quick/disposable widget authoring inside
      tempui vs. real first-class project widgets) before building
      both.
  - **No visible signal when a `kind: "html"` widget fails to load.**
    Right now such a widget that fails for any reason (the token gap
    above, a script error, whatever) just renders as a silent blank
    page indistinguishable from several other failure modes, with no
    console output surfaced anywhere. Worth some visible failure
    signal -- e.g. surfacing the widget's own
    `javaScriptConsoleMessage` output somewhere inspectable (a log
    file, a debug panel), and/or a generic "this widget failed to
    render" placeholder shown in place of a silent blank page.

    Two pieces of relevant infrastructure already exist and don't need
    to be built from scratch, plus one confirmed gap neither one
    closes:
    - `_LoggingWebEnginePage` (`src/desk/shell/chromium_widget.py:38`)
      already captures a bounded rolling buffer of every
      `console.log`/`warn`/`error` message
      (`console_log: deque[ConsoleLogEntry]`,
      `get_console_log()` at line 201) -- today only pulled on-demand
      by the `introspect` capability (TODO `9767c1a`), never surfaced
      proactively. A "this widget failed to render" placeholder could
      read from this directly instead of adding new capture logic.
    - The `[ERROR]` titlebar indicator
      (`ChromiumWidget.error_state_changed`, `_on_console_error` at
      line 188, `WidgetFrame.set_error`) already gives *some* widgets
      a visible failure signal today, for any `error`-level console
      message. **Confirmed directly**
      (`../FEEDBACK/FEEDBACK-DESK-error-indicator-empty-message-noop-2026-08-04-1305.md`,
      surfaced during this session's own FEEDBACK review, not yet
      implemented/fixed) that this indicator's own click handler has a
      real bug: it infers "was there an error" from the captured
      message string's truthiness, which is wrong precisely for the
      case (`error_logged.emit(message or "")`, same file, lines
      ~60-66) it was written to handle -- an error with no usable
      text. Worth fixing that bug in the same pass as any broader work
      on this item, since it's the same UI surface.
    - **Neither of the above would have caught the original
      `hex_flower` failure mode**, and won't catch the same *class* of
      failure for any future widget with an unrelated network-level
      problem: confirmed directly in the original investigation
      (`investigations/hex_flower_blank_page.md` ("Diagnosis" section)) that "the browser's
      own module loader reports failed sub-resource fetches to the
      network layer, not to console, and nothing in Desk surfaces
      network-level failures back to the widget or the user." A 401
      (or any other failed sub-resource fetch) produces *zero*
      `javaScriptConsoleMessage` calls -- `get_console_log()` would
      come back empty and the `[ERROR]` indicator would never fire.
      Catching this class of failure needs a different signal
      entirely (e.g. a `QWebEngineUrlRequestInterceptor` or
      equivalent network-level hook, not `javaScriptConsoleMessage`).
      The auth-token case itself is now fixed (`a5f66cc`), but this
      general gap -- silent failure with no console output at all --
      is still real for any other cause.
  - **A known-good, minimal multi-file `kind: "html"` widget
    template.** A checked-in (or docs-referenced) minimal example of a
    working multi-file `kind: "html"` widget would give a future agent
    building something like `hex_flower` a template to diff against,
    rather than discovering gaps like the one above the hard way after
    already doing a real port of an existing project.

    A real, currently-passing example of exactly this already exists
    in this session's own new verify coverage, ready to extract rather
    than write from scratch:
    `tests/verify/verify_kind_html_auth_token_and_profile_isolation.py`'s
    `_make_widget_dir` helper (line 70) and `CUSTOM_ELEMENT_JS`
    constant (line 86) -- a minimal `index.html` with an external
    `<script src="main.js">` defining and registering a real custom
    element, confirmed end-to-end (via
    `test_multi_file_widget_actually_loads`, line 133) to load and
    populate a real `shadowRoot`.
  - **No single doc lays out what does/doesn't work yet** for a `kind:
    "html"` widget built from scratch (as opposed to a tempui
    `DefineWidget` single-file widget) -- e.g. "single self-contained
    HTML file: works"; "multiple files loaded via relative paths:
    currently broken, see [gap]". Without that, a reasonable,
    competently-built ordinary web project (exactly what happened with
    `hex_flower`) silently fails with zero diagnostic signal and no
    way for whoever built it to have known in advance.

    `design-docs/architecture.md` (Desk's own internal doc, not shown
    to agents in other projects) now has accurate, current coverage of
    this (added by `a5f66cc`) -- but the tempui doc set (the one
    actually shown to agents working *inside* other projects) still
    has **no section at all** about plain, non-`DefineWidget`
    `kind: "html"` widget authoring, confirmed directly while
    implementing TODO `e42469e`. That's not an oversight so much as
    there being no real audience for it yet: `DEFAULT_WIDGETS_DIR`
    being hardcoded to Desk's own repo root (see above) means no
    in-project agent can actually author a plain `kind: "html"` widget
    today, only a `DefineWidget` one (always single-file). Writing
    this doc properly probably shouldn't happen in isolation -- its
    actual content depends on which of the two paths above
    (multi-file `DefineWidget`, or project-level `desk_widgets/`
    discovery) actually ships, so it likely belongs as part of
    whichever lands first, not as a standalone doc-only task.
  - **No guidance on how to debug a blank `kind: "html"` widget.**
    Nothing currently tells a widget author how to tell their widget
    failed to load. A "how to debug a blank widget" note (start from:
    is the custom element even defined? check
    `document.querySelector(...).shadowRoot`; are there failed network
    requests?) would shorten this kind of investigation considerably
    -- today the failure mode is a silent blank page with no console
    output, indistinguishable from several other possible failures
    (bad HTML, a crashed script, wrong entry point, etc.).

    The proposed `document.querySelector(...).shadowRoot` check is
    exactly the technique this session's own verify coverage uses to
    confirm real success/failure (see the template pointer above,
    `test_multi_file_widget_actually_loads`'s `runJavaScript` call
    against `shadowRoot.innerHTML`) -- a proven, working pattern to
    turn directly into guidance text, not just a hypothesis. Same
    caveat as the "no visible signal" item above applies to the
    "failed network requests" half of this suggestion: today there's
    no way for an agent (or Desk itself) to actually observe a failed
    sub-resource fetch from outside the browser process -- confirmed
    no such signal exists yet, so this guidance can only ever say
    "check DevTools-equivalent output" once something exposes that,
    not before.

- **A way to end a claude widget's session so it can get new
  instructions — maybe an "end session" button?**

  Right now a claude widget (`widgets/claude/widget.py`) is bound to
  one `claude --session-id`/`--resume` session for its lifetime
  (`ClaudeWidget.start_session`) — the initial `CLAUDE_WIDGET_PROMPT`
  is only ever sent once, on first launch. There's no way from the
  widget itself to end that session and start a fresh one with new
  instructions, short of destroying and re-placing the whole widget.
  An "end session" button (or similar) that lets the current session
  end and a new one begin — presumably resending the initial Desk
  prompt, the same as a fresh launch — would let a claude widget be
  reused for a new task without a full widget teardown/recreate.

  Not designed — how this interacts with `--resume`, the persisted
  `instance_id`-as-session-id (see `plans/claude-widget-session-resume.md`),
  and the widget's own PTY/`exec` lifecycle isn't worked out yet.

- **How to get claude to better engage with tempui's communication
  capabilities when running inside Desk**

  Open question: a `claude` session running inside a claude widget
  (`CLAUDE_WIDGET_PROMPT`, pointing it at `desk-temporary-ui.md`) does
  not reliably make good use of what tempui actually offers it for
  communicating back to the user — e.g. asking a `Question`, running a
  `LightningRound`, or otherwise using the Temporary UI channel instead
  of just talking in the terminal. Not clear yet whether this is a
  prompt-wording problem, a discoverability problem (the agent doesn't
  realize a given moment calls for one of these), a docs-structure
  problem, or something else entirely.

  Not designed/scoped — parking as a direction to investigate (e.g.
  observe real sessions and see where they fail to reach for tempui)
  rather than guessing at a fix.

- **The claude widget's hosted terminal has real problems — worth
  fixing, or should Desk talk to claude a different way entirely?**

  The claude widget (`TerminalWidget`-hosted, `widgets/claude/widget.py`)
  isn't working quite right as a hosted console app:
  - Drag-and-drop doesn't work.
  - Some more-advanced terminal rendering doesn't quite work and
    causes weird visual artifacts.
  - The app isn't notified when the console window's size changes
    (no resize signal reaching the PTY/the app running inside it).

  Open question, not just a bug list: is it worth fixing all of these
  (which would make Desk's terminal hosting better generally, for
  `claude` and any other TUI app run in a `TerminalWidget`), or is
  there a fundamentally different way for Desk to interact with
  `claude` that sidesteps hosting a full interactive terminal
  altogether (e.g. driving it more directly/programmatically) and that
  Desk could integrate with more cleanly than a hosted console app?

  Not designed/decided — parking as a direction to think through
  rather than a scoped task; likely worth deciding before sinking
  effort into fixing the terminal-hosting issues piecemeal.

- **Video Timeline: placing an instance against a large, real
  recordings directory may hang Desk's whole GUI thread (unconfirmed
  root cause, found live while implementing TODO `9a5c105`)**

  While live-verifying the sessions feature, placing a fresh Video
  Timeline instance against this project's own `.desk_temp/recordings/`
  -- by that point 67 real files, ~2.7 GB, accumulated over a single
  long session's worth of testing and actual recorder use -- left
  every `mcp__desk__*` call (`desk_reveal_widget`,
  `desk_screenshot_widget`, `desk_list_widget_instances`) returning
  `GuiBridge: GUI thread did not respond in time` for several minutes
  straight, with **no crash and no new `desk.log` activity at all**
  -- not confirmed as a permanent deadlock (no force-quit was tried)
  but well past the kind of delay a slow-but-working construction
  would produce (the same widget's earlier live checks, against a
  handful of files, resolved within ~20s).

  **Not root-caused** -- parking the finding rather than guessing at a
  fix under time pressure. Leading, unconfirmed hypothesis:
  `VideoTimelineWidget._build_file_track` spins up one `QMediaPlayer`
  per file-kind recording with no limit, batching, or cap at all,
  every `refresh()` for any entry not already in `self._cache` --
  fine at the few-files scale every test fixture and the first two
  live checks (TODO `ffe443b`/`73bf5ee`) used, but this is the first
  time it ran against real, accumulated, at-scale data, and 60+
  concurrent `QMediaPlayer`s opening real files (several large) is
  exactly the kind of load this same widget's own `LEARNINGS.md`
  entries already flag `QMediaPlayer` as fragile under (the close-hang
  workaround, and the separate `.play()`-for-a-thumbnail segfault
  found earlier in this same TODO's own work, just above). The
  session filter added in `9a5c105` does **not** help here even when a
  session is active -- `refresh()` still builds (and duration-probes)
  a `Track` for *every* scanned entry before filtering the result, so
  picking a narrow session doesn't reduce how many players get spun up.

  Worth investigating properly before the next change to this widget,
  not just patched reactively: confirm whether it's really the
  duration-probing players (vs. something else -- the scan, the
  waveform computation, a specific pathological file), then either cap
  how many duration-probes run concurrently (a small queue/batch
  instead of all-at-once), skip probing entries a cheap pre-filter
  (`effective_start_ms` alone, no player needed) can already tell
  won't overlap the active session, or both.

- **A safe way to grab a single still frame from a video file, for the
  Video Timeline widget's bar thumbnails (TODO `73bf5ee`)**

  The user asked for a first/last-frame thumbnail in each screen/
  camera bar once it's wide enough to show one. Implemented the
  capture/cache/paint coordination logic (`VideoTimelineWidget
  ._on_thumbnail_frame`, tested against a synthetic frame), but never
  wired it to anything live: confirmed directly, twice, that calling
  `.play()` on a real `QMediaPlayer` purely to get one frame out of a
  `QVideoSink` is not safe in this environment. A small (~2 MB,
  several-minute) real screen recording delivered **zero** frames
  after 6+ real seconds of genuinely-advancing, healthy playback
  (`position()` climbing, `mediaStatus()` `BufferedMedia` -- not
  hung, just never reaching the sink), and a larger (~140 MB) real
  screen recording **segfaulted the whole process** under the
  identical setup -- a hard native crash, not a Python exception
  anything here could catch, confirmably worse than the already
  -documented `QMediaPlayer` close-hang this same widget already
  guards against elsewhere. Neither backend (`darwin` vs. default)
  nor a `play()`-then-pause vs. `pause()`-then-`seek(0)` approach
  avoided it in quick testing. Shipped without the feature rather than
  with a confirmed crash path; the dead-but-tested coordination logic
  is ready to wire back up once there's an actual safe frame source.

  Leading candidate, not yet tried: a separate-process snapshot (
  `ffmpeg -i <path> -frames:v 1 ...` or similar), the same "managed
  external subprocess" direction already parked elsewhere in this file
  (the non-Desk-service-dependency item) for a different reason --
  isolating a native-library crash in its own process rather than
  risking the one hosting the whole GUI. Worth designing together with
  that item rather than as a one-off special case just for this
  widget.

- **PDF viewer**

  A widget for viewing PDF files.

- **Pixel editor**

  A widget for pixel-art/raster image editing.

- **Hexsheet tools, and generalizing them to work for tables too**

  Widget(s) porting/supporting `hexsheet`'s own tools. Connects to
  `widgets/hex_flower`'s own investigation (TODO `4ab5875`,
  `investigations/hex_flower_blank_page.md`) -- an earlier, incomplete
  attempt at part of this. Follow-on: once built, generalize the tools
  to also support ordinary tables, not just hex layouts.

- **Rich wiki-style linking and editing of markdown**

  Markdown editing with wiki-style linking between documents (e.g.
  `[[Some Page]]`-style cross-references, backlinks) -- richer than
  the existing Markdown widget's plain rendering.

- **Conlanging tools**

  Widget(s) for constructed-language (conlang) work.

- **Tools for working with different local models**

  Widget(s)/tooling for interacting with local (non-Anthropic) models.

- **Widget docking (becomes a collapsing panel attached to a side of the viewport)**

  Let a widget be "docked" to an edge of the viewport instead of
  floating freely on the canvas -- turning it into a collapsible side
  panel rather than an ordinary placed widget.

- **Easy screenshot of the view inside Desk, turned into a `.desk_temp` file opened as a Scratch**

  A quick way to screenshot the current canvas view from within Desk
  itself, saved as a file in `.desk_temp` and opened as a Scratch
  widget (or similar) -- rather than needing an external screenshot
  tool and a separate import step.

- **Introduce "scrap" into the project's own vocabulary -- basically "scratch," but Desk-specific**

  A naming idea: "scrap" would mean essentially the same thing as
  "scratch" (arbitrary free-form notes/content), but as Desk's own
  specific term for it. Connects to the already-parked "per-project
  glossary" idea above -- this is exactly the kind of term such a
  glossary would want to capture.

- **Widget toolbar buttons still desync from zoom in the real app,
  despite three attempts (TODO `465c404`, `593a464`, `8afef71`)**

  The underlying bug: native-platform-style-painted Qt controls
  (`QPushButton`, `QLineEdit`, `QToolButton`, etc.) visually desync
  their background/border chrome from their text/position once
  embedded via `QGraphicsProxyWidget` and viewed at a non-1.0
  `QGraphicsView` zoom scale, because native theme painting
  (`QMacStyle` on macOS) doesn't respect the enclosing view's zoom
  transform. See `LEARNINGS.md`'s "A native-style-drawn control ...
  can visually desync from its own click hit-region once embedded in
  a zoomed `QGraphicsProxyWidget`" entry.

  Attempts so far, in order:
  - **TODO `465c404`** (Project Files toolbar) and **TODO `593a464`**
    (Event Log toolbar) each force-set `QStyleFactory.create("Fusion")`
    directly onto the specific affected buttons via `widget.setStyle(...)`.
  - **TODO `8afef71`** (generic fix): a follow-up audit found the same
    bug in 17 of 19 widgets, so rather than repeat the per-widget
    `setStyle()` patch everywhere, the fix moved to the single choke
    point every widget passes through (`WidgetFrame.__init__`,
    `src/desk/shell/widget_frame.py`). While implementing it, direct
    testing found the original `setStyle()`-based approach doesn't
    actually work once a widget is wrapped in a real `WidgetFrame`:
    `WidgetFrame` already calls `setStyleSheet()` on itself (for its
    own border), and **any ancestor's `setStyleSheet()` silently
    overrides a descendant's explicit `setStyle()` call, regardless of
    call order** -- meaning TODO `465c404`/`593a464`'s original fixes
    were likely never actually effective in the real app either, since
    neither fix's own verification wrapped the widget in a real
    `WidgetFrame`. Also found that `style().objectName()` -- the exact
    signal both prior fixes' verification relied on -- can't detect
    this in this offscreen test environment: the untouched default
    style and an explicitly-created Fusion style report as
    indistinguishable objects there. Both gotchas are written up in
    `LEARNINGS.md`. Switched instead to setting a stylesheet
    (`CONTENT_ZOOM_SAFE_STYLESHEET`) directly on each widget's content
    root, giving `QPushButton`/`QToolButton`/`QLineEdit` explicit
    `background`/`border`/`padding` rules so Qt's CSS engine paints
    them instead of deferring to native theme calls -- the same
    mechanism that already made the Todo/Questions widgets'
    `FILTER_BUTTON_STYLE`-styled buttons immune to this bug. Verified
    extensively headlessly by pixel-sampling actual rendered output
    (`widget.grab().toImage().pixelColor(...)`, since
    `style().objectName()` proved unreliable) across static controls,
    dynamically-added controls, a pre-built subtree, pseudo-states, and
    several real widgets (`svg_viewer`, `lightning_round`,
    `project_files`, `event_log`) -- all passed.

  **2026-07-15: confirmed still broken in the real running app.**
  After TODO `8afef71` landed, the Event Log widget's toolbar buttons
  still do not scale with zoom -- the same symptom as the original
  screenshot report, despite every headless verification check above
  passing. Root cause of the discrepancy not yet found. The leading
  suspect, not yet confirmed: this project's headless verification
  (`QT_QPA_PLATFORM=offscreen`) doesn't reproduce real `QMacStyle`
  native chrome painting, and something about how the CSS engine
  interacts with real native theme painting -- as opposed to the
  offscreen platform's painting -- may make the stylesheet cascade
  behave differently than it did in every headless test. This is
  speculative; it hasn't actually been tested directly.

  Not fixed -- parking here (per explicit request) so it doesn't block
  other work, rather than continuing to iterate on a third design
  blind. When picked back up: test directly in the real running macOS
  app rather than relying on headless verification alone (a gap
  flagged, but not actually caused a wrong conclusion, in the first
  two attempts -- this time it did); a real screenshot of the
  before/after state would help confirm whether the stylesheet is
  being applied/painted at all versus painted-but-still-desynced from
  the zoom transform for some other reason. See
  `plans/widget-content-zoom-safe-style.md` (TODO `8afef71`) for the
  full design and verification detail, and `LEARNINGS.md` for the two
  Qt gotchas found along the way.

- **Viewer / (editor?) for code stored base64-encoded in `.desk_temp` and `.desk` files**

  `DefineWidget` tempui files and promoted custom widgets (TODO
  `91b3f42`) store their entire HTML implementation as base64-encoded
  text, both in `.desk_temp` files and in the `.desk` file itself --
  currently opaque/unreadable without manually decoding it by hand. A
  widget for viewing (and maybe editing) that embedded code directly,
  rather than needing an external decode step, would help when
  inspecting or debugging a custom widget's actual implementation.

- **Docs on widget taxonomy and lifecycles**

  A real taxonomy of the different kinds of widget in Desk -- covering
  everything from tempui-placed ones (`Question`, `Scratch`,
  `DefineWidget`-defined custom widgets, ...) through the two built-in
  widget kinds (`python`/`PythonWidgetHost`, `html`/`ChromiumWidget`),
  and also considering each one's actual implementation
  language+paradigm (a `widgets/<id>/widget.py` Python `QWidget`
  subclass vs. a hand-authored `DefineWidget` inline HTML/CSS/JS
  document vs. a TS-authored `custom_widget_src/<name>/` one, once TODO
  `b324217`'s build pattern exists -- these aren't the same thing even
  when they end up looking similar at runtime once placed). Each
  taxonomy entry should document its own lifecycle (creation/
  placement, restore-on-reload, hot-reload behavior, promotion where
  applicable, teardown) with its own Mermaid chart, rather than one
  giant diagram trying to cover every kind at once. The documentation
  should be organized so that an agent working specifically on a
  tempui widget doesn't need to read about, say, a built-in Python
  widget's own lifecycle to understand tempui's -- split by taxonomy
  entry (mirroring how the `tempui-*.md` split-doc convention already
  separates unrelated DSL concerns from each other) rather than one
  monolithic document covering every kind of widget at once.

- **Two-finger trackpad scroll over a widget: still not fully clean
  after TODO `86ba292`**

  Two follow-on findings from a third Event Recorder recording (two
  separate two-finger scroll gestures in one 5s window), after TODO
  `86ba292` fixed the canvas-pan leak:

  1. A Paint event landed in between the two gestures and "ate" the
     meat of the data again -- i.e. the real wheel-delta events are
     still hard to actually observe cleanly even once they're reaching
     the widget, similar in flavor to the very first recording (TODO
     `8d4826c`'s report) being dominated by Paint/PaletteChange/
     StyleChange noise rather than the gesture itself. Not yet
     understood why a Paint event would interrupt/obscure wheel
     delivery between two gestures, or whether `_collapse_adjacent`'s
     grouping is hiding something relevant here.
  2. The user visibly saw the Desk's own scrollbars appear during the
     two-finger scroll, even though the canvas itself never visibly
     moved. This is presumably a side effect of TODO `86ba292`'s fix
     itself: `QGraphicsView`'s fallback pan (which the fix restores
     the scrollbar *value* after) may still flip the scrollbar
     *visibility* on transiently, since Qt's auto-hide scrollbar
     policy reacts to the pan happening at all, not just where it ends
     up -- the value gets put back, but the "scrollbars became
     visible" side effect isn't undone by that. Not confirmed by
     direct reproduction yet, just the user's visual report.

  Related: the still-unbuilt minimap (TODO `669b690`) exists partly because
  wheel-scroll is no longer available as a canvas-pan gesture over a
  widget at all -- scrollbars flickering into view here could be
  confusing/misleading in exactly that context (looks like the canvas
  is pannable via scroll right when TODO `78bfa41` deliberately made it
  not be, over a widget).

- **Investigate ways for Claude to keep working on TODO items in the
  cloud while the user is offline**

  Today's `claude`/"Claude (Desk)" widgets (TODO `a596dbf`) run a
  session tied to this machine being on and Desk running -- nothing
  keeps `TODO.md` items moving forward once the user closes their
  laptop. Worth investigating what's actually available here: Claude
  Code's own remote/cloud execution surfaces (scheduled/cron agents,
  remote-triggered runs, cloud sandboxes -- whatever this environment
  already exposes elsewhere, e.g. this session's own `CronCreate`/
  `RemoteTrigger`/`Workflow` tooling, is a natural starting point to
  check for applicability rather than assuming something new needs to
  be built) versus something bespoke to this project.

  Not designed at all yet -- open questions include how a cloud run
  would get write access to this repo (a git remote/branch/PR flow
  instead of local working-tree edits?), how it'd pick which `TODO.md`
  item(s) to work on unattended and know when to stop rather than
  barrel through the whole file, how it interacts with this project's
  own plan-before-implement / verify-before-complete process when
  there's no one present to unblock a `PENDING` item's open question,
  and how the user would review/approve what happened while they were
  away rather than trusting it blindly. Purely a research item for
  now -- figure out what's realistically available and what the
  actual shape of the risk/tradeoffs is before this becomes a planned
  TODO.

- **A mechanism for carving out subsets of `desk.state.*` into
  named/id'd stores**

  Today's shared state store (TODO `f68383f`/`af7898b`/`9aef267`/
  `6330249`) is a single flat key namespace for the whole project --
  every key lives in one shared `Desk.state` dict, with no grouping
  concept above the individual key. Would be useful to be able to
  carve out a subset of keys into its own named/id'd store, for
  modeling something like separate processes (each with its own
  scoped state, rather than every process's keys mixed together in one
  namespace and disambiguated only by naming convention). Not designed
  at all yet -- open questions include what a "store" actually is
  (a prefix convention over the existing flat namespace? a genuinely
  separate registry/dict per store id?), how `desk.state.get`/`set`/
  `getHistory` and schema declarations would address a specific store
  (a new parameter? part of the key itself?), how this interacts with
  the State Manager widget's (TODO `6330249`) own overview, and whether
  existing unscoped keys need a default/implicit store or stay as they
  are alongside any new scoped ones.

- **(Moved to `TODO.md`)** Three follow-on friction points found while
  first using `DeskProc` (TODO `97bd090`) for real -- a
  `build_job.py`/`build_desk_proc.py` authoring helper, a documented
  way for an in-Desk agent to learn its own instance id, and a
  lower-ceremony pipe-chained-verb DSL for `Job`/`DeskProc` authoring
  -- were parked here briefly and have since been converted into
  `TODO.md` as TODO `49e3732`/`b9d3de5`/`765bd2a` per direct user
  request.

- **(Moved to `TODO.md`)** The two previously-separate items "a way for
  agents ... to reach into the running app for more than just reading/
  writing files" and "two-directional tempui: let Desk call *into* a
  running Claude session" turned out to be the same underlying shape
  (a live, queryable Desk <-> agent channel) once TODO `b9d3de5`'s own
  discussion raised an in-process MCP server as a candidate mechanism
  -- merged and moved into `TODO.md` as TODO `a762501`.

- **UX for tracking/managing concurrent forks/threads of agent work
  within Claude (Desk)**

  Surfaced directly, in real time, not hypothetically: while one
  Claude (Desk) session was working through `TODO.md`, a *second*,
  entirely independent session (same user, same repository -- either
  another placed Claude (Desk)/`claude` widget instance or a separate
  CLI session) was concurrently committing to that same file --
  reprioritizing it and completing a different item (TODO `e9eddba`)
  -- with neither session aware the other existed except by noticing
  unexpected commits in `git log` after the fact. There's currently no
  UI/UX in Desk for a user (or an agent) to see which agent sessions
  are currently active, what each is working on, or how their work
  might relate or conflict -- the only way anyone finds out is by
  chance, mid-task, via git archaeology, exactly as happened here.

  Worth its own UX design pass: something like a "sessions"/"threads"
  overview (which Claude (Desk)/`claude` widgets are currently placed
  and what each is currently doing -- perhaps surfaced through each
  widget's own titlebar subtitle, `desk.self.setSubtitle`-style, or a
  dedicated overview widget), and ideally a way to notice a likely
  conflict *before* it happens rather than only after, via git log.
  "Forks" and "threads" in this item's own title are placeholders, not
  a settled vocabulary -- may not be the right mental model yet.
  Connects to the already-parked "ownership/in-progress protocol"
  process-tracking question (`TODO.md` has no claim/lock mechanism
  today, which is exactly what let this collision happen silently) and
  to TODO `a762501`'s own in-process MCP server -- once agents have a
  live channel to Desk, "what other sessions are currently active"
  (and maybe "what are they claiming/working on") is a natural
  candidate query for that same channel, which could close part of
  this gap as a side effect rather than needing an entirely separate
  mechanism. Not designed at all yet -- parking as a real, freshly
  -observed problem rather than guessing at a UI.

- **`html`-kind Installed Jobs**

  Surfaced while implementing TODO `7dca383` (Installed Jobs):
  deliberately scoped to `python`-kind only for the first pass (an
  installed job runs with the same unrestricted, no-sandboxing
  in-process access an ordinary `Job`'s own `kind: "python"` already
  has). A `Job` itself supports an `html`-kind variant (a real,
  capability-scoped `kind: "html"` widget instance, Bridge API access
  instead of raw in-process access) -- an Installed Job could
  plausibly want the same durable/versioned/no-reapproval-on-rerun
  treatment for that case too, but nothing in the original request
  asked for it, and it would need its own design pass (what "install"
  even materializes/registers for an `html`-kind job that isn't a
  single script file, how a placed instance relates to
  `desk-installed-jobs/<name>/`'s own multi-file directory, whether
  `desk_run_installed_job` still makes sense as a synchronous
  request/response for something that places a live widget instead of
  just executing and returning). Revisit only if asked for.

- **`desk_list_installed_jobs`/`desk_uninstall_job` MCP tools**

  Surfaced while implementing TODO `7dca383` (Installed Jobs):
  deliberately not added. Per that item's own spec, install + run are
  agent-initiated via MCP, while listing/uninstalling are
  user-initiated via the Installed Jobs widget only -- an agent has no
  documented way to enumerate or remove installed jobs itself today.
  If a real need for either surfaces (e.g. an agent wanting to clean up
  its own installed jobs, or check what's already installed before
  reinstalling), both are a small, mechanical addition on top of the
  existing `DeskWindow.get_installed_jobs_dicts`/`.uninstall_job`
  methods the widget already calls -- just needs a deliberate decision
  to widen the MCP-exposed surface, not a default to back into.

- **Default to authoring an explicitly-requested widget as a real
  project widget, not through tempui/`DefineWidget`**

  Finding 3 of
  `../FEEDBACK/FEEDBACK-DESK-promoted-widget-source-of-truth-2026-08-04-1321.md`
  -- findings 1-2 of that same file are TODO `13f4ad5`, which is scoped
  to those two only. `tempui-custom-widgets.md` currently presents the
  `DefineWidget` -> place -> `[TEMPUI]`-promote flow as *the* way to
  author a real-source widget, with no callout distinguishing "the
  agent decided mid-task that a small, speculative widget would help"
  from "the user explicitly asked for a widget to be built." For the
  latter, round-tripping through `.desk_temp/`, a manual promote click,
  and a source-relocation step serves no purpose. Two parts: (a) a
  second `desk.widgets.discover_widgets(project_dir / "desk_widgets")`
  call merged into the same registry (today only Desk's own repo root
  is scanned, via `DEFAULT_WIDGETS_DIR` in `desk/server/app.py`), so an
  agent can write `desk_widgets/<name>/` (manifest + source) directly
  from the start -- no tempui file, no promote step; (b) a line in
  `tempui-custom-widgets.md` telling agents to prefer that path when a
  widget was explicitly requested, reserving tempui for
  speculative/disposable widgets the agent builds unprompted. Natural
  to pair with any later work generalizing `desk_widgets/` discovery.

  Part (a) above shipped, `kind: "python"` only, as TODO `99eb1bc`
  (`desk.widgets.discover_project_widgets`) -- `kind: "html"` project
  widgets are still exactly what's described above: parked, not built,
  since serving one needs Local Web Server route wiring `99eb1bc`
  doesn't touch. Part (b), the `tempui-custom-widgets.md` prefer
  -real-project-widgets-for-explicit-requests guidance line, is also
  still unwritten either way.

- **A narrower, Bridge-API-style capability surface for
  `desk_widgets/`-sourced `kind: "python"` widgets, instead of full
  unrestricted direct access**

  Raised while implementing TODO `99eb1bc` (project-authored
  `kind: "python"` widgets discovered from a project's own
  `desk_widgets/<name>/`, merged into the live catalog the same way as
  a built-in `widgets/<id>/`). Every `kind: "python"` widget -- built
  -in or project-authored -- runs directly in the Shell's own process
  with no isolation boundary at all (see `design-docs/architecture.md`'s
  Security Considerations): full, unsandboxed access to Desk's own
  live Python objects, the GUI thread, and anything importable from
  the running process. For Desk's own bundled `widgets/`, this has
  always been an accepted tradeoff -- it's reviewed code shipped with
  Desk itself, the same trust level as running any of Desk's own
  scripts directly. `99eb1bc` extends that identical trust level to
  *project*-authored code instead (the same extension Installed Jobs
  and `desk_hmsvc/` already made for their own corners of Desk) --
  reasonable to ship as a starting point (matching those two
  precedents, and because a project widget is something the project's
  own user/agent chose to write), but a strictly bigger attack surface
  than "Desk's own maintainers reviewed this," worth deliberately
  narrowing later rather than leaving as the permanent, only option.

  Not designed: what a `kind: "python"` analogue of the `kind: "html"`
  Bridge API's capability-scoped surface would look like. The `html`
  Bridge API works because a Chromium-hosted widget has no *other* way
  to reach Desk at all except through it (its own process, its own
  `QWebEngineView`, no ambient Python access) -- a `kind: "python"`
  widget's `build()` is a plain Python function already running
  in-process with the entire Shell's live object graph reachable by
  ordinary `import`, so there's no equivalent single choke point to
  gate. Whatever this ends up looking like, it's a real, unscoped
  design question (likely something like: a restricted/wrapped context
  object passed into `build()` instead of ambient imports, enforced by
  convention rather than a hard process boundary, since Python itself
  has no strong in-process sandboxing primitive to build on) -- not a
  quick fix, and not attempted as part of `99eb1bc` itself.

- **Domain Analysis as a Desk built-in**

  `necro-4x`'s Domain Analysis widget (`../necro-4x/custom_widget_src/
  domain-analysis/`, tempui keyword `DomainAnalysis`) generalized itself
  through use: fully dynamic category definitions stored in the document,
  multi-domain support with a picker, nothing project-specific left in
  its code -- the shape of Desk's own content-agnostic built-ins (Sheet,
  Markdown, Editor). Still project-local and never promoted. Needs a
  maintainer decision before any work: adopt wholesale, extract the
  generic core, or keep it as a reference design; then a review against
  the bar Desk holds its built-ins to. If adopted it would inherit
  `set_file`/`OpenWithWidget` (TODO `3b6de01`) and the editor-widget
  base type generically. Cites
  `../FEEDBACK/FEEDBACK-DESK-domain-analysis-as-builtin-widget-2026-08-27-1236.md`.

- **A cross-project `LEARNINGS.md` catalog service**

  Each project's `LEARNINGS.md` is invisible from every other project, so
  a generic gotcha (PyQt6 painting quirks, Wikidata search ranking) is
  rediscovered per project. Proposed: a Desk-level service (same tier as
  `desk_services.transforms`/`popups`) that watches every known Desk
  project's `LEARNINGS.md`, parses each `##` heading into a catalog entry
  (heading, body, source project, mtime), stores the catalog centrally,
  exposes it as e.g. `desk.learnings.search(query)`, plus a built-in
  browsing widget (a natural v1 before the query API). Open decisions:
  how Desk enumerates known projects, where central cross-project state
  lives, the query API shape. Proactive surfacing (auto-matching a live
  situation to an entry) is explicitly out of scope. Related to the
  "online shared useful learnings tool" idea in the agent-memory entry
  above. Cites
  `../FEEDBACK/FEEDBACK-DESK-shared-learnings-catalog-service-2026-08-28-1426.md`.

- **`desk.documents` v2: editing and live change notifications**

  After TODO `8e4711e` (v1 virtualized reads): `desk.documents.write(
  handle, {offset, data})` (or a patch-style call) so a widget need not
  read a whole large file, edit client-side and write it all back, and
  live notifications when the underlying file changes (externally or via
  another widget's write), delivered through the existing
  `desk.events.*` channel with a reserved name like
  `"desk.document.changed"` (`{handle, path}`). The report's point: Desk
  already has three separate watch-and-notify implementations
  (`desk_services.file_watcher`/`HotReloadBroker`, the `[STALE]`
  indicator, `SingleFileWatcher` for `QUESTIONS.md`/`TODO.md`), so this
  should be the forcing function to generalize that shape rather than
  add a fourth. Wait for v1's handle/cache primitives to have a real
  second user before designing. Cites
  `../FEEDBACK/FEEDBACK-DESK-virtualized-document-loader-service-2026-08-04-2043.md`.

- **Micro-tombstoning: how replaced-API documentation eventually leaves the tree**

  Direction from the user (2026-10-03), answering the open question left by TODO
  `df8138a` ("are tombstones ever deleted?"), details deliberately TBD: a process
  called *micro-tombstoning*. The documentation of a replaced API (today kept
  verbatim in the isolated history store, see the guard line in `CLAUDE.md`) is
  **removed from the tree in one commit**, and an **immediate subsequent commit**
  records the removal commit's id together with a few keywords, so that if
  something genuinely needs the old text it can be found in git history (by
  searching for the keywords, then reading the recorded commit). The point is to
  stop the history store from growing forever while keeping the old docs
  recoverable. To work out: where the follow-up commit records the id/keywords (a
  file kept in the tree, the commit message alone, or both); the keyword
  conventions; whether it is per-deprecation or batched; what triggers removal
  (age, a release, evidence nothing uses the old API); how it interacts with the
  isolation rules (no current doc may point at the history store, so the pointer
  must live somewhere agents don't load); and whether the tombstones themselves
  (the stubs in code) are ever removed or only their docs. Related: TODO
  `df8138a`, `design-docs/deprecation-process.md`.


- **`desk_declare_watched_directory(path, kind)`: project-declared locations for Desk content**

  From `../FEEDBACK/FEEDBACK-DESK-project-widgets-directory-confusion-2026-09-19-1734.md`
  (bigger-picture suggestion). Desk hardcodes a conventional location for each kind of
  project content (`desk_widgets/`, `desk-installed-jobs/`, `desk-schemas/`,
  `.desk_temp/widgets/`, `.desk_temp/schemas/`), which gives no flexibility to a project where
  Desk-related code is a small part of a larger tree, and makes agents guess the current
  correct name from docs that can drift. Suggested: an MCP API (something like
  `desk_declare_watched_directory(path, kind)`, or a small family of calls) that registers an
  arbitrary directory tree as somewhere Desk should watch for a given kind of content (real
  widgets, Installed Jobs, schema files, ...), not limited to one fixed location or to the
  project root. The registered list would live in the project's `.desk` file (per-project,
  versioned with the rest of the Desk configuration) and be introspectable, so "what directories
  does this project declare for widgets?" is a live, queryable fact instead of a doc an agent
  must trust. To work out: the set of `kind`s, whether the conventional directories remain as
  defaults, how overlapping/duplicate declarations and id collisions across directories resolve,
  and how this interacts with `discover_project_widgets` (TODO `99eb1bc`).
  **Folded into** the "What belongs in `.desk` vs `.desk_temp/`" item below, which
  supersedes this one: declared directories become part of the `.desk` file's
  project metadata there.


- **What belongs in `.desk` vs `.desk_temp/`: `.desk` as project metadata only, plus view templates**

  Consider redesigning which information is stored in the `.desk` file and which in
  `.desk_temp/`. Motivation: in a more complicated project where Desk is a guest, Desk
  should not force the top level of the project to fill up with Desk-specific files and
  directories.

  Proposal:
  - **`.desk` holds only metadata about the project.** For example:
    - A relative reference to the expected location of `.desk_temp/`. That location is
      hard-coded today; it could be made configurable later.
    - Every known-blessed project directory: if a directory such as `./desk_*/` exists,
      `.desk` records its relative path and the type of blessing it carries (for example
      `widget-source`). This **incorporates and supersedes** the "`desk_declare_watched_directory(path, kind)`"
      parking-lot item above (agents requesting that new directories be blessed): the
      MCP call to request a blessing would write into this part of `.desk`, and the
      conventional directories (`desk_widgets/`, `desk-installed-jobs/`, `desk-schemas/`,
      and so on) would become defaults rather than the only possibility. Not just the
      directories Desk already knows about: the same mechanism would cover
      `./desk_non_desk/` (see the parked non-desk service dependency item below).
  - **`.desk` does not contain the locations of specific widgets.** (Placed-widget
    state is the part to move out; see the next point.)
  - **View templates: a new Desk concept.** A view template can be stored in source
    control and holds a list of placed widgets. The `.desk` file can reference one view
    template as the thing to load when there is no local `.desk_temp/` directory, so a
    fresh checkout gets a sensible starting layout instead of an empty canvas.

  To work out (not decided): where the live, per-user layout state lives once it leaves
  `.desk` (presumably `.desk_temp/`, which is gitignored); migration of existing `.desk`
  files, which today carry placed widgets and `custom_widgets[]` entries (including the
  frozen `capabilities` copy, see TODO `8bbc484`); whether a view template stores widget
  state or only placement; how a template handles widgets that do not exist in the new
  checkout; the set of blessing types and how overlapping or duplicate blessings and id
  collisions resolve; and how this interacts with `discover_project_widgets` (TODO
  `99eb1bc`) and the shared-libraries work (TODO `9bed685`). This changes what agents
  need to know about project layout, so when it is worked it needs a dedicated doc and
  tempui changelog entry.


- **Non-desk service dependency (NDS): a Desk concept for services Desk doesn't own**

  **Note: this is trying to be a secure, generalized design for something Desk doesn't
  really need at that level.** The motivating case is one project's local Postgres plus a
  Node server (see the parked FEEDBACK file). Much of the design below (an approval state
  per service, a standard bridge contract, isolation from Desk, a manager widget) is
  generality and security machinery that outweighs the problem at hand. Before picking this
  up, look for a much smaller version: for example only docs that say how a widget, job or
  hmsvc should reach a non-Desk service, or one hmsvc per service. Parked at the user's
  request (2026-10-10); this item replaces TODOs `0de7685` and `59f9dae`.

  Origin: `../FEEDBACK/parkinglot/FEEDBACK-DESK-external-service-dependency-concept-2026-08-03-1634.md`
  (moved there when this was parked). hmsvc now covers part of that request (Desk-owned
  Python services); hmsvc health-check and auto-restart stay as TODOs `0486102` and `c48aba6`.
  Related items kept elsewhere: the `.desk` vs `.desk_temp/` item above (the single NDS
  source-directory field would be part of `.desk` metadata), and the "managed external
  subprocess" primitive in the Transforms-dependencies item near the top of this file, which
  the batch-ingestion FEEDBACK also wants (`investigations/feedback_review.md`).

  **Design as discussed (2026-10-10):**
  - **`.desk` carries one NDS field: the NDS source directory.** Everything else lives in
    each NDS's own `nds.json`, by analogy with `widget.json`. For now the directory is always
    `desk_non_desk`, but it is a field rather than a hard-coded name so the `.desk`
    redesign can move it. The MCP provides a way to request a directory for an NDS given a
    label; Desk ensures the source directory exists and then the label subdirectory.
  - **Runtime model.** Desk holds a map keyed by label with one NDS object for every
    subdirectory of the source directory. Each object has `ensure()` and `shutdown()`, which
    call whichever corresponding scripts `nds.json` references. `ensure()` returns the
    *bridge*, an object with no type guarantees; `nds.json` points to a Python file with a
    function named `bridge`. "Ensure" rather than "start" because Desk doesn't own what an
    NDS represents (a Postgres daemon, a cloud provider, possibly Claude itself someday).
  - **No status concept in Desk.** A bridge may offer its own, but Desk can't rely on one.
  - **Principles agreed:** (A) an NDS represents something Desk neither owns nor controls;
    (B) not every non-desk service needs one, since a widget can use a web service directly,
    and an NDS earns its place when Desk, jobs and hmsvc services would otherwise each
    re-write the same access code (several widgets on different Postgres databases should
    each get an hmsvc middle-tier, and none of those should re-implement "access the local
    Postgres"); (C) an NDS may be isolated from Desk but needn't be, must add no
    dependencies to Desk itself, and may own a process it must shut down cleanly on Desk
    unload (so Desk calls a shutdown API then); for Postgres that means a shell script that
    ensures the daemon is running and starts the owned process (Python in a custom venv, say),
    in-Desk-process bridge code that talks to the owned process by whatever IPC fits, and a
    shutdown handler; Desk requires only the in-process bridge, with standard
    placement and naming for the startup/shutdown scripts and the rest of the code;
    (D) design with upcoming rearchitectures in mind but don't write code to get there;
    (E) NDS implementations own themselves but should follow best practice, e.g. no secrets
    in code.
  - **Trust model: deliberately not built.** A per-NDS approval state (`Unknown | Denied |
    Enabled`, with `ensure()` rejecting while `Unknown` and queueing a notification) was
    considered and dropped: it would be obnoxious to the user, and its security posture runs
    against how Desk works today (project code such as widgets and hmsvc services is already
    trusted). An NDS would be trusted like other project code. A **zero-trust approach** is
    a possible future, but a very different way of thinking about Desk as a whole, not a
    feature to bolt onto NDS.
  - **Still open:** how a separate process (a job or an hmsvc service) reaches an
    in-process bridge; when `ensure()` is called (on project load, lazily on first use, or
    manually); which fields `nds.json` has beyond the bridge and script references; what
    triggers `shutdown()` (Desk quit, perhaps a desk switch) and what happens when it hangs;
    the manager widget's scope; and whether the MCP offers anything beyond requesting a
    directory. From the FEEDBACK file, not covered at all: a visible "starting dependency..."
    state in the widget's own chrome, and project-level shared service definitions.
  - **Rule kept from the FEEDBACK discussion:** no `depends_on`-style field in widget
    manifests or `.desk` files for hmsvc (a widget finds an hmsvc by its localhost URL and
    port from Desk's shared state); TODO `ed25783` confirms none exists.

  **Folded-in TODO `0de7685`** (the earlier, pre-discussion text, superseded by the design
  above where they differ; it assumed start/health-check/stop scripts, instances stored in
  `.desk`, per-agent registration through the MCP and a manager widget):

  0de7685. Non-desk service dependency: a new Desk concept for an independent daemon a project
     relies on that Desk neither starts nor owns (the motivating case is a local Postgres cluster; see
     `../FEEDBACK/FEEDBACK-DESK-external-service-dependency-concept-2026-08-03-1634.md`). Distinct from
     hmsvc, which supervises Python services Desk itself launches. Prioritized on request. Parts:
     (a) The concept itself: stored in the `.desk` file, with individual instances registerable by
     agents through the MCP (an MCP tool to add/list/update/remove a registration).
     (b) A widget to manage these dependencies: list them, show start/health/stop state, and run the
     available actions.
     (c) Each instance may have optional associated Python scripts, kept in a subdirectory of an
     ensured `./desk_non_desk/` directory, to start, health-check and stop it (Postgres would have no
     stop option, for example), plus a Python bridge so Desk, `kind: "python"` widgets, jobs and
     hmsvcs can reach it (for Postgres, whatever light wrapper is needed around the relevant Python
     dependencies). Every script is optional.
     (d) Guidance: a non-Python (html) widget that wants one of these should go through an hmsvc
     middle-tier built for it, rather than reaching it directly.
     Needs a design pass first (registration schema, script contract, how the bridge is exposed,
     capability and trust model for running project scripts), and a dedicated agent-facing doc plus
     tempui changelog tag/entry per `development-process.md`. Related: TODO `59f9dae` (docs),
     `0486102`/`c48aba6` (hmsvc health-check / restart).

  **Folded-in TODO `59f9dae`** (docs; depends on this feature existing):

  59f9dae. Update the agent-facing docs (tempui porting and hmsvc docs, plus the "Known gaps" text in
     the porting doc about external service dependencies) to say that an agent that wants to write a
     Node HTTP service should build and manage it as a non-desk service dependency and, as needed, an
     hmsvc middle-tier. Depends on TODO `0de7685`. Wording/guidance change to tempui docs, so mint a
     changelog tag + entry.

- **Widget logs / recording: design limits to revisit**

  Left over from the agent/widget command-query work (TODOs `1f74c27`, `9df5246`, `51db3bd`;
  `plans/agent-widget-command-query.md`). None is urgent:

  - Logs are memory-only (cleared on a Desk switch or quit); consider optional persistence.
  - A widget's JS cannot learn its own instance id, so log names rely on a random suffix the widget
    keeps in `getLocalStorage`; consider exposing the instance id (e.g. `desk.self.instanceId`).
  - The transcript's absolute times can be off by up to the microphone's start-up time
    (`started_at_ms` is stamped just after capture starts); unmeasured.
  - The pasted transcript note is always on; consider a disable option.

- **Agent-accessible diagnostic widgets as a hand-off pattern**

  Parked (the user wants to think more about whether and how to formalize this, and whether it would
  actually be useful). The approach, as first used for the text-focus-stability investigation
  (`investigations/text-focus-stability.md`; TODOs `b4d99a1`, `00ea6b3`, `9e74c40`): when a bug is
  intermittent and only reproducible while the user works, hand the investigation off *inside Desk*
  instead of asking the user to describe it from memory:

  1. Put the instrumentation in Desk itself, switchable and cheap when off, writing into a named
     widget log (`desk.widget_logs`).
  2. Give it a small `kind: "python"` interface widget that can start/stop the instrumentation, show
     its log live, and listen for the `recording`/`stopped_recording` desk events so it runs while
     the user is dictating a description of what they are doing.
  3. Write an agent-facing doc so an agent can ask for the widget to be placed on the canvas for the
     user, then read the log (`desk_query_widget_log`) and the timecoded transcript and correlate
     them, continuing the investigation interactively without a human relaying what they saw.

  Open questions: is "instrumentation + interface widget + agent doc" a reusable shape (a template, a
  checklist in the development process, a generic "diagnostic session" widget) or only worth doing
  case by case? How should the user's narration, the log and the agent's analysis be kept together
  (an investigation doc, a session directory)? What privacy rules apply to agent-readable logs
  (e.g. no typed characters)?

- **A safe way for an agent to modify and reload Desk's own in-process MCP server**

  Surfaced while planning TODO `c33657f` (`desk_git_commit`, `plans/desk-git-commit-mcp-tool.md`):
  that change touches `src/desk/shell/desk_mcp_server.py`/`desk.claude_session.ClaudeSession` --
  the exact in-process MCP server and session machinery backing *this* agent's own live tool
  connections. There is currently no safe way for an agent running inside a live Claude (Desk)
  session to modify that server and have it reload without risking its own session -- unlike a
  `kind: "html"`/`kind: "python"` widget, which already has a real hot-reload story (edit, see
  `[STALE]`, click to rebuild). The only workaround right now is "implement and verify it on a
  separate checkout/worktree or via a different agent/session entirely," which works but means any
  change to Desk's own MCP tool surface structurally can't be done by the live session that would
  otherwise most naturally want to pick it up (e.g. an agent iterating on its own tool surface based
  on friction it just hit).

  Not scoped or designed at all -- just noting the gap exists, since it will keep recurring for any
  future change to `desk_mcp_server.py`'s tool set, not just this one. Open questions: is this even
  desirable (self-modifying your own live tool surface is a real safety question, not just an
  engineering one -- see this file's own "Agent-synthesized input events" entry above for the kind of
  careful scoping a capability like this would need), and if so, what would a safe reload story
  actually look like (a new session replacing the old one cleanly? a restart-and-resume? something
  narrower, like a dry-run/staged-apply step a human confirms before it takes effect)?

- **Runtime warning when a project `kind: "python"` widget builds a raw `QComboBox`**

  From `../FEEDBACK/FEEDBACK-DESK-painted-combo-crash-and-enforcement-gap-2026-10-16-1836.md` (suggestion 3, second layer). A static check (TODO `21e6e04`) can't reach `desk_widgets/<name>/widget.py` in other
  repos; the feedback proposed a loud, visible warning (like the `[ERROR]`/`[STALE]` titlebar badges) naming
  `PaintedComboBox` and the conventions doc when such a widget constructs one. Patching `QComboBox` at load time to detect it
  was judged too risky. Not scoped.

  **User comment:** this might make a case for the ux DSL -- if widgets declare dropdowns through Desk's own UI description
  rather than raw Qt, the right control is used by construction and there is nothing to detect.

- **Real (non-offscreen) GUI verify script for embedded popup placement**

  From `../FEEDBACK/FEEDBACK-DESK-painted-combo-popup-coordinate-origin-bug-2026-10-16-1730.md`. `QT_QPA_PLATFORM=offscreen` misled the combo investigation twice. A script run from an agent's own shell in the
  real logged-in macOS session -- `QTest.mouseClick` plus `QScreen.grabWindow` -- would reproduce and verify popup placement
  with no Desk restarts or user involvement.

- **Rule: UI-positioning fixes under `QGraphicsProxyWidget` aren't resolved until checked on real screen pixels or live**

  From `../FEEDBACK/FEEDBACK-DESK-painted-combo-popup-coordinate-origin-bug-2026-10-16-1730.md`. A passing headless test or an object's own geometry getter agreeing with the requested value is not enough
  evidence; both were wrong in the combo investigation. Candidate `development-process.md` rule, not yet adopted.

- **Real-compositor screenshot MCP tool (or `real=True` on the existing ones)**

  From `../FEEDBACK/FEEDBACK-DESK-painted-combo-popup-coordinate-origin-bug-2026-10-16-1730.md`. `desk_screenshot_widget`/`desk_screenshot_desk` use `QWidget.grab()`, which is blind to separate top-level
  windows (popups, tooltips, dialogs). An in-process `QScreen.grabWindow(0)` capture was what finally broke the combo case open.

- **Hot reload for isolated, stateless shell modules**

  From `../FEEDBACK/FEEDBACK-DESK-painted-combo-popup-coordinate-origin-bug-2026-10-16-1730.md`. `src/desk/shell/*.py` isn't hot-reloadable, so each combo fix attempt cost a full Desk restart and the user's
  participation. A narrow path for stateless modules like `painted_combo.py` would cut most of that cost.

- **Executive Function Helper Mode**

  A mode that helps the user stay on track and capture stray thoughts without losing them or derailing the current work.
  Candidate features:

  1. **Per-turn goal prompting.** Add extra prompting to each user turn (except turns that are answering a question from
     the agent) stating the current goal. If the turn seems to be veering off-track, the agent offers to put that train of
     thought into a parking lot item.
  2. **Dump scratch to Claude.** A button on the scratch widget that dumps the scratch contents into a new Claude (Desk)
     widget.
  3. **Clone the current agent.** Investigate how practical it is to duplicate the current context, so the current agent
     can be quickly cloned with all of its context. Then neither the user nor the agent has to wait for a parking lot item
     to be written; the clone can write it (or run with the tangent) while the original carries on.
  4. **Parking lot MCPs.** MCP tools for parking lot item CRUD (create, read, update, delete).

- **Cross-session / cross-project "work in flight" visibility** (`../FEEDBACK/FEEDBACK-DESK-no-mcp-for-cross-agent-tasks-and-feedback-2026-10-21-0859.md`, item 3)

  An MCP query for "what work is currently in flight" scoped to this project or to a project declared related to it, so a
  collision (another agent session committing to a sibling project that touches the same files) surfaces proactively rather
  than via an incidental `git status`. Open design questions: how a "related project" is declared (formalizing something like
  a per-project notes convention), what counts as "in flight" (claimed handoff requests, uncommitted changes, recent commits),
  and how it composes with the handoff store from TODO `e814eaf`. Not ready to act on.

- **Sandboxes for Desk-authored code** (user proposal, with TODO `d35f298`'s spike, moved here from `TODO.md`)

  **Why parked:** Desk's maintainer has identified all of this (the proposal and the TODO items below) as
  distractions from replacing these all with DSLs.

  **The goal, from the user:** a set of sandboxes for Desk-authored code with various kinds of access to the filesystem
  and to Desk internals. Most widgets, and even installed jobs, probably should not run in Desk's process or touch its
  internal data structures. When they do use the filesystem they should generally see a limited, simplified view that
  makes them easier to write, less accident-prone and more portable. Desk "services" should be available to Python and
  Rust widgets/jobs through an API, as they are to HTML widgets.

  Extends `design-docs/isolation.md`, whose v1 deliberately does not confine in-process Python widgets. Related:
  `../FEEDBACK/FEEDBACK-DESK-virtualized-file-system-access-for-widgets-jobs-transforms-and-pipelines-2026-11-24-1612.md`.

  **Assessment so far (discussed, not decided or planned):**

  1. Sandboxing means a separate process. An in-process "limited API" is only a convention. Python installed jobs,
     tempui Python `Job`s, `DeskProc`s and Python transforms are in-process today.
  2. Simplifying the filesystem and enforcing limits are separate jobs. A virtual filesystem API helps authors but can
     be bypassed with `open()`; an OS sandbox enforces, but macOS Seatbelt allows or denies real paths and cannot remap
     them. Offer both of: **API only** (default; nearly all direct file access denied; leaks least, but path-based
     libraries do not work on project files) and a **staged directory** (private directory, inputs copied in, outputs
     collected; normal file code works, at the cost of copying and sync rules; give it an uninformative real path).
  3. Widget UI is the hard part. Suggested: a sandboxed widget has an HTML UI with an optional sandboxed Python or Rust
     backend, and native Qt widgets stay a visibly trusted tier. Do not count on embedding another process's window in
     the zoomable canvas on macOS.
  4. One protocol (same operations, capabilities, errors) for HTML, Python and Rust, with thin clients. The Bridge is
     already the choke point with per-instance credentials, and hmsvc services already use it from a Python subprocess.
     Rust exists for installed jobs, not (per the design doc) as a widget kind.
  5. Keep the set of sandboxes small: a few named profiles plus declared mounts (project read-only or read-write,
     `.desk_temp`, scratch, blobstore, network).

  **Suggested order:** design doc; Python Bridge client; Python jobs in a confined subprocess as the first end-to-end
  proof (see parked TODO `6e51e9f`, below); virtual filesystem mounts; transforms and `DeskProc`s (`DeskProc`s need new API calls
  first); widgets.

  **Open question for the user (changes the project's size most):** is "HTML UI plus a sandboxed backend" acceptable for
  new non-trusted widgets, or must native PyQt UI be sandboxable too?

  **The parked spike, original text** (parked as a distraction from replacing these with DSLs, per Desk's
  maintainer):

  d35f298. Spike: run `kind: "python"` widgets, in-process transforms, python
  installed jobs and tempui python `Job`s/`DeskProc` scripts out of
  process, to learn what the proxy cost really is -- today they run in
  Desk's own process with full access, so isolating them means a process
  boundary and proxying their Qt UI. Timeboxed investigation, not a rewrite:
  try one simple widget in a child process rendering through an existing Qt
  embedding or remote-view mechanism, measure latency/complexity, list what
  breaks (`current_context` hooks, signals, focus, file dialogs), and
  recommend either a path forward or "keep python widgets as the trusted
  tier." Depends on TODO `2924940`.

  **The parked confinement runner, original text** (parked as a distraction from replacing these with DSLs, per
  Desk's maintainer):

  6e51e9f. Confined subprocess runner (`desk.confine`): one small interface for
  "run this command confined to these paths with this network policy", with a
  **macOS Seatbelt backend** (`sandbox-exec` profile generated per run --
  deprecated but still functional and what comparable tools use). Use it for
  hmsvc services and Rust installed jobs first (the only things that are
  already subprocesses -- python installed jobs and tempui python `Job`s run
  in-process today, see TODO `d35f298`). Cover
  a profile that allows the project directory and `.desk_temp`, denies other
  user files, and makes network opt-in; confirm behavior with real runs, not
  assumed; a clear error when the sandbox itself fails to start. Design the
  interface so a Linux backend (bubblewrap/Landlock) can slot in later without
  changing callers. Depends on TODO `2924940`.

  **The parked `claude` confinement item, original text** (parked as a distraction from replacing these with DSLs,
  per Desk's maintainer):

  172b236. Confine the `claude` subprocess: evaluate Claude Code's own sandboxing
  option against a Seatbelt wrapper from TODO `6e51e9f`, building on the
  existing scoped-session code (`ClaudeSession` `allowed_paths`, whose
  `PreToolUse` hook is a real boundary only for the tools it covers --
  Bash is deliberately excluded there). Decide which to use, wire it into
  `ClaudeSession.start()`, and keep Desk's own MCP server and the tempui
  channel working inside it. Verify with real sessions that an out-of-scope
  read or write is actually denied under each permission mode, including
  `bypassPermissions`. Depends on TODOs `2924940` and `6e51e9f`.
