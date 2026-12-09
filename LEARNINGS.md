# Learnings

Unexpected corner cases, non-obvious library/API behavior, and mistakes worth not repeating, recorded for whoever (human or agent) works on this codebase next. See `development-process.md`'s Learnings section for what belongs here and the workflow for adding to it.

## `cargo build` writes to the project root, not just `target/` -- and `cargo`/`rustc` may not be on a launched app's own `PATH` even when `rustup` installed them

Two related gotchas found while building TODO `94a2fa2`'s `rust`-kind Installed Jobs, both the kind of thing "should have been obvious" only after hitting them for real:

1. **`cargo build` doesn't confine its own writes to `target/`.** The first build without an existing lockfile also writes/updates `Cargo.lock` at the project root. Any scheme that hashes a directory's contents to detect "did the source change" (this project's `compute_version_hash`, reused from the custom-widget staleness check) must exclude *both* `target/` and a root-level `Cargo.lock`, or the very first real build of a freshly-installed job silently invalidates its own just-granted approval, requiring the user to reapprove a job that never actually changed. Caught directly: `tests/verify/verify_installed_jobs_rust.py`'s own second-run check failed with exactly this `ValueError` the first time it was written (only `target/` was excluded at that point) -- not something reasoned out in advance, a real test failure. Don't assume a build tool's writes are confined to its own designated output directory; verify by actually building and re-hashing, not by reading the tool's docs for where it "puts build output."
2. **A toolchain installed via `rustup` (or similar) isn't necessarily on every process's `PATH`.** `rustc`/`cargo` were confirmed installed (`~/.cargo/bin/`) on the machine this was developed on, but absent from `shutil.which`'s view in at least one real shell/process context on that same machine -- `rustup`'s installer typically appends to interactive shells' own startup files, which a GUI app (or a script/tool invoked some other way) won't necessarily have sourced. Don't assume `subprocess.run(["cargo", ...])` will just resolve the way it reliably does for tools this codebase already shells out to (`node`, `tsc`, `git`); check `shutil.which` first and fall back to the well-known install location (`~/.cargo/bin/cargo`) rather than letting a real, working toolchain produce a confusing `FileNotFoundError`.

## `contextlib.redirect_stdout`/`redirect_stderr` swap `sys.stdout`/`sys.stderr` process-wide, not per-thread

Both temporarily reassign the module-level `sys.stdout`/`sys.stderr` for the duration of their `with` block -- which affects *every* thread in the process, not just the one that entered the context manager. A background thread capturing a script's own output this way (`desk.installed_jobs.run_script`, mirroring the pre-existing `Job` mechanism's `widgets/job_runner/widget.py`'s `_run_python_job`) will silently swallow a `print()` (or `logging` output through a `sys.stderr`-backed handler) issued by any *other* thread during that same window -- it lands in the capturing thread's `io.StringIO` buffer instead of reaching the real terminal, with no error or warning of any kind.

Caught directly while writing `tests/verify/verify_installed_jobs.py`'s non-blocking-run test (TODO `888b537`): two `check(...)` calls (which `print()`) placed between starting a background job (that does `time.sleep(0.2)` inside its own `redirect_stdout` block) and waiting for it to finish simply never appeared in the test's output -- no hang, no exception, no exit-code difference, just silently missing lines from a check count that otherwise looked internally consistent. Confirmed by isolating the exact same call outside the test harness and observing the same vanishing prints.

If output performed by one thread appears to just disappear (not error, not hang) while another thread is doing anything with `contextlib.redirect_stdout`/`redirect_stderr`, suspect this first. There's no general fix beyond avoiding the pattern for anything that must run concurrently with other threads' own stdout/stderr use -- when writing a test that spans a `redirect_stdout` window on another thread, capture whatever conditions you need to check into plain variables first, and defer every `print`-performing assertion until after that window has closed (e.g. after `event.wait()`/`thread.join()` confirms the capturing block has already exited).

## `ClaudeAgentOptions(cwd=..., add_dirs=...)` and `can_use_tool` are not filesystem access boundaries -- only a `PreToolUse` hook actually is

Both look like they should restrict which files a session can reach --
`cwd`/`add_dirs` are literally named "additional directories Claude can
access," and `can_use_tool` is the SDK's own tool-approval callback.
Neither one enforces anything by itself, confirmed directly with real
sessions (TODO `0529501`, `plans/scoped-claude-session-api.md`):

- A `Read` for an absolute path outside `cwd`/`add_dirs` doesn't error
  or get silently blocked -- it just triggers an ordinary
  `permission_request`, exactly like any other gated action (e.g.
  `Write`), and succeeds once allowed. `cwd`/`add_dirs` only change
  which calls the CLI's own heuristics treat as "ask" vs. "auto-allow";
  they carry no security meaning on their own. (The installed
  `claude_agent_sdk` package's own `SandboxSettings` docstring says the
  same thing about filesystem restriction generally: it's "configured
  via permission rules... not via these sandbox settings.")
- `can_use_tool` is skipped entirely under
  `permission_mode="bypassPermissions"` (its own docstring: "not
  invoked for tool calls already permitted by... permission_mode...
  since those never reach a prompt") -- a caller relying on it as the
  enforcement point would have a scoping mechanism a plain mode choice
  silently defeats.
- A `PreToolUse` hook (`ClaudeAgentOptions(hooks={"PreToolUse": [...]})`,
  returning `{"hookSpecificOutput": {"hookEventName": "PreToolUse",
  "permissionDecision": "deny", ...}}`) is the actual boundary --
  confirmed to still deny an out-of-scope path even under
  `bypassPermissions`, the one mode `can_use_tool` can't touch at all.

If something needs a real, trustable restriction on what a Claude Agent
SDK session can touch (not just a UI-level approval gate), reach for a
`PreToolUse` hook doing real per-call input-checking, not `cwd`/
`add_dirs`/`sandbox`/`can_use_tool` -- and verify with a live session
under `bypassPermissions` specifically, since that's the mode that
silently defeats every mechanism except the hook.

## `claude_agent_sdk.tool`'s `{name: type}` shorthand schema marks *every* key required -- there's no way to declare an optional argument with it

`@tool(name, description, {"a": str, "b": str})` looks like it should let a caller omit `b`, the same way an ordinary Python function with a default would. It doesn't: `SdkMcpTool`'s internal `_build_schema` (`claude_agent_sdk/__init__.py`) turns that shorthand into `{"type": "object", "properties": {...}, "required": list(properties.keys())}` -- every key in the dict becomes `required` in the resulting JSON Schema, unconditionally, regardless of whether the handler itself treats a missing key as optional (e.g. via `args.get(...)`).

Confirmed directly by reading the installed SDK's own source (not assumed from docs) while adding `desk_run_installed_job`'s optional `config_path` argument (TODO `7dca383`) -- the shorthand would have silently made the SDK require it on every call.

To declare a genuinely optional parameter, skip the shorthand and pass a full hand-written JSON Schema dict instead (the `tool()` decorator's `input_schema` accepts one directly -- `_build_schema` returns it as-is when it already has `"type"`/`"properties"` keys): `{"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["a"]}`.

## Some `tests/verify/` scripts hardcode a sibling checkout's absolute path as `REPO_ROOT` -- they silently test the *wrong repo* from any other checkout

About 29 of the ~133 scripts in `tests/verify/` set `REPO_ROOT = Path("/Users/mphair/inadvisable-adventures/desk")` (a literal, hardcoded absolute path to one specific checkout) instead of the portable `REPO_ROOT = Path(__file__).resolve().parents[2]` the other ~14 already use. Running one of the hardcoded-path scripts from a *different* checkout (e.g. a `desk-dev-2` worktree/clone) does not fail and does not error -- it silently imports and tests the *other* checkout's code (`sys.path.insert(0, str(REPO_ROOT / "src"))` plus `spec_from_file_location(..., REPO_ROOT / "widgets" / ...)` both point there), so every check can report `PASS` while validating code the current session never touched.

Found directly while adding coverage for `widgets/claude_desk/widget.py` changes in a `desk-dev-2` checkout: `tests/verify/verify_claude_desk_widget.py` kept passing before *and* after edits that should have changed its own assertions' outcomes, because it was actually exercising `/Users/mphair/inadvisable-adventures/desk`'s copy of the same file the whole time. Fixed for that one script (the one directly gating this session's own verification) by switching it to the relative form -- the other ~28 are unfixed, tracked as a real, separate item (surfaced to `PARKINGLOT.md` rather than fixed in-line here, per `shared_development_process.md`'s "surfaced during work on something else" guidance).

Before trusting a `tests/verify/` script's `PASS` result as evidence about *this* checkout, check its `REPO_ROOT` line -- a hardcoded absolute path means it may not be testing the code you think it is.

## `QWidget.graphicsProxyWidget()` does not bubble up from a child to its embedding proxy

If a `QWidget` is embedded in a `QGraphicsScene` via `scene.addWidget(widget)`, only that exact widget's `graphicsProxyWidget()` returns the real `QGraphicsProxyWidget` — a *child* of that widget's own `graphicsProxyWidget()` returns `None`, even though it's just as embedded. Confirmed directly: constructing a parent/child pair and embedding only the parent, `child.graphicsProxyWidget()` is `None` while `parent.graphicsProxyWidget()` is not.

To find the enclosing proxy from a descendant widget, use `self.window().graphicsProxyWidget()` instead — `QWidget.window()` correctly walks up to the top-level embedded ancestor.

## An embedded/scene-level mouse press must call `event.accept()` to keep receiving the rest of the drag

`QGraphicsScene` (and the `QGraphicsProxyWidget` embedding machinery) only continues delivering `mouseMoveEvent`/`mouseReleaseEvent` to whichever item accepted the initial `mousePressEvent`. If a widget's `mousePressEvent` handler does its bookkeeping but never calls `event.accept()` (e.g. delegates to the base `QWidget` implementation, which leaves it unaccepted), the widget receives exactly one press event and nothing else — no error, no exception, the interaction just silently does nothing beyond the initial click. If a click-and-drag interaction "does nothing," check this before suspecting the drag math itself.

## Mouse events delivered *into* a `QGraphicsProxyWidget`-embedded widget don't reliably reflect real screen coordinates once the view is zoomed

`event.globalPosition()`, `event.position()`, and `event.scenePosition()`, all read from the `QMouseEvent` that `QGraphicsProxyWidget` synthesizes when forwarding a scene-level event down into an embedded child widget, were each tried as the basis for computing on-screen drag deltas — all three gave different, scale-dependent wrong answers once the enclosing `QGraphicsView` was at a non-unity zoom level (confirmed on real trackpad hardware, then reproduced with synthetic `QMouseEvent`s routed through the view). Reliable only at scale = 1.0, which is why the bug went unnoticed until someone actually zoomed out.

Don't compute interaction deltas from an *embedded* child widget's own mouse events when the result needs to stay correct across zoom. Instead, handle mouse events on the top-level view itself — it isn't embedded in anything, so its own coordinates are the real ones — and hit-test which child widget (if any) the press landed on, driving the whole interaction from there. See `design-docs/widget-ux.md`'s Zoom-Correct Dragging section for the actual fix.

## `importlib`-loading a module writes `__pycache__` into its own source directory by default

`importlib.util.module_from_spec` + `exec_module` compiles and caches bytecode into a `__pycache__/` next to the source file, same as a normal `import` would. If something is recursively watching that same directory for source changes (a hot-reload watcher, say), the very first load of a widget's module creates a file inside the watched tree and immediately, spuriously triggers a "source changed" event — before anyone has actually edited anything.

Wrap the load in `sys.dont_write_bytecode = True` (save and restore the previous value around just that call) to suppress it.

## `QGraphicsView.centerOn()` is silently clamped by the scene's current bounding rect

Without an explicit `setSceneRect(...)`, a `QGraphicsView`'s effective scene rect is derived from wherever the currently-placed items happen to be. Asking to center on a point outside that rect doesn't error — it just lands somewhere else (as close as the implicit rect allows), silently. This broke restoring a saved pan position that wasn't near whatever widgets currently exist on the canvas.

If a view's pan position needs to be persisted/restored to an arbitrary point, give it a large, fixed `sceneRect()` up front rather than relying on the auto-computed one.

## `QSizeF`/`QPointF`-derived values are floats, but `QWidget.resize()` needs ints

`QGraphicsProxyWidget.size()`/`.pos()` return `QSizeF`/`QPointF` (floats). Round-tripping one of these through JSON and back, then passing it straight to `QWidget.resize(width, height)`, fails with a confusing "arguments did not match any overloaded call" `TypeError` rather than an obvious type error — `resize()` only accepts `int`. Round to `int` explicitly wherever a persisted/computed float size needs to become an actual widget resize.

## Constructing a `QNativeGestureEvent` with `dev=None` segfaults the process

When synthesizing a `QNativeGestureEvent` for testing (e.g. to simulate a trackpad pinch), passing `None` for the pointing-device argument crashes the whole Python process with a segfault — no exception, no traceback, just gone. Use a real device instead: `QPointingDevice.primaryPointingDevice()`. Real hardware always supplies a valid device, so this only matters for constructing test events by hand.

## Prefer `git commit -F <file>` over an inline heredoc for commit messages in this environment

`git commit -m "$(cat <<'EOF' ... EOF)"` intermittently fails in this shell with `unexpected EOF while looking for matching`. Root cause found (TODO `8e8db18`, `plans/heredoc-apostrophe-root-cause.md`), precisely reproducible with no `git` involved at all: a `$(...)` command substitution containing a heredoc whose body has an odd number of literal apostrophe (`'`) characters fails every time, regardless of delimiter quoting style; an even count, a bare heredoc with no `$(...)`, a `$(...)` with an apostrophe but no heredoc, and backtick substitution (`` ` ` ``) with the exact same heredoc all work fine. Minimal, git-free reproduction:

```sh
echo "$(cat <<EOF
one apostrophe here: '
EOF
)"
```

This points at something in the surrounding tool/sandbox layer that specifically handles `$(...)` command substitutions and re-wraps the command text without escaping an embedded, unbalanced single quote (consistent with "even count is fine, odd fails" -- an odd count prematurely closes some outer single-quoted wrapping the even case coincidentally still balances) -- not a bug in `bash` itself or in this project, and nothing to patch from inside this repository. Writing the message to a scratch file and using `git commit -F path/to/file` avoids the whole pattern (not just the apostrophe) and remains the right, permanent workaround. A narrower fix for any other `$(...)`-plus-heredoc use case: keep the apostrophe count even, or use backtick substitution instead of `$(...)`, or just avoid nesting a heredoc inside `$(...)` at all.

## A `Qt.WindowType.Popup` widget can silently self-destruct during headless testing

A widget shown with the `Popup` window flag (used for `WidgetSpawnMenu`, matching how `QMenu` behaves) auto-closes when it isn't the real, active, window-manager-focused window — which it never is in this offscreen/headless test environment. Combined with `WA_DeleteOnClose`, calling `app.processEvents()` any time after `.show()` can tear down and delete the underlying C++ object out from under you, so a later access raises `RuntimeError: wrapped C/C++ object ... has been deleted` with no other warning.

When testing a `Popup`-flagged widget headlessly, don't call `.show()`/`processEvents()` and then poke at its children afterward — exercise its logic directly instead (call its methods, feed it synthetic `QEvent`s via `eventFilter`/`keyPressEvent`, emit its child widgets' signals directly) without an intervening event-loop turn. This isn't a bug in the widget; a real interactive popup behaves normally once it actually has focus.

## Connecting an object's own `destroyed` signal to one of its own bound methods never fires

`self.destroyed.connect(self._cleanup)` — a seemingly natural way to run cleanup when a widget is destroyed — silently never calls `_cleanup`. Confirmed directly with a minimal reproduction: the exact same pattern works when the slot belongs to a *different* object (`other.destroyed.connect(handler.cb)`) or is a plain lambda, but fails specifically when an object's `destroyed` signal is connected to a bound method of that *same* object. By the time `destroyed` is emitted, Qt apparently no longer considers the emitting object a valid signal-dispatch receiver for its own connections, even though nothing about the method call itself would be invalid.

To run cleanup on destruction, connect to a lambda (or plain function) that closes over plain local values captured *before* connecting — not `self` — and calls a module-level function or `@staticmethod` that never touches `self` or any of its Qt child objects:

```python
master_fd = self._master_fd          # capture plain values, not `self`
process = self._process
self.destroyed.connect(lambda: TerminalWidget._cleanup_resources(master_fd, process))
```

## `app.processEvents()` does not process `deleteLater()`-scheduled deletions

Calling `some_widget.deleteLater()` followed by `app.processEvents()` (even with `QEventLoop.ProcessEventsFlag.AllEvents`) does not actually destroy the object or fire its `destroyed` signal in a script-driven/headless context — `DeferredDelete` events aren't processed by a plain `processEvents()` call the way they are by a genuinely running `app.exec()` loop. Confirmed directly with a bare `QWidget`. This is specifically a *testing* gotcha, not a production one — `deleteLater()` works exactly as expected under a real, running event loop (which is what every actual Desk session uses), so this only bites when verifying `deleteLater()`-triggered cleanup headlessly.

To force it in a script/test: `QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)` before/around `processEvents()`.

## `subprocess.Popen(preexec_fn=...)` silently fails to spawn when called from a running PyQt app

Spawning a PTY-backed child process with `subprocess.Popen(..., preexec_fn=os.setsid)` worked perfectly in standalone headless test scripts, but inside the real, running Desk app the child process never actually appeared (no error, no exception, no traceback — just no child process, ever, confirmed by checking the process tree directly). Root cause: `preexec_fn` runs arbitrary Python code in the child between `fork()` and `exec()`, which Python's own `subprocess` documentation says is unsafe in a multi-threaded process — and a running PyQt/`QApplication` process is exactly that (Qt maintains its own internal threads). Only the forking thread's state survives into the child, so anything relying on state another thread held at fork time (locks, etc.) can silently misbehave.

Use `start_new_session=True` instead of `preexec_fn=os.setsid` to get the same "new session leader" PTY-spawning behavior — it achieves this through a safe path rather than arbitrary post-fork Python. If a subprocess spawn works in an isolated test script but the same child process never seems to materialize when run inside the actual Qt app, suspect `preexec_fn` first.

## `pyte` 0.8.2 crashes on most DEC-private CSI sequences, and `Stream.feed()` drops the rest of the chunk when it does

Confirmed via a real crash: running `claude` inside the console widget aborted the *entire app* with `TypeError: Screen.report_device_status() got an unexpected keyword argument 'private'`. Root cause: `pyte.Stream` dispatches a DEC-private CSI sequence (`ESC[?...`) by calling the matching `Screen` method with an extra `private=True` keyword — but of the ~22 `Screen` methods CSI sequences can dispatch to, only `erase_in_line` actually declares a `private` parameter, and only four others (`erase_in_display`, `report_device_attributes`, `set_mode`, `reset_mode`) accept `**kwargs` to silently absorb it. Every other one — including `report_device_status`, `cursor_position`, `cursor_to_column`, `set_margins` — accepts neither, so *any* program sending one of those as a DEC-private variant crashes. This is confirmed to still be true in 0.8.2, the latest release on PyPI; there's no newer version to upgrade to.

Worse: `pyte.Stream.feed()` has no per-sequence error recovery — one bad dispatch call raises straight out of the whole `feed()` call, meaning every byte after the offending sequence *in that same chunk* (e.g. an entire subsequent `echo`'s output, if it happened to arrive in the same PTY read) never gets processed at all, not just the offending sequence. Wrapping the whole `feed()` call in a `try/except` "fixes" the crash but silently eats real output that was queued right after it.

The fix that actually preserves surrounding output: subclass `pyte.Stream` and override `feed()` with an exact copy of the upstream implementation, but wrap only the per-character dispatch call (`self._send_to_parser(...)`) in `try/except Exception`, keeping the surrounding character-walking loop intact. `_send_to_parser` already resets pyte's internal parser state on exception (by design — see its own docstring reference to PR #101), so recovering per-character and continuing the loop is safe and correct, not a hack layered against pyte's intent.

Separately, `pyte.Screen.write_process_input()` (used to reply to cursor-position/terminal-status queries) is a no-op by default — even once the crash is fixed, such queries get no real reply unless a `Screen` subclass overrides `write_process_input` to actually `os.write()` back to the PTY's master fd.

## `WidgetWatcher` never fires when pointed at a `tempfile.mkdtemp()` path on macOS

A headless test for catalog-level hot reload (creating/editing/deleting real widget directories under a temp path and waiting for `WidgetWatcher`'s debounced `broker.widget_changed` signal) never fired at all — not even for the simplest case, editing an existing watched file. Root cause: `tempfile.mkdtemp()` returns a path under `/var/folders/...`, which on macOS is a symlink to `/private/var/folders/...`. The watcher's FSEvents-backed observer reports the *resolved* `/private/var/...` path in its events, but `_DebouncedHandler.on_any_event` computes the changed widget's id via `Path(event.src_path).relative_to(self.widgets_dir)` against the *original, unresolved* path passed to `WidgetWatcher` — `relative_to` raises `ValueError` for the mismatch, which the handler already catches and silently returns from, so the failure produces no error at all, just silence.

This only affects test code that hands `WidgetWatcher` a raw `tempfile.mkdtemp()` result — the real app is unaffected, since `desk.server.app.DEFAULT_WIDGETS_DIR` is already built with `.resolve()`. When writing a headless test that watches a temp directory for file-system changes, always `.resolve()` the temp path first (`Path(tempfile.mkdtemp()).resolve()`), or the watcher will silently never fire.

## `QWebEngineView`/`QtWebEngine` needs real `sys.argv` and an import-order-correct `QApplication`

Two separate but easy-to-conflate failures when constructing a `QWebEngineView` (confirmed directly, testing the Desk Bridge API's browser-side injection):

1. `ImportError: QtWebEngineWidgets must be imported or Qt.AA_ShareOpenGLContexts must be set before a QCoreApplication instance is created` — if any module that imports `PyQt6.QtWebEngineWidgets`/`QtWebEngineCore` (directly or transitively, e.g. `desk.shell.window` → `desk.shell.chromium_widget`) is imported *after* `QApplication(...)` already exists. Fix: import anything touching `QtWebEngine*` before constructing `QApplication`, not after.
2. `Abort trap: 6` / `Argument list is empty, the program name is not passed to QCoreApplication` — if `QApplication` is constructed with an empty `argv` (e.g. `QApplication([])` or relying on `sys.argv` when the script was run via `python3 -c`/a heredoc, where `sys.argv` is empty). QtWebEngine's embedded Chromium requires a real `argv[0]`. Fix: run any script touching `QWebEngineView` as a real file (`python3 script.py`), and construct `QApplication(sys.argv)`.

Neither is a real-window requirement — `QWebEngineView` otherwise works fine fully offscreen/headlessly in this environment (confirmed: `setHtml()`, `loadFinished`, and `runJavaScript()` all work without ever calling `.show()`).

## `QWebEnginePage.runJavaScript()`'s promise-following doesn't reliably resolve back to Python here

Per Qt's docs, if the evaluated script's result is a `Promise`, `runJavaScript(script, callback)` is supposed to wait for it to settle and call `callback` with the resolved value. Confirmed directly that this doesn't work reliably in this environment: evaluating an async IIFE that explicitly returns `{status, text}` still invoked the Python callback with an empty `{}`, even though the underlying `fetch()` call itself succeeded (confirmed via a separate check that `window.desk`'s injected keys were all correct).

Workaround that does work: don't rely on `runJavaScript`'s own promise-following at all. Have the JS store the resolved value as a side effect (`promise.then(v => { window.__result = v; })`), fired via one `runJavaScript` call that ignores its own return value, then poll for `window.__result` with *separate*, plain (non-promise-returning) `runJavaScript` calls until it's no longer `null`. This is how the Desk Bridge API's `ChromiumWidget` round-trip test (`ChromiumWidget` → local server → response) is actually verified.

## Reverse video (`char.reverse`) must swap *resolved* colors, not the pre-resolution name strings

A first attempt at fixing the console widget's broken reverse-video rendering swapped `char.fg`/`char.bg` (the raw name strings pyte reports, e.g. `"default"`, `"red"`) *before* resolving them to `QColor`s. This looked right and even passed a shallow test, but is a no-op whenever both names happen to be the literal string `"default"` — swapping two identical strings changes nothing, and `"default"` carries no information about *which* slot (foreground vs. background) it was in once extracted as a bare string, so there's no way to recover "the other one's default" after the swap.

The fix: resolve `fg`/`bg` to concrete colors *first* (each against its own correct default — foreground's default is not the same color as background's default), and swap the two resolved `QColor`s afterward. Generalizes: when two "empty"/"unset" values need to swap places to have any visible effect, resolve them to their real, distinct values before swapping — swapping still-abstract placeholders that happen to look identical is silently a no-op.

## Verifying a `QTextCharFormat` background actually renders needs a dense, whole-widget pixel scan, not a spot-check

Confirmed a `QTextCharFormat.setBackground()` produces a real, correctly-colored background in `QPlainTextEdit`/`QTextEdit` (via `grab()` → `QImage` → `pixelColor()`), but only after abandoning single-pixel or single-row spot-checks: sampling one guessed `(x, y)` coordinate (even when derived from `fontMetrics()` character-cell math) reliably missed the actual glyph/background region and only ever found the surrounding viewport's own background color, making a *correct* fix look like it wasn't rendering at all. Scanning a dense grid across the whole widget and counting color frequencies (`collections.Counter`) reliably found the expected color as a large, unambiguous block, distinguishing a real rendering bug from a bad sampling coordinate. Also note: `grab()`'s returned `QImage` is in *device* pixels (e.g. 2x on a Retina/HiDPI machine, even fully offscreen) — logical-pixel coordinates from `fontMetrics()`/widget geometry don't line up 1:1 with it.

## `pyte` 0.8.2 has its own typo: background bright magenta reports as `"bfightmagenta"`

Confirmed directly: feeding `ESC[105m` (background bright magenta) into a `pyte.Screen` produces a `Char` with `bg == "bfightmagenta"` — missing the `r` — while every other bright color (including foreground bright magenta, `ESC[95m`, which correctly reports `"brightmagenta"`) is spelled correctly. Only affects that one specific background code. If a color-name lookup table ever seems to silently miss exactly one bright-magenta-background case, this is why; handle both spellings rather than waiting on an upstream fix (this library's release cadence is slow — 0.8.2 has been the latest version for a while).

## A blocking `subprocess.run()` on the Qt GUI thread freezes the whole app's UI feedback, not just the caller

A bug report described the TODO widget's item-editor text caret intermittently "disappearing," "sometimes coming back after a few seconds," and "sometimes not" — and speculated (then dismissed as unlikely) that some other process was stealing focus. The real cause had nothing to do with focus: `_write_and_commit` ran `git rev-parse`/`git add`/`git commit` via synchronous `subprocess.run()` calls directly on the Qt GUI thread, both immediately on add/edit and periodically from a debounce timer. While any of those blocked (a slow pre-commit hook, a `.git` lock held by another process, a GPG-signing prompt — anything that can make `git commit` take an unbounded amount of time), the entire Qt event loop stalled, which stops *every* `QTimer` in the process — including `QPlainTextEdit`'s own internal caret-blink timer. So the caret wasn't losing focus; the whole app was just unresponsive for as long as `git` took, and resumed blinking exactly when `git` finally returned (or never, if it was genuinely hung).

The general lesson: any symptom that looks like "some other part of the UI is interfering" (focus loss, stalled animations, unresponsive widgets elsewhere) is also exactly what a blocking call *anywhere* on the GUI thread produces, since Qt has only one thread driving its whole event loop. Before chasing a focus/interference theory, check for a blocking, especially I/O-bound (subprocess, network, disk) call reachable from that code path first — the "obvious" symptom (a specific widget losing focus) doesn't localize the cause to that widget at all.

The fix: move the actual blocking call to a background `threading.Thread`, and report its result back to the GUI thread via a Qt signal's `.emit()` (Qt automatically queues a signal emitted from a non-GUI thread onto the receiving `QObject`'s own thread — this is the safe, idiomatic way to marshal a background result back without touching a `QWidget` from the wrong thread). If the same operation can be triggered again before a previous one finishes, guard the actual blocking work with a `threading.Lock` so overlapping attempts serialize on the background thread rather than raising the same hazard's mirror image (two concurrent `git commit`s corrupting the same repo).

## The TODO widget silently reverts external edits to `TODO.md` it doesn't know about

The running `TodoWidget` loads `TODO.md` into an in-memory `state["items"]` list at `reload()` time and, on its own next write (add/edit/reprioritize — see `_write_and_commit`), always re-renders the *entire* file from that in-memory list via `render_todo_file`. If something else edits `TODO.md` directly on disk in the meantime — another process, a text editor, or (as actually happened) an agent editing the file directly to mark an item `COMPLETED` and add a `[planned: ...]` note — the widget has no idea that happened. Its next write overwrites the file with its own (now-stale) in-memory content, silently discarding the external edit, with no error or warning anywhere.

Confirmed directly, twice, in the same session: an agent added `COMPLETED:` to a finished TODO item's line, and each time, the next real "Add Item" action taken through the live, already-running `TodoWidget` reverted it back to un-`COMPLETED`, because that running widget instance had loaded its in-memory copy before the direct edit landed.

If editing `TODO.md` directly while a `TodoWidget` instance may also be running against the same file, either get the widget to `reload()` (its own button, or restart it) right after each external edit, or re-check the file after any action taken through the live widget and re-apply the external edit if it got clobbered. **Update:** TODO d25e557 fixed this — the widget now watches its resolved `TODO.md` for external changes and reloads automatically (see `plans/todo-widget-file-watcher.md`), so a live instance no longer silently reverts an out-of-band edit; direct file edits while the app is running are safe again.

## A `.show()`n test widget is a real OS window and can steal real keyboard focus mid-test

While verifying the console widget headlessly, a synthetic `send_line()` helper drove input via direct `widget.keyPressEvent(ev)` calls — but the widget was also `.show()`n (to let redraws actually paint), making it a real, visible, focusable OS window. Typing in an *unrelated* window on the same machine while such a test was running produced garbled command text in the terminal widget (extra, unrelated characters appearing mid-command) — the shown test window had genuine OS keyboard focus at that moment, so real hardware keystrokes from typing elsewhere were *also* delivered to it through Qt's normal event pipeline, interleaved with the synthetic `keyPressEvent` calls driving the test.

This isn't a bug in the widget or the test's logic — it's a hazard of `.show()`-ing a real window during any interactive verification step. If a headless/scripted test needs to `.show()` a widget (e.g. so painting/redraw actually happens), avoid typing in any other window while it runs, or drive the whole test without touching the keyboard until it completes.

## `QWidget.scroll()` (used internally by `QAbstractScrollArea`'s fast-scroll path) silently drags along any child widget inside the scrolled area

TODO 4adfcad/TODO 1f9bd34 fixed the top-left Desk picker/bottom-right zoom control drifting away from their pinned screen-space corners on window resize, but attributed it to a vague "some recurring internal Qt layout pass, plausibly `QGraphicsView`'s scrollbar/viewport geometry recalculation" and fixed it by reasserting position afterward without pinning down the real mechanism. TODO 82d66c0 found the actual cause while investigating the same drift happening on pan/zoom too: `QGraphicsView` (a `QAbstractScrollArea`) scrolls its viewport via `QWidget.scroll(dx, dy)` as a fast-blit optimization, and `QWidget.scroll()`'s own documented behavior is to also move any child widget whose geometry lies fully inside the scrolled area, by that same delta. The Desk picker and zoom control are plain `QWidget` children of `self.viewport()` (positioned with manual `.move()` calls, not scene items), so literally *any* operation that shifts the view's scroll position — panning, or a zoom operation that re-centers the view (`zoom_to_fit`, `reset_zoom`) — silently drags them along, confirmed directly by instrumenting `scrollContentsBy` and observing large nonzero deltas exactly when the drift occurred. This is very likely the same actual mechanism behind the original resize-time drift too (the very first resize already fires `scrollContentsBy` with nonzero deltas, given this app's huge/effectively-infinite scene rect).

If a plain `QWidget` is added as a direct child of a `QAbstractScrollArea`'s viewport (rather than as a scene item, e.g. for a "screen-space HUD overlay on a pannable/zoomable canvas" pattern) and its position mysteriously drifts whenever the view scrolls, zooms (if the zoom re-centers), or resizes (if resizing changes the scroll range) — suspect `QWidget.scroll()`'s child-dragging behavior first, not a generic "layout pass." Fix by overriding `scrollContentsBy(dx, dy)`, calling `super().scrollContentsBy(dx, dy)`, then reasserting the overlay widget's fixed position — confirmed this reassertion can be synchronous here (unlike a resize-triggered reassertion, which needed `QTimer.singleShot(0, ...)` deferral because Qt's displacing pass runs later; `scrollContentsBy` itself *is* the mechanism doing the moving, so there's nothing further to be preempted by). Guard the override with `hasattr` for the overlay attribute(s): `QGraphicsView.__init__` can invoke `scrollContentsBy` during its own internal setup, before a subclass's `__init__` has constructed those attributes yet.

## The symlinked-`tempfile.mkdtemp()`-path watchdog gotcha isn't specific to `WidgetWatcher` — it hits *any* single-file `watchdog` watcher on macOS

Building the TODO widget's own file watcher (TODO d25e557, a small dedicated `watchdog` observer distinct from `WidgetWatcher`) hit the exact same failure already documented above ("`WidgetWatcher` never fires when pointed at a `tempfile.mkdtemp()` path on macOS") in a second, independent piece of code — because the root cause (`tempfile.mkdtemp()`'s `/var/folders/...` symlink resolving to `/private/var/folders/...` in the FSEvents observer's reported `event.src_path`) is a property of `watchdog`/macOS, not of `WidgetWatcher`'s specific implementation. It's confusingly hard to notice while debugging: the watcher's real background thread doesn't error, the debounced signal *does* still fire (since the debounce timer itself doesn't depend on the path match), so it's easy to assume the watcher "worked" and go looking for the bug elsewhere (e.g. suspecting the Qt signal/thread marshalling, or the file read racing the write) — when the actual filter comparing `event.src_path` to the watched target path is just silently never matching and returning early.

Any new code that watches one specific file by filtering `watchdog` events down to an exact path (not just `WidgetWatcher`) must `.resolve()` both the stored target path and each event's `src_path` before comparing — not only when constructing the test's temp directory, but as standard practice inside the watcher implementation itself, so it's also correct against any real symlinked directory a user might actually have (not just test tempdirs).

## A brand-new file reliably fires *both* a `watchdog` `FileCreatedEvent` and a `FileModifiedEvent` in quick succession

Building the Temporary UI feature's directory watcher (TODO a02b001, `TempUiManager`/`_DirectoryHandler`), a first version classified "was this file just added, or just edited" from whichever raw watchdog event type triggered the (debounced) callback. This reliably misclassified *every* newly-created file as "edited": creating a file (even via a single `Path.write_text()` call) fires a `FileCreatedEvent` immediately followed by a `FileModifiedEvent` (the write itself modifies what it just created) — and since the debounce logic cancels/replaces any pending timer for the same path on each new event, the *last* event before the debounce fires determines the recorded type, which in practice is always the trailing `FileModifiedEvent`, never the `FileCreatedEvent`.

Don't classify "created vs. modified" from the specific event type of whichever event happens to survive a debounce window. Instead, track which filenames have ever been seen before (a plain `set`, populated the first time a given name is handled) and classify from that: the first time a name is handled, it's "added"; every time after, it's "edited." This is both simpler and correct, since it matches what the distinction is actually *for* (has the user/downstream logic seen this file before) rather than trying to infer it from Qt/watchdog's own low-level event stream.

## A widget that reads `current_context` once in its own `__init__` depends on *when in `DeskWindow.__init__` it gets constructed*, not just on the context module existing

TODO 1a051d1: the TODO widget started showing "No TODO.md found near the current Desk's directory" at boot even though a real `TODO.md` sat right next to the current Desk's file. `desk.shell.current_context` is a plain module-level global, populated by `DeskWindow._refresh_picker()`; the TODO widget's `reload()` reads it once, synchronously, in its own `__init__`. `DeskWindow.__init__` happened to call `_load_desk_widgets()` (which can construct a saved `TodoWidget`) *before* `_refresh_picker()` ever ran — so any such widget saw `None` for the current directory, every single boot, since the very first commit that introduced it. This had been invisible for a long time not because the ordering was ever correct, but because the TODO widget used to have a manual "Reload" button: since both calls finish before the event loop starts, a user's *first* click of Reload always landed after `_refresh_picker()` had already run, silently papering over the wrong construction-time order. Removing that button (TODO d25e557) in favor of automatic file-watching — which only reacts to *later* external file changes, never to the widget's own initial state — turned an unnoticed ordering bug into a permanent, un-workaround-able regression.

If a widget resolves some piece of shared, lazily-populated global state exactly once at construction time (rather than subscribing to a live-update signal), auditing "is the state actually populated by the time this widget gets built" matters more than auditing the state-setting code itself — and a manual escape hatch (a Reload button, a refresh action) can mask a real ordering bug for a long time by giving the *user* a way to re-trigger the read after the state becomes correct, right up until that escape hatch is removed as "no longer needed."

## `QPlainTextEdit.setReadOnly(True)` doesn't just block editing — it silently strips the flag Qt requires before it will ever paint the native cursor

TODO 1217380: the Console widget's terminal cursor (tracked via `QPlainTextEdit`'s own native text cursor — `setTextCursor()` + `setCursorWidth()`, in `widgets/console/widget.py`) never rendered at all, even though focus (`hasFocus()`), `cursorWidth()` (2), and `cursorRect()` (a valid, non-empty rect) were all individually confirmed correct in isolation. The actual cause: `setReadOnly(True)` doesn't just disable keyboard/mouse editing as its name suggests — it replaces `textInteractionFlags()` wholesale, from the default `Qt.TextInteractionFlag.TextEditorInteraction` down to just `Qt.TextInteractionFlag.TextSelectableByMouse`, dropping `Qt.TextInteractionFlag.TextEditable` entirely (confirmed directly: `w.textInteractionFlags()` before/after `setReadOnly(True)`). Qt's internal text-cursor paint/blink logic requires that flag before it draws the cursor at all, regardless of every other cursor-related property being otherwise correct — so a read-only `QPlainTextEdit`/`QTextEdit` simply never shows its native cursor, full stop.

Re-adding the flag (`setTextInteractionFlags(flags | Qt.TextInteractionFlag.TextEditable)`) does bring the native cursor back, but also flips `isReadOnly()` back to `False` — the two are coupled, not independently controllable — reopening mouse-driven native editing (drag-drop, context-menu paste) even if keyboard input is still fully intercepted elsewhere. If a read-only text widget needs a visible caret/cursor indicator, don't fight this coupling: render the cursor explicitly (e.g. a per-character reverse-video `QTextCharFormat` override at the tracked position, as the Console widget now does) instead of relying on Qt's native mechanism.

## A `Qt.WindowType.Popup` + `WA_DeleteOnClose` widget can be destroyed mid-callback by a downstream modal dialog, crashing a `self.close()` called after emitting a signal

TODO c8f6fb3: the Desk picker's name-popup (`_DeskListPopup`, a `Qt.WindowType.Popup` window with `WA_DeleteOnClose`, same pattern as `WidgetSpawnMenu`) crashed the whole app with `RuntimeError: wrapped C/C++ object of type _DeskListPopup has been deleted` when picking a Desk that required a confirmation dialog to switch to. `_activate_item` emitted `desk_chosen` (which synchronously runs the connected chain all the way to `DeskWindow.switch_desk` → `_provision_temp_ui`, which can show a real `QMessageBox.question`) and only *then* called `self.close()`. A `Qt::Popup` window auto-closes as soon as it loses active-window status — the same mechanism that makes "click away to dismiss" work — and a modal dialog appearing *does* take that status away from it. Since `WA_DeleteOnClose` schedules a `deleteLater()`, and a modal dialog's own `exec()` runs a nested event loop that processes pending deferred-delete events, the popup's underlying C++ object was destroyed while `_activate_item` was still executing on that same object — so the later `self.close()` call executed against an already-deleted object. Confirmed directly with a minimal, business-logic-free repro: a `_DeskListPopup`, a slot connected to one of its signals that opens any real `QDialog().exec()`, then calling `self.close()` afterward reproduces the identical `RuntimeError` — the specific downstream cause (`_provision_temp_ui`'s dialog) is incidental, not essential.

If a `Qt.WindowType.Popup`/`WA_DeleteOnClose` widget's activation handler both emits a signal with arbitrary downstream effects *and* needs to close itself, call `self.close()` **before** emitting, and don't touch `self` again afterward — regardless of whether the object ends up destroyed synchronously (a nested event loop inside a downstream slot) or only later (the ordinary case). Any other widget built on the same Popup+DeleteOnClose pattern whose activation handler emits-then-closes (e.g. `WidgetSpawnMenu._activate_item`) has the identical latent hazard, even if nothing downstream happens to show a modal dialog yet — see `PARKINGLOT.md`.

## A `watchdog` file-watcher that only handles `FileCreatedEvent`/`FileModifiedEvent` silently misses any atomically-written file (write-to-scratch-name, then rename into place)

TODO bb65aab: a real temp-UI file, written into this project's own already-watched `.desk_temp/` directory while a real Desk session had it as the current Desk, never produced a notification — no error, nothing in the logs, the file just sat there undetected. `TempUiManager`'s `_DirectoryHandler.on_any_event` (`src/desk/shell/temp_ui_manager.py`) filtered on `isinstance(event, (FileCreatedEvent, FileModifiedEvent))`, which covers a direct `open()`/`write()`, but not the extremely common "atomic write" idiom many editors and safe-write libraries use instead — write the new content to a scratch-named file, then `os.rename()` it into its real final name. `watchdog` reports *that* as a `FileMovedEvent`, a third, distinct event type this filter silently discarded. Confirmed directly: a real `DeskWindow`, watching this project's real `.desk_temp/`, writing a temp-UI file via scratch-name-then-`os.rename()` produced zero `file_added` events and no banner — while the identical content written with a single direct `Path.write_text()` call was detected correctly.

A second, independent gotcha compounds the first: even after widening the `isinstance` check, a `FileMovedEvent`'s *useful* path is `event.dest_path` (where the file ended up) — its `src_path` is the scratch name, which won't match whatever filename-based filter (a UUID check, an exact target path, a directory-prefix check) the watcher applies, since that's exactly the whole point of a scratch name. Reading `event.src_path` unconditionally (as `FileCreatedEvent`/`FileModifiedEvent` correctly do, since renamed-*from* is meaningless for those) silently fails the filter for the wrong reason before a widened type-check would even matter.

Any `watchdog` handler meant to detect "a matching file showed up or changed" — not just this one — needs to explicitly handle `FileMovedEvent` and read `dest_path` for it specifically (falling back to `src_path` only for the event types where that's the field that actually matters), or it will silently miss every tool/editor/agent that writes safely via rename instead of a direct write. `widgets/todo/widget.py`'s own single-file watcher (`_SingleFileHandler`) had the identical gap against `TODO.md` itself, confirmed and fixed the same way by TODO 54b0a9f — two independent occurrences of the same lesson in one codebase within a single day, worth double-checking any *other* `watchdog` handler here for the same pattern before assuming it's fine.

## A widget's own `isVisible()` is `False` at the end of its own `__init__` — it hasn't been parented/shown by whoever placed it yet

The Git Status widget (TODO ef77819) polls `git status` on a timer, gated on `self.isVisible()` so a widget nobody's looking at doesn't burn compute — and calls that same gated poll once at the end of `__init__` too, to show real status immediately rather than leaving the widget blank until the first timer tick. That initial poll was silently a no-op every single time: a `QWidget` is not yet visible at the moment its own constructor finishes running, regardless of whether it's about to be shown a moment later by its caller (`PythonWidgetHost._rebuild` builds the widget, *then* adds it to a layout; a `QGraphicsProxyWidget`-embedded widget becomes visible only once the whole ancestor chain is shown) — there is no point during construction where `isVisible()` can honestly return `True`, since visibility is inherently a property of showing, not building. Confirmed directly: constructing the widget and deliberately never calling `.show()` on it at all still left it permanently blank, proving the gate — not any timing race — was eating the first poll outright.

A visibility (or any other "is this actually on screen / being used" gate) that's meant to skip *later*, repeated/expensive work should not be reused unconditionally for the *first* invocation of that work performed from inside `__init__` — separate the two with an explicit flag (e.g. `_poll(initial=True)` bypassing the gate) rather than assuming the object's own state already reflects what its caller is about to do with it.

## Calling `setFocus()` inside an embedded child's `eventFilter` for the *same* mouse press is silently clobbered by `QGraphicsProxyWidget`'s own focus resolution

TODO 6cf4543: the Lightning Round widget's `Qt.FocusPolicy.StrongFocus` and `keyPressEvent` override (correctly implemented from the start — see `plans/lightning-round-tempui.md`) only actually worked if the user clicked an option button or empty stretch space within the widget. Clicking the prompt/item `QLabel` text — the most natural place to click, since that's the actual content being read — silently failed to grant keyboard focus, because Qt's click-to-focus handling only ever considers the *exact* child widget under the cursor, and `QLabel` defaults to `Qt.FocusPolicy.NoFocus`; this doesn't climb to an ancestor's focus policy the way an *ignored key press* does. This part is ordinary, well-known Qt behavior (true even outside a `QGraphicsProxyWidget`).

The non-obvious part: the seemingly-obvious fix — install an event filter on the label and call `self.setFocus()` synchronously on `QEvent.Type.MouseButtonPress` — did not work either, and failed *silently* (no exception, `hasFocus()` just stayed `False`). Confirmed directly, via a real `WorkspaceView`/`QGraphicsProxyWidget`: `QGraphicsProxyWidget` resolves which embedded child widget should own scene-level keyboard focus for a given press *after* installed event filters run for that same event, walking to the specific child under the cursor and clearing scene focus if that child isn't focusable — so a synchronous `setFocus()` call made from inside the filter gets clobbered immediately afterward by this later step, within the same event. Deferring the call with `QTimer.singleShot(0, lambda: self.setFocus(...))` lets the grab happen on the next event-loop iteration, after `QGraphicsProxyWidget`'s own resolution has already finished clobbering — and it sticks. This is the same "something else reasserts state right after this" shape as the `scrollContentsBy`/HUD-positioning fixes elsewhere in this codebase, just one layer deeper (inside a single event's dispatch, not across a later Qt layout pass).

If a click on a non-focusable child inside a `QGraphicsProxyWidget`-embedded widget needs to grant focus to an ancestor instead (e.g. via an installed event filter), don't call `setFocus()` synchronously from that filter — defer it with `QTimer.singleShot(0, ...)`, and verify with a real `QGraphicsProxyWidget` (a bare, unwrapped widget under `QTest` won't reproduce this at all, since the clobbering step is specific to proxy-widget embedding).

Separately, worth flagging for whoever verifies proxy-embedded widget interactions headlessly with `QTest.mouseClick`: a hardcoded content-relative click offset can easily land on a `WidgetFrame`'s titlebar chrome instead of the intended content — `WorkspaceView.mousePressEvent`'s `_hit_test_chrome` intercepts titlebar clicks for dragging before they ever reach the scene's normal item-interaction path, so a "reproduction" built against the wrong coordinates can look like it confirms a bug (or a fix) while actually testing an unrelated code path. Compute the target's real on-screen position from the actual widget hierarchy (`child.mapTo(frame, ...)` plus the proxy's scene position) and confirm with `view.itemAt(...)` before trusting the result.

## A genuinely separate top-level `Qt.WindowType.Tool` window parented to a `QGraphicsProxyWidget`-embedded widget never gets real OS-level keyboard focus, even though every Qt-level flag says it does

TODO c8e3b28: the TODO widget's add/edit item popup (`_ItemDialog`, a `Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint` widget, constructed as `_ItemDialog(self)` where `self` is the embedded `TodoWidget`) already called `self._field.setFocus()`, yet the field never actually had real keyboard focus once popped up in the live app. `self.window()` for an embedded `python`-kind widget resolves to its `WidgetFrame` (see this file's own `QWidget.graphicsProxyWidget()` entry above on why `.window()` correctly walks up to it) — but `WidgetFrame` is never itself shown as an independent OS-level window; it only exists as the source content for a `QGraphicsProxyWidget`, embedded into the real top-level `DeskWindow`'s scene. Passing a descendant of it as a `Qt.WindowType.Tool` widget's `parent` still makes that widget genuinely top-level (Qt honors the `Tool` flag regardless of parent) — `isActiveWindow()` on it, and even `QWidget.activateWindow()`/`.raise_()` called on it, all report/behave as if it worked — but the single, real, global `QApplication.focusWidget()` never actually moves to it, so real keystrokes keep going wherever they were going before (in this case, the `WorkspaceView` housing the whole embedded widget tree). Every per-widget signal you'd normally trust (`hasFocus()`, `isActiveWindow()`) lies in this specific configuration; only checking `QApplication.focusWidget()` itself (or, better, actually driving a keystroke through and observing where the character lands) revealed the real state.

Confirmed by direct, controlled comparison in the same running app: constructing the identical `_ItemDialog` with the real `DeskWindow` (or even `parent=None`) instead of the embedded widget reliably moved `QApplication.focusWidget()` to the dialog's field; constructing it with the embedded widget (or any of its embedded ancestors) as parent never did, no matter how many `raise_()`/`activateWindow()`/`setFocus()` calls were added or how they were deferred.

If a widget kind (`build() -> QWidget`, embedded via `PythonWidgetHost`/`WidgetFrame`/`QGraphicsProxyWidget`) needs to pop up a genuinely separate top-level window that should receive real keyboard input, don't parent it to `self` (or any embedded ancestor) for that purpose — parent it to `QApplication.activeWindow()` instead (reliably the real `DeskWindow` at the moment a click inside it triggered the popup), falling back to `self` only if nothing is active. Since that breaks Qt's automatic parent-child object lifetime (the popup is no longer a child of the embedded widget, so it won't be auto-deleted when that widget is torn down, e.g. by hot reload), wire that explicitly instead: connect the embedded widget's own `destroyed` signal to the popup's `close` method (the same "connect a *different* object's bound method to `destroyed`" pattern already established elsewhere in this file for the reverse direction).

## An embedded `QWebEngineView` bounces an unconsumed wheel event back up to its parent, so forwarding wheel events to it can infinitely recurse

TODO c44e88f: making the browser widget's page scroll meant letting `WorkspaceView.wheelEvent` forward wheel events to the embedded `QWebEngineView` (via `super().wheelEvent(event)`) instead of treating them as a canvas zoom. That worked — but *intermittently* crashed with `RecursionError: maximum recursion depth exceeded`, right back at the top of `wheelEvent`. The cause: when `QtWebEngine` receives a wheel event its page can't consume (a non-scrollable page — `about:blank` — or one already at its scroll limit), it *propagates the unconsumed event back up the parent widget chain* (Chromium-style scroll chaining). That bounced event travels up through the `QGraphicsProxyWidget`/viewport and re-enters `WorkspaceView.wheelEvent` **synchronously, while the original `super().wheelEvent(event)` call is still on the stack** — which sees the cursor still over the web view, forwards again, bounces again, and recurses until the stack overflows. It's timing-dependent (hence intermittent): it only bounces when the page genuinely has nothing to scroll at that moment, which for a `QWebEngineView` depends on async page-load/compositor state.

The fix is a re-entrancy guard: set a flag around the `super().wheelEvent()` forward, and if `wheelEvent` is re-entered while that flag is set, just return (don't re-forward, and don't fall through to the zoom branch either — zooming on a bounce-back would be wrong). This also harmlessly covers the analogous case of a `QAbstractScrollArea` bouncing a wheel event at its scroll boundary. The general lesson: any time you forward an input event from a container into an embedded child that might *not* consume it, assume it can bubble straight back into your handler on the same stack — guard against synchronous re-entry rather than trusting the child to swallow it.

## A `QTreeWidgetItem` (or other PyQt-wrapped C++ object)'s `id()` is not a stable dict key across separate accesses

Building the Markdown (Extended) widget's TOC (TODO `a76e723`), the first
attempt mapped each `QTreeWidgetItem` to its corresponding `_SectionWidget`
via a plain Python dict keyed on `id(toc_item)`, populated once right after
creating each item. Clicking a TOC entry later (via the `itemClicked`
signal, or any other fresh call like `tree.topLevelItem(i)`/`item.child(i)`)
looked up `id(item)` again — and the lookup silently missed, because PyQt/
sip does not guarantee the *same Python wrapper object* is returned for
repeated accesses to the same underlying C++ `QTreeWidgetItem`. If nothing
else keeps the original Python wrapper alive, a later access can produce a
newly-allocated wrapper with a different `id()` (or even, per CPython's
`id()`-reuse-after-`free()` behavior, a coincidentally *matching* one for
the wrong object) — either way, `id()`-as-dict-key is not trustworthy here.

This was caught by an actual test (clicking a nested TOC entry after
collapsing its ancestor section was supposed to re-expand the ancestor; it
silently didn't), not by inspection — the bug produces no error, just a
lookup that returns `None`/wrong-value some of the time.

The fix: don't shadow Qt object identity with a side dict at all. Use the
item's own storage — `item.setData(column, Qt.ItemDataRole.UserRole,
python_object)` / `item.data(column, Qt.ItemDataRole.UserRole)` — which
PyQt keeps attached to the real C++ object regardless of which Python
wrapper is currently referencing it. General lesson: for any Qt item type
that supports `setData`/`data` (tree/list/table items, model indexes),
prefer that over a Python-side `id()`-keyed lookup table whenever the same
logical item might be accessed through more than one code path (a signal
callback vs. a direct `.child()`/`.item()` walk, for instance).

## `QSortFilterProxyModel.setRecursiveFilteringEnabled` silently misses matches in unexpanded `QFileSystemModel` branches

Building the Project Files widget's search box (TODO `b927389`), the
obvious approach was `QFileSystemModel` + `QSortFilterProxyModel` with
`setRecursiveFilteringEnabled(True)` (the documented, built-in Qt
mechanism for "keep a row visible if any descendant matches the
filter"). Confirmed directly, against a real temp directory tree, that
this does not work correctly on top of `QFileSystemModel`: a match
several levels deep in a directory that has never been expanded in a
view (and so never lazily fetched by the model) is invisible to the
recursive filter — it can only "recurse into" rows the model has
already materialized, not force-load undiscovered ones just to check
them. A fresh search against a never-browsed subtree silently returns
nothing, with no error.

Separately (and more dangerously) hit a real crash chasing this down:
holding a plain `QModelIndex` captured *before* calling
`setFilterFixedString(...)` and then reusing it afterward segfaults —
`QSortFilterProxyModel` invalidates its internal index mapping on a
filter change, so an old `QModelIndex` into it is a dangling reference,
not just "stale data." Always re-fetch (`model.mapFromSource(...)` /
`model.index(...)`) a fresh index *after* any model-invalidating change
rather than reusing one obtained beforehand.

The fix here was to stop trying to make Qt's built-in recursive
filtering work at all: a bespoke, synchronous `Path.iterdir()` walk
(building a small `QStandardItemModel` containing only matches and
their ancestor chain) swapped onto the tree view in place of
`QFileSystemModel` while a search is active. See
`plans/file-explorer-widget.md` and `widgets/project_files/widget.py`'s
`_build_search_model`. General lesson: `QFileSystemModel`'s laziness
(by design, for scalability) is fundamentally in tension with any
filtering mechanism that needs to know about the *whole* tree to decide
what's visible — recursive filtering over it needs either an eager
pre-walk (as done here) or a background thread that populates ahead of
the filter, not just flipping a boolean on the proxy.

## `QSvgWidget` stretches an SVG non-uniformly to fill its rect — it does not preserve aspect ratio

Building the SVG Viewer widget (TODO `c7d6e4d`), the obvious starting
point was `PyQt6.QtSvgWidgets.QSvgWidget` — it sounds like (and is
documented as) "a widget that displays an SVG." Confirmed directly,
headlessly: loading a simple 100×100 SVG containing a centered circle
into a `QSvgWidget` resized to 400×100 renders the circle as a
~300px-wide ellipse, not a circle — `QSvgWidget`'s `paintEvent` renders
the SVG into its *entire* widget rect with no attempt to preserve the
source's aspect ratio, so any widget size that doesn't match the SVG's
own aspect ratio visibly distorts the content.

Fix: don't use `QSvgWidget` for anything where the widget's aspect
ratio might not match the SVG's own — use a bare `QSvgRenderer`
directly and render into a manually computed, letterboxed `QRectF`
(scaled to fit within the widget, centered on whichever axis has
slack) instead of the widget's raw `rect()`. See
`widgets/svg_viewer/widget.py`'s `_fit_rect`/`_AspectSvgView`. General
lesson: a Qt convenience widget named after "displaying X" doesn't
necessarily do the display-fitting work you'd assume from the name —
check what it actually paints into (its full rect vs. something aspect
-aware) before trusting it for anything other than a full-bleed, exact
-aspect-match use case.

## A native-style-drawn control (e.g. `QTreeView`'s branch/disclosure arrow) can visually desync from its own click hit-region once embedded in a zoomed `QGraphicsProxyWidget`

Reported against the Project Files widget (TODO `b927389`): the
expand/collapse arrows appeared to scale independently from the rest of
the tree, and clicking them didn't always work. Couldn't reproduce the
visual symptom directly in this headless environment —
`QT_QPA_PLATFORM=offscreen` renders with Qt's own software style, not
the real platform style (`QMacStyle` on macOS, which is what the actual
running app uses) — so this was root-caused by reasoning from what's
already documented rather than by seeing the glitch: `QTreeView`'s
click-to-toggle hit-testing is computed purely from `indentation()`/row
geometry, entirely independent of what the active style actually paints
for the arrow. If a native style's own drawing doesn't composite
correctly through `QGraphicsProxyWidget`'s offscreen-buffer-then-blit
pipeline at a non-1.0 view scale (a plausible sibling of this file's
existing note on embedded-widget mouse coordinates being unreliable
under zoom), the *visible* arrow can end up drawn somewhere slightly
different from the *real* (still entirely correct) clickable region —
so a click that looks like it landed on the arrow misses, while the
underlying toggle mechanism itself was never actually broken.

Fix: don't rely on the native style for this element at all inside an
embedded/zoomable context — override `QTreeView.drawBranches` and paint
a simple indicator with plain `QPainter` calls, positioned within the
exact same indentation rect Qt's own hit-testing already uses. This
can't drift from the hit region because it's now derived from the same
geometry, and plain `QPainter` drawing (unlike native style painting)
reliably respects whatever transform the enclosing view applies. See
`widgets/project_files/widget.py`'s `_FileTreeView`. General lesson:
if a *native-platform-style-painted* element (checkboxes, disclosure
triangles, radio buttons — anything a style plugin draws rather than
plain `QPainter` primitives) behaves oddly only when embedded in a
`QGraphicsProxyWidget` and/or at non-unity zoom, suspect the native
paint path itself before assuming the interaction/event-handling logic
is at fault — and note that this category of bug may not reproduce
under the offscreen platform, since that skips the real native style
entirely.

## An uncaught Python exception escaping a Qt-signal-invoked slot can crash the whole process, not just raise -- and this can happen at any such slot, not only the one already fixed for it

TODO 810a5d6: a user reported a segmentation fault opening a `.desk`
file; the last action beforehand was double-clicking a file in the File
Explorer widget (`QTreeView.doubleClicked` → `_open_index`, which opens
the file in a new Editor widget instance via `widget.set_file(path)`).
The captured traceback was cut off before the actual exception type/
message, so the precise originating bug was never conclusively
identified -- but that ended up not mattering, because this codebase
had *already* documented the general mechanism behind exactly this kind
of crash, at a different call site: `PythonWidgetHost._rebuild`'s own
docstring and `plans/isolate-hot-reload-crash.md` record that an
uncaught exception escaping a Qt slot (there, the Hot Reload Broker's
`widget_changed` signal) is fatal to the whole process in this PyQt6
setup, confirmed via a real crash. `QTreeView.doubleClicked` is exactly
the same shape of hazard -- a Qt-dispatched signal invoking a Python
slot (`_open_index`) that calls into arbitrary further code
(`widget.set_file`, and whatever *that* widget kind's implementation
does) -- just a call site nobody had hardened yet.

The mistake worth not repeating: treating the earlier hot-reload fix as
having "solved" this class of bug, rather than as one instance of a
general rule (*any* Qt-signal-invoked slot in this app is a hard
crash boundary) that has to be re-applied at every such slot
individually -- a single global backstop now exists (`desk
.crash_handler`, TODO 95f7ce9's `sys.excepthook`-based logger, which
does *not* prevent the crash itself, only records it), but each hazard
still has to be found and hardened at its own call site. When a
crash report includes a Python traceback (even a truncated one) ending
inside code reached from a `*.connect(...)`-wired slot, suspect this
mechanism first, regardless of whether the specific exception can be
pinned down -- wrapping that slot's risky call in `try`/`except
Exception` (logging via `exc_info=True`, matching `_rebuild`'s own
style) fixes the crash regardless of the exact underlying cause. Also
worth noting: a real, signal-level segfault with no Python involved at
all (this app installs no `faulthandler`) prints *no* Python traceback
whatsoever (see `PARKINGLOT.md`'s Desk Picker crash note) -- so a report
that *does* include one, even an incomplete one, points at this
uncaught-exception mechanism, not an unrelated native crash.

## `QWidget.mapToGlobal()` is unreliable for a `QGraphicsProxyWidget`-embedded widget under a non-unity view transform -- not just live mouse events

TODO 10b0321: fixing the TODO widget's add/edit popup so it stays
within the widget's own on-screen bounds needed that bounds rect in
the first place -- the obvious approach, `self.mapToGlobal(QPoint(0,
0))` / `self.mapToGlobal(QPoint(width, height))` on the embedded
widget itself, was tried first and confirmed wrong before building
anything on top of it. Reproduced directly: a widget placed at a
non-origin scene position, embedded via a real `WorkspaceView`
(mirroring the actual `WidgetFrame` -> `PythonWidgetHost` -> built
-widget nesting depth), then the view zoomed 2x -- `mapToGlobal()`
reported a rect offset by exactly the widget's own *placed scene
position*, as if it had been placed at the scene origin instead, while
still correctly applying the 2x zoom scale to the reported *size*. In
other words: right size, wrong position, and wrong in a way that's easy
to not notice if the widget in question happens to sit near the scene
origin during manual testing.

This is the same underlying category the existing "mouse events
delivered into a `QGraphicsProxyWidget`-embedded widget don't reliably
reflect real screen coordinates once the view is zoomed" entry (above)
already documents -- but that entry is specifically about live
`QMouseEvent` coordinates; this confirms the *static* geometry API
(`mapToGlobal`/`mapFromGlobal`) has the analogous problem, not just
event coordinates. Don't assume a plain geometry call "must" be safe
just because it isn't an event handler.

The reliable alternative, confirmed against the same real setup: don't
ask the embedded widget to map its own coordinates at all -- go through
the enclosing proxy/view chain explicitly, composing with this file's
first entry (`self.window().graphicsProxyWidget()` to find the real
proxy from a descendant):

```
proxy = self.window().graphicsProxyWidget()
view = proxy.scene().views()[0]
window_point = widget.mapTo(self.window(), local_point)   # local -> window-local
scene_point = proxy.mapToScene(QPointF(window_point))     # window-local -> scene
global_point = view.viewport().mapToGlobal(view.mapFromScene(scene_point))  # scene -> real screen
```

See `widgets/todo/widget.py`'s `_screen_point`/`_screen_rect`. If a
zoom-dependent position/size bug shows up for something computed via
`mapToGlobal`/`mapFromGlobal`/`geometry()`-style APIs on a
canvas-embedded widget, suspect this before the specific feature's own
logic.

## Manually constructing a `QDropEvent` in Python and calling `dropEvent()` on it directly is flaky, not deterministically broken or safe

While writing headless verification for drag-and-drop file support
(TODO 5915ac2), an identical construct-a-`QDropEvent`-then-call-
`view.dropEvent(event)` sequence segfaulted on one run and completed
successfully on the very next, unchanged run. This has the shape of a
dangling-pointer/reference-counting bug in PyQt6's ownership handling
for a manually-built event object dispatched outside Qt's own event
loop, not a logic bug in the code under test -- so a single passing
run proves nothing, and a single crashing run doesn't necessarily mean
the code under test is wrong either.

The reliable fix: don't construct a real `QDropEvent` for a headless
test at all. `dropEvent`/`dragEnterEvent`/etc. only ever call a small,
fixed set of methods on whatever object they're given
(`.mimeData()`/`.position()`/`.acceptProposedAction()`/`.isAccepted()`
here) -- a plain duck-typed Python object implementing just those
methods exercises the exact same code path deterministically, with
none of the real event class's construction/lifetime risk. See
`plans/drag-drop-open-external.md` for the pattern in full. If a handler needs
to fall through to `super().dropEvent(event)` for the "not handled
here" case, that branch specifically still needs a *real* Qt event
(the C++ base implementation won't accept a duck-typed fake) -- test
that branch's own new logic (if any) directly instead of by driving it
through the real `super()` call.

## `QApplication.aboutToQuit`'s connection order can't be used to sequence cleanup against a widget's own `destroyed` signal

`desk/app.py` connected the shared file-watcher service's
`get_service().stop()` to `aboutToQuit` *last*, with a comment
claiming this makes it run after every other consumer's own cleanup.
That was wrong for any cleanup wired to a widget's `destroyed` signal
instead of directly to `aboutToQuit` (e.g. the TODO widget's
`_flush_on_teardown`, which calls `watcher.stop()`) -- `destroyed`
fires *later*, as part of Qt's own widget-teardown cascade during
actual application shutdown, which happens only *after* all
`aboutToQuit` slots have already run to completion. So the shared
`watchdog.observers.Observer` could already be fully stopped (and
`.join()`-ed) by the time a `destroyed`-triggered `SingleFileWatcher
.stop()` tried to unschedule its own watch from it -- watchdog's own
internal bookkeeping for that watch was already gone, raising a
`KeyError` that crashed the whole Cmd+Q teardown (TODO `03f623a`,
`plans/fix-teardown-keyerror.md`).

The general lesson: connecting slot B to a signal "after" slot A
(construction order) only orders B relative to A's *own* signal firing
-- it says nothing about ordering against a *different* signal (here,
`destroyed`) that fires at a different phase of the same shutdown
sequence, even though both are conceptually "cleanup that happens when
the app quits." Don't assume two different Qt signals' relative timing
without checking; make the cleanup itself tolerant of running in
either order instead (here: treat a `KeyError` from an already
-cleared native watch as "nothing left to do," not a bug).

## `QApplication.focusChanged` reports the enclosing `QGraphicsView`, not the specific widget, for anything embedded via `QGraphicsProxyWidget`

While building the widget-focus concept (TODO `397770c`), the natural
first approach -- connect to `QApplication.focusChanged` and inspect
the `new` widget it reports -- silently gave the wrong answer for any
widget embedded in the canvas (i.e. every actual Desk widget): `new`
was always the `WorkspaceView` (the `QGraphicsView`) itself, never the
specific embedded control (a `QLineEdit`, `QsciScintilla`, etc.) that
actually received focus, confirmed directly by printing
`app.focusWidget()` right after `content.setFocus()` on an embedded
widget. `content.hasFocus()` was `True` at the same moment -- Qt's own
per-widget focus bookkeeping is correct, but `QApplication`'s
app-wide focus tracking only names the one real, top-level-focusable
native widget as far as the OS/window-manager is concerned, which for
scene-embedded content is the view, not anything inside it.

The reliable alternative, confirmed directly: `QGraphicsScene
.focusItemChanged(new_item, old_item, reason)` operates at the correct
level -- `new_item`/`old_item` are the `QGraphicsProxyWidget` whose
*embedded* widget hierarchy now holds (or just lost) focus. From
there, `proxy.widget().focusWidget()` (a plain `QWidget` method, nothing
to do with `QApplication`) correctly returns the specific focused
descendant within that one proxy's own hierarchy. If a feature needs
to know "which embedded widget/frame currently has focus" for
anything canvas-embedded, use the scene-level signal, not
`QApplication.focusChanged` -- the same category of gotcha as this
file's other "mouse/focus/geometry APIs don't reflect what you'd
expect once something is embedded via `QGraphicsProxyWidget`" entries
above; check before assuming the plain top-level API applies.

## `QsciScintilla.marginBackgroundColor()`/`SCI_SETMARGINBACKN` only apply to a `SC_MARGIN_COLOUR`-typed margin — a `NumberMargin`'s actual background is a different mechanism entirely

While making the Editor widget's line-number margin dark-mode-friendly
(TODO `17a2720`), `setMarginsBackgroundColor(...)` was used to color
margin 0 (a `NumberMargin`) to match the editor's own background.
Verifying this by reading it back via `marginBackgroundColor(0)`
(the getter QScintilla pairs with `setMarginBackgroundColor`) failed —
it reported an unrelated, untouched value, not the color that was just
set and that visibly renders correctly.

The reason: `marginBackgroundColor`/`setMarginBackgroundColor` are
backed by Scintilla's `SCI_GETMARGINBACKN`/`SCI_SETMARGINBACKN`, which
Scintilla's own docs limit to margins whose *type* is `SC_MARGIN_COLOUR`
(or `SC_MARGIN_BACK`/`SC_MARGIN_FORE`) — a `NumberMargin`'s background
is controlled by an entirely different mechanism, the `STYLE_LINENUMBER`
style's own background (what `setMarginsBackgroundColor` -- plural,
note the name -- actually sets, via `SCI_STYLESETBACK`). Two visually
identical-looking concepts ("this margin's background color"), two
unrelated storage/API paths depending on the margin's type. The
foreground side has the same split: `setMarginsForegroundColor` also
sets `STYLE_LINENUMBER`'s foreground, with no getter at all — reading
it back requires the raw message directly:
`editor.SendScintilla(QsciScintilla.SCI_STYLEGETFORE,
QsciScintilla.STYLE_LINENUMBER)` (similarly `SCI_STYLEGETBACK` for the
background, `SCI_GETCARETFORE` for `setCaretForegroundColor`, which
also has no getter). These raw messages return a Scintilla "colour" as
a BGR-ordered int (`0x00BBGGRR` — confirmed directly by round-tripping
a known `QColor`), not RGB — swap byte order when converting back to a
`QColor` for comparison.

If a QScintilla color/style getter doesn't exist or reports something
that doesn't match what was just set, check whether the property in
question is actually backed by a per-margin-type message
(`SCI_SETMARGINBACKN`) versus a named style (`STYLE_LINENUMBER` and
friends, via `SCI_STYLESETFORE`/`BACK`) before assuming the setter
didn't work — `SendScintilla` with the matching `SCI_*GET*` message is
the reliable fallback either way.

## A `WA_DeleteOnClose`, `QAbstractItemView`-based popup (`QListWidget`/`QTreeWidget`) that closes-then-emits can still crash if the receiver shows a modal dialog — closing before emitting isn't the whole fix

`_DeskListPopup` (`desk_picker.py`) already had one fix for this shape
of bug: call `self.close()` *before* emitting its own signal, not
after, because a receiver showing a modal dialog can steal
active-window status, which auto-closes this still-open `Qt.WindowType
.Popup`, and `WA_DeleteOnClose`'s `deleteLater()` then gets processed
by the modal's own nested event loop *while the original method is
still on the call stack* — calling `self.close()` a second time
afterward crashed with "wrapped C/C++ object … has been deleted."

That fix was necessary but not sufficient. Two real, reproduced
segfaults (TODO `4716585`, TODO `8c9436b`) came from a related but
distinct mechanism, confirmed by an identical crashing call chain in
both real macOS crash reports:
`QAbstractItemView::mouseReleaseEvent` -> `QListView::mouseReleaseEvent`
-> `sipQListWidget::mouseReleaseEvent`. The popup's deferred deletion
being processed by a downstream modal dialog's nested event loop — the
exact condition the *first* fix's own comment already described — can
happen *while the native mouse event that triggered the whole chain
hasn't finished being delivered yet* (press and release aren't
guaranteed to be delivered to the same widget without any queued event
in between). If a stale, still-in-flight mouse event for the popup
arrives after that nested loop has already torn it down, it's
delivered to an object that's fully freed or mid-teardown — a genuine
use-after-free/null-deref, not something `self.close()`'s own
double-call guard protects against, since the crash is in Qt's C++
event dispatch, never reaching back into this class's own Python code
at all.

The actual fix: don't let *anything* downstream of this popup's own
signal run synchronously, in the same call stack as the click that
triggered it. Defer the popup's own outgoing re-emission via
`QTimer.singleShot(0, ...)` (`desk.shell.qt_utils.deferred`) at the
point where its *container* (the long-lived, never-destroyed widget
that owns/creates the popup, e.g. `DeskPicker`) re-emits it —
fixed once, at the source, rather than requiring every eventual
receiver to remember to defer its own handling. This applies to *any*
`WA_DeleteOnClose`, `QAbstractItemView`-based popup, not just this one
— `WidgetSpawnMenu` (the only other one in this codebase) got the same
treatment defensively, even though neither of its current handlers
happens to show a modal dialog today. A plain-`QWidget`-with-ordinary
-controls popup (`NewDeskDialog`, `_ItemDialog`, `_AnswerDialog`,
`_PickOverlay`) doesn't have this specific vulnerable code path
(`QAbstractItemView`'s own mouse handling) — no reason to believe the
same fix is needed there absent an actual, confirmed crash report
naming that code path.

## Pressing Tab in a `QGraphicsProxyWidget`-embedded widget can silently hand keyboard focus to an unrelated sibling widget elsewhere on the canvas

Reported (TODO `e69f209`) as "when widgets with carets overlap
visually, sometimes focus seems to switch between them while typing."
Reproduced directly, headlessly, with a real `QGraphicsScene`/
`QGraphicsProxyWidget` (not a guess): two `WidgetFrame`s placed on the
canvas, each wrapping a `QLineEdit`. Typing ordinary characters never
moves focus. Pressing **Tab** does — every time, unconditionally, with
no relationship between the two widgets beyond both being embedded in
the same scene. `QLineEdit` (unlike `QPlainTextEdit`/`QScintilla`,
which consume Tab themselves to insert an actual tab character)
doesn't handle Tab itself, so once its own local search is exhausted,
Qt's default `focusNextPrevChild` chain runs — and for a
`QGraphicsProxyWidget`-embedded widget, that chain doesn't stop at
"this widget's own subtree, nothing else here." It escalates to the
*scene* level and hands keyboard focus to a different sibling
`QGraphicsProxyWidget` item — in this app, a completely unrelated
widget that happens to sit next in the scene's internal item list, not
anything spatially or logically related to the widget just being typed
into. The **visual overlap** in the report isn't a separate
precondition, just what makes the bug legible: the stolen widget's
caret appears in the same screen region the user was just looking at,
reading as "focus flickered" rather than "focus silently jumped to
some unrelated widget," which is the same bug either way — just easier
to notice when the two widgets don't overlap and the caret visibly
teleports across the screen.

**A synchronous fix inside an overridden `focusNextPrevChild` doesn't
work**, confirmed directly — the same non-obvious shape already
documented above for the Lightning Round widget's click-to-focus fix,
one layer removed: `super().focusNextPrevChild()` can return `True`
("handled, nothing to escalate further") and `self.focusWidget()` can
still report the *correct* widget immediately afterward, in the same
call — and the scene's real focus item still ends up on a different
`WidgetFrame` a moment later anyway. `QGraphicsProxyWidget` resolves
which embedded widget actually owns scene-level focus *after*
whatever ran synchronously for the triggering key event, not during
it, exactly like the click-to-focus case — so nothing checked
synchronously inside `focusNextPrevChild` can see (or prevent) the
real outcome.

The fix (`WidgetFrame.focusNextPrevChild`/`_reclaim_focus_if_escaped`
in `src/desk/shell/widget_frame.py`): let the normal `super()` call run
(so cycling between multiple focusable controls *within* the same
widget, e.g. the Stack widget's per-frame fields, still works), then
schedule a `QTimer.singleShot(0, ...)` check for *after* whatever
resolves scene-level focus has actually run. If this widget's own
`QGraphicsProxyWidget` is no longer `scene().focusItem()`, focus
escaped — reclaim it by re-focusing the first (Tab) or last
(Shift+Tab) still-focusable descendant instead of leaving it on the
sibling. If a widget only has one focusable control, this is a
harmless idempotent re-affirm of the same control (which is also what
finally traps the single-control case — an unconditional `return True`
alone, discarding `super()`'s actual side effects, was tried first and
is *not* enough on its own).

General lesson: **any widget embedded via `QGraphicsProxyWidget` that's
meant to behave like an independent floating window (not a tab stop in
some scene-wide sequence) needs to explicitly trap its own Tab/Shift
+Tab focus chain** — Qt has no way to know your app's intent here, and
its default behavior (hand off to the next scene item once a local
chain is exhausted) is exactly backwards for that case. Don't trust a
synchronous check/return value from `focusNextPrevChild` to reflect
what actually happens — verify with `QTimer.singleShot(0, ...)` and a
real embedded `QGraphicsProxyWidget`, the same as any other focus
-resolution timing question in this codebase (see this file's other
`QGraphicsProxyWidget` focus entries).

## `shlex.quote`-ing an entire hand-written-prose blob before typing it into an interactive shell isn't automatically safe just because it's syntactically correct

TODO `624ff3a`: a `claude` widget failed to launch when its initial
prompt had an arbitrary, unbounded chunk of markdown (a `PARKINGLOT.md`
item's full text) appended to it. The command that got typed into the
shell was `exec claude --session-id <uuid> --permission-mode auto
'<prompt>'`, with the *entire* prompt run through `shlex.quote(...)`
first — so this wasn't a case of literally-unescaped shell
metacharacters; the quoting was correct POSIX shell syntax. `shlex.quote`
only guarantees the *shell's parser* sees one inert argument — it says
nothing about an *interactive* shell's other behaviors layered on top of
parsing: bash's default `histexpand` still performs `!`-history
-expansion *inside* an already-single-quoted argument, and the whole
quoted blob is written to the PTY in one `os.write` immediately after
spawning the shell, before there's any guarantee the shell's own
readline has taken over the terminal in raw mode (an early write can
still race the kernel tty layer's canonical-mode line-length limit).
Neither was proven as the exact mechanism here, but both are real gaps
`shlex.quote` alone doesn't close.

Don't treat "the whole string went through `shlex.quote`" as "this is
now safe to type into an interactive shell regardless of size/content."
For anything with unbounded, hand-written prose content (as opposed to
a short, fixed-shape value like a path or an id), prefer keeping what's
typed into the shell short and structurally simple — e.g. a reference
the receiving program can go read for itself (a file path, a line
number) — over splicing the actual content into the command line at
all.

**Update (TODO `fc17b55`):** the exact mechanism (not just a
possibility) turned out to be neither of the two speculated above — it
was simpler: a literal `\n` *character* embedded in the middle of an
otherwise-correctly-`shlex.quote`d string. To an interactive shell's
`readline`, every raw `\n` byte arriving on stdin means "the user
pressed Enter," regardless of whether the line submitted so far is
inside a still-open, unterminated quoted string — so an embedded `\n`
splits one intended command into multiple `readline` submissions, and
bash falls back to its `PS2` (`> `) continuation prompt mid-command.
Confirmed directly with a real, live PTY (`pty.openpty()` +
`subprocess.Popen(["bash", ...])`, one `os.write` of the whole command,
exactly mirroring `TerminalWidget.type_into_shell`). The general lesson
holds either way: `shlex.quote` only guarantees the shell's *parser*
sees one argument once the whole line is submitted — it says nothing
about what happens to raw bytes of that string while an interactive
terminal is still receiving them one at a time.

**Update (TODO `51be2bc`):** the canonical-mode-line-length-limit gap
flagged but never confirmed above turned out to be real too, and hit
independently of the `\n` bug TODO `fc17b55` fixed — a *sufficiently
long single line with no embedded `\n` at all* can still corrupt the
delivery. Confirmed directly, in isolation (a plain `bash -c 'read
line'`, no `shlex.quote`/`printf` involved): this environment's PTY
`termios` canonical-mode line limit (`os.fpathconf(fd, "PC_MAX_CANON")`)
is exactly 1024 bytes, and writing a single unterminated line longer
than that gets truncated at exactly that boundary, with every byte past
it — bell-and-dropped by the kernel's tty driver, *including the line's
own terminating `\n` if the line is long enough that the `\n` itself
falls past the 1024-byte mark*. That last part is the trap: it's not
"the line arrives truncated," it's "the line may never arrive at all,"
since a `read`/`readline` blocked waiting for a line-ending `\n` has no
way to know one was ever sent — indistinguishable from the terminal
just hanging, not misbehaving. A second, independent gap surfaced while
isolating this: `TerminalWidget.type_into_shell`'s single `os.write` to
its non-blocking PTY master fd never checked its return value, so a
short write (confirmed directly: also happens in practice on this fd,
separately from the 1024-byte canonical-mode limit above) silently
dropped its own unwritten remainder too. Both are now guarded against
(`type_into_shell` retries on a short write; the Discuss-launch prompt
was redesigned to reference a file instead of splicing unbounded
content into the command line at all, so the command's length no
longer depends on content length). The actionable lesson: *any* single
line typed whole into an interactive PTY has a hard, kernel-enforced
size ceiling regardless of correct quoting or newline-freedom — check
`PC_MAX_CANON` (`os.fpathconf`) rather than assuming "no `\n`, so it's
safe," and prefer a bounded, fixed-shape command (e.g. "read this file")
over inlining anything whose length isn't bounded by the caller.

## `QListWidget.setItemWidget` content never reaches `itemDoubleClicked` (or any other item-click signal)

TODO `a48e968`: the Parking Lot widget needed each row's title to
respond to a double-click, and each row is placed via
`QListWidget.setItemWidget(item, row_widget)` (a real child `QWidget`
covering the item's whole rect, needed for the row's "Discuss" button
column). The natural-looking approach — connect
`itemDoubleClicked`/`itemClicked` and expect it to fire for clicks
landing anywhere in the row — silently never fires for a row that has
an `itemWidget` set: Qt delivers mouse events to whichever real widget
is under the cursor, and once a child widget occupies that area, the
`QAbstractItemView` underneath never sees the event at all (there's no
DOM-style "bubbling" a plain `QWidget` does by default when it doesn't
override the event and just lets the base implementation ignore it).
This only shows up once a row actually needs an embedded interactive
child (a button, in this case) — a `QListWidgetItem` with only plain
text has no `itemWidget` and `itemDoubleClicked` fires normally, which
is why this wasn't hit by earlier widgets (`widgets/todo/`,
`widgets/questions/`) that use `setItemWidget` far more sparingly.

Confirmed directly: a real `QMouseEvent(MouseButtonDblClick, ...)` sent
to the row's title `QLabel` never reached the `QListWidget`'s own
`itemDoubleClicked` signal in a headless (`QT_QPA_PLATFORM=offscreen`)
test, regardless of `QListWidget` mouse-tracking settings.

Don't rely on an item-level click/double-click signal for content
placed via `setItemWidget`. Instead, give the specific child widget
that needs to respond its own signal for the interaction (e.g. a small
`QLabel` subclass overriding `mouseDoubleClickEvent` to emit a
`pyqtSignal`, as done here) and connect to that directly.

## A headless `QApplication.processEvents()` loop doesn't reliably run a `deleteLater()`-scheduled deletion, even after many iterations

TODO `6f9c51b`: verifying that `desk.shell.event_broker
.EventSubscription`'s `destroyed`-triggered cleanup (unsubscribing from
the event mediator) actually fires when its parent widget is removed,
a headless test called `parent.deleteLater()` then looped
`app.processEvents()` up to 20 times with short sleeps in between —
and the child `EventSubscription` was never actually destroyed
(`sip.isdeleted()` stayed `False`, `destroyed` never fired, cleanup
never ran), even though the exact same code path works correctly in
the real, running app.

`deleteLater()` doesn't delete synchronously — it posts a
`QEvent.Type.DeferredDelete` event for later. A real app's own running
event loop (`QApplication.exec()`) processes every posted event kind,
`DeferredDelete` included, as a matter of course. A synthetic
`processEvents()` loop in a headless test is not guaranteed to do the
same — in this environment, plain `processEvents()` calls alone left
`DeferredDelete` events sitting unprocessed indefinitely, regardless of
how many iterations or how much sleep was added between them (a
plausible-looking "just poll longer" fix would not have worked).

The fix: explicitly drain `DeferredDelete` events too, in the same
loop: `QCoreApplication.sendPostedEvents(None,
QEvent.Type.DeferredDelete)`, alongside `app.processEvents()`. Once
added, cleanup fired immediately.

Any headless test that deletes a `QObject` via `deleteLater()` (rather
than `del`/going out of scope, which Qt handles differently) and then
asserts something about its destruction — a `destroyed` signal firing,
a child cleanup running, a parent's child list shrinking — needs this
explicit drain in the test harness itself, not just `processEvents()`,
or it will report a false negative that looks exactly like a real bug
in the code under test.

TODO `a5f66cc`: for a `QWebEngineView`/`ChromiumWidget` specifically,
the consequence of skipping this drain can be worse than a false
negative -- confirmed directly, a real segfault at process exit (not a
Python exception, so it also clobbers the script's own intended
`sys.exit()` code), reproducible with a plain, unmodified
`QWebEngineView()` on the default profile alone (nothing
project-specific required): construct one `QWebEngineProfile`-backed
view, `deleteLater()` it, pump with plain `processEvents()` only, then
construct/tear down a second `QWebEngineView` before the script ends.
Draining `DeferredDelete` in the pump loop (as above) fixed this
*specific, minimal* repro reliably.

It did not, however, generalize: a real verify script placing several
`kind: "html"` widgets across multiple test functions (each getting
its own real, distinct `QWebEngineProfile` -- previously all shared
Qt's one default profile) kept segfaulting intermittently at
interpreter exit even with `DeferredDelete` properly drained, and even
with each widget's own containing view explicitly `deleteLater()`'d
(via a real `app.exec()`/`quit()` cycle, not just `processEvents()`)
before the next one was created. Confirmed directly that a **real**
`app.exec()` event loop -- run all the way to a genuine `app.quit()`,
the way Desk itself always runs until the user quits -- does not
exhibit this crash at all, with any number of profiles; it is specific
to a script that never enters a real event loop and instead relies on
`processEvents()` polling, then lets the interpreter's own shutdown
sequence race against Qt/Chromium's internal per-profile teardown
(non-deterministically -- the same script could pass cleanly several
runs in a row, then segfault). **The actual running Desk application
is not at risk here**; only test harnesses using the polling pattern
are.

Since every check/assertion in every affected script had already
passed correctly before the segfault (the crash is purely a
teardown-order artifact, not a sign of a real bug in the code under
test), the fix that reliably worked across every affected script:
`os._exit(1 if failed else 0)` instead of `sys.exit(...)` as the very
last line (after flushing stdout), skipping Python's own interpreter
teardown entirely -- the same way force-quitting a process does. This
is the correct fix for *this* problem specifically (a script that has
already finished all its real work and just needs to report a
reliable exit code) -- it would be the wrong fix for a script that
still had meaningful cleanup of its own to do.

A related, separate, real bug this surfaced: `ChromiumWidget`'s own
`destroyed`-signal-deferred profile cleanup
(`self.destroyed.connect(lambda: profile.deleteLater())`) could itself
raise `RuntimeError: wrapped C/C++ object of type QWebEngineProfile
has been deleted` if the underlying C++ profile was already gone by
the time the lambda fired (observed during exactly this kind of
interpreter-shutdown-race window) -- an uncaught exception escaping a
Qt-signal-invoked slot, the same crash-risk shape as the "uncaught
exception in a slot" entry elsewhere in this file. Fixed with an
explicit `PyQt6.sip.isdeleted(profile)` guard before calling
`deleteLater()` on it, rather than assuming the object is always still
alive when the signal fires.

TODO `5242aeb`: the exact same crash shape recurred with `EventSubscription`
itself (`self.destroyed.connect(lambda: mediator.unsubscribe_all(instance_id))`)
across two unrelated verify scripts sharing one process -- a script's
own test function built a real, short-lived `EventMediator()` +
`EventSubscription` (going out of scope at the end of that test
function), and a *later*, unrelated test function's own widget
construction was enough to trigger Python's garbage collector to
finally tear the earlier pair down -- at which point the destroyed
-lambda fired and `mediator.unsubscribe_all(...)` raised
`AttributeError: 'EventMediator' object has no attribute '_lock'`
(the object's own `__dict__` already partially cleared by GC), a SIGABRT
(exit 134), not a catchable Python exception. Confirmed this is a
test-harness-only artifact, not a production risk (the same
"the actual running Desk application is not at risk here" conclusion
as the `ChromiumWidget` case above): a real `EventMediator` is a
single, process-lifetime singleton (`ServerHandle.event_mediator`),
never garbage collected while Desk is running, so a real
`EventSubscription` can never outlive it. The fix (in the affected
verify script, not production code): order test functions so one that
constructs its own real `EventMediator`/`EventSubscription` runs
*last* in the file -- nothing constructed afterward in the same
process to trigger a GC pass that reaps it at a bad moment. If a
verify script needs more than one such test, each should get this same
treatment, or the mediator/subscription should be explicitly `.stop()`'d
and dereferenced before the next test runs, rather than left to an
unpredictable later GC pass.

## A `QGraphicsProxyWidget`-embedded widget can silently grow itself back to fit its layout's minimum size, on a *later* event-loop turn — `QLayout::SetNoConstraint` alone doesn't stop it

TODO `33d3e8d`: `WidgetFrame`'s chrome is counter-scaled (see
`design-docs/widget-ux.md`'s Chrome Stays a Constant Screen Size) —
`apply_scale(view_scale)` sets chrome children's *local* fixed sizes to
`CONST / view_scale`, which grow large once `view_scale` gets small
(deeply zoomed out). At a small enough on-screen size (a widget
resized down near `MIN_WIDTH`/`MIN_HEIGHT` while also zoomed far out),
those exploded local chrome minimums can exceed the frame's own actual
local size — and something in `WidgetFrame`'s `QGraphicsProxyWidget`
embedding (`scene().addWidget(frame)`) reacts by silently resizing the
frame itself back up to fit that larger minimum, confirmed directly by
observing `frame.width()`/`frame.height()` grow well past the size it
was explicitly `resize()`d to, with no explicit resize call anywhere
in between.

The natural-looking fix — `layout.setSizeConstraint
(QLayout.SizeConstraint.SetNoConstraint)` on the frame's own top-level
layout, which does stop that *layout's own* `activate()` from
resizing its widget — measurably shrank the effect but did not
eliminate it: a smaller, title-text-length-dependent regrowth still
occurred, and critically, on a **separate, later** processed event,
not synchronously within the call that triggered it (confirmed
directly: reading the frame's size immediately after the triggering
call, with no intervening `processEvents()`, shows the correct size;
a `processEvents()` call afterward is what reveals the regrowth). A
test/check performed synchronously right after zooming can miss this
entirely and pass by accident; the same check will fail once the
event loop actually gets to run (i.e., in the real app, or in a
headless test that pumps events).

Confirmed the actual mechanism is independent of the frame's own
`QLayout::SizeConstraint` setting — it's `QGraphicsProxyWidget`'s own
embedding sync (reacting to the widget's `LayoutRequest` and
resizing the proxy — and therefore the widget — to match its now
-larger effective size hint) on a queued/deferred basis, not something
`SetNoConstraint` has any control over.

Fixed with the same shape already used for the Desk picker/zoom
control HUD drift bug (TODO `82d66c0`/`4adfcad`/`1f9bd34`): snapshot
the known-good size *before* the operation that might trigger this,
then reassert it via `QTimer.singleShot(0, ...)` afterward — deferred
reassertion reliably wins because it runs *after* whatever queued
correction Qt itself performs, the same reasoning that made a
synchronous reassertion insufficient for the HUD-drift bug too. See
`WidgetFrame.set_view_scale`/`_reassert_size`.

## `QWidget.setStyle()` on a descendant is silently overridden by *any* ancestor's `setStyleSheet()`, regardless of call order — and `style().objectName()` can't detect this

TODO `465c404`/`593a464` each fixed a widget's native-style-painted
button chrome desyncing from its text under the Workspace Canvas's zoom
(see the entry above on native-style-drawn controls) by calling
`button.setStyle(QStyleFactory.create("Fusion"))` directly on the
affected buttons. TODO `8afef71`, generalizing that fix to every widget
via `WidgetFrame` (which wraps every widget's content before it's
embedded), found this approach doesn't actually work once the widget is
wrapped in a real `WidgetFrame` — and quite possibly never did in the
real running app, since neither original fix's own verification ever
constructed a real `WidgetFrame` around the widget (both tested via a
bare `scene.addWidget(widget)`).

The mechanism: `WidgetFrame` itself calls `self.setStyleSheet(...)` on
itself, for its own border (`_apply_border_scale`). Confirmed directly:
the moment *any* ancestor in a widget's parent chain has a stylesheet
set — even one whose CSS selector doesn't target the descendant at all
(`WidgetFrame`'s own rule is scoped to `WidgetFrame { border: ... }`,
nothing about buttons) — Qt silently discards whatever `style()` a
descendant widget had been explicitly given via `setStyle()` and routes
it through Qt's internal stylesheet-aware proxy style instead. This
happens **regardless of call order**: setting a descendant's style
*before* the ancestor gets its stylesheet doesn't survive it, and
calling `setStyle()` *again* *after* the ancestor's stylesheet is
already set doesn't stick either — it's overridden immediately, not
merely at the next repaint.

A second trap compounded this: the verification technique used to
"confirm" the original fixes worked — checking `widget.style()
.objectName() == "fusion"` — can't actually detect this. In this
codebase's offscreen (`QT_QPA_PLATFORM=offscreen`) test environment,
*both* the untouched platform-default style and a freshly
`QStyleFactory.create("Fusion")`-created style report as
indistinguishable `QCommonStyle`-wrapped objects with `objectName() ==
"fusion"` — so that check passes trivially whether or not a specific
`setStyle()` call actually took effect, and can't tell a genuinely-fixed
button apart from one silently reverted by an ancestor's stylesheet.

If a fix depends on a specific widget-level Qt style/stylesheet
actually being in effect, don't verify it by introspecting
`style()`/`objectName()`/`type(style())` — pixel-sample the widget's
actual rendered output instead (`widget.grab().toImage()
.pixelColor(x, y)`), which directly proves what got painted. And if a
widget sits inside any container that might set its own stylesheet
(chrome, a themed panel, ...), prefer setting the fix as a stylesheet
on the *content root* itself rather than `setStyle()` on individual
descendants — a stylesheet set directly on a widget (or an ancestor
closer than the one causing trouble) cascades correctly to every
descendant, present *and* future, and reliably wins for the specific
CSS properties it declares. See
`src/desk/shell/widget_frame.py`'s `CONTENT_ZOOM_SAFE_STYLESHEET`.

## `mlx_whisper.transcribe(path, ...)` silently requires the `ffmpeg` CLI, even for a plain WAV file

Passing a file path string to `mlx_whisper.transcribe()` (or calling
`mlx_whisper.audio.load_audio()` directly) unconditionally shells out
to the `ffmpeg` CLI binary to decode it -- confirmed directly: on a
machine with no `ffmpeg` installed and no package manager (Homebrew)
available to install one, transcribing an ordinary 16 kHz mono 16-bit
PCM WAV file raised `FileNotFoundError: ffmpeg`, not some
format-specific error. This holds for every input format, not just
exotic ones -- there's no "WAV doesn't need ffmpeg" fast path.

Nothing about `mlx-whisper`'s own installed dependencies (`pyproject.toml`
doesn't list it as a dependency of `mlx-whisper` itself) surfaces this
requirement ahead of time; it only appears at the first real
transcription call.

If the caller already controls the audio format end-to-end (as
`src/desk/speech.py`'s only caller, the Voice Input widget, does --
it records via `QAudioSource` at exactly 16 kHz mono 16-bit PCM), skip
`mlx_whisper`'s path-based loader entirely: decode the WAV directly
with the stdlib `wave` module into a normalized float32 NumPy array,
and pass that array to `mlx_whisper.transcribe()` instead of a path
string -- `transcribe()`'s own signature already accepts
`Union[str, numpy.ndarray, mlx.core.array]`, and only the `str` branch
touches `ffmpeg`. This avoids adding a new system-level (non-pip)
binary dependency for a case that doesn't actually need one. See
`src/desk/speech.py`'s `_read_wav_as_float32`.

## `mlx_whisper.transcribe()` contacts the Hub over the network even when the model is fully cached locally -- and can hang for a long time if the network is unreachable rather than merely absent

Every call to `mlx_whisper.transcribe()` routes through
`mlx_whisper.load_models.load_model()`, which calls
`huggingface_hub.snapshot_download(repo_id=...)` -- and
`snapshot_download()` contacts the Hub to resolve `"main"` to a commit
hash and verify the cached files match, *even when every required file
is already present in the local cache*. (`mlx_whisper`'s own
`ModelHolder` class memoizes the loaded model in-process, so in a
long-running app this network round trip only happens on the *first*
transcription per process -- easy to miss during quick manual testing
where the surprising cost only shows up once.)

If the Hub actively refuses the connection (e.g. nothing listening on
the port), the failure is fast and `snapshot_download()` falls back to
the local cache transparently. But confirmed directly with a
genuinely unreachable (black-holed, non-responding) address -- the
realistic "no network" case, not "server said no" -- the same call
blocked for **~77 seconds** before giving up and falling back to the
local cache. For a feature explicitly pitched as local/offline
(`src/desk/speech.py`, the Voice Input widget), that's a real, severe
regression from the expected experience, not a cosmetic log line.

Setting the `HF_HUB_OFFLINE` *environment variable* at this point does
**not** fix it: `huggingface_hub.constants.HF_HUB_OFFLINE` is computed
once, from `os.environ`, at the moment that module is first imported
-- which has already happened by the time any of this code runs.
Every later check (`constants.is_offline_mode()`) just returns that
frozen module-level bool; it never re-reads `os.environ`. The fix is
to patch the module attribute directly --
`huggingface_hub.constants.HF_HUB_OFFLINE = True` -- for the duration
of the call (save/restore the previous value), *after* independently
confirming the required files are already cached (so skipping the
network is actually safe). Confirmed this drops the same
artificially-unreachable-network case from ~77s to ~1.5s. See
`src/desk/speech.py`'s `_force_hub_offline`.

## `QWidget.isVisible()` is unconditionally `False` for any descendant of a top-level widget that was never `show()`n

`isVisible()` reflects whether a widget would actually be visible *on
screen* -- which requires every ancestor up to and including the
top-level window to be shown. A widget built and tested via
`build()`/`QApplication(...)` without ever calling `.show()` on
anything (the norm for this project's offscreen, `QT_QPA_PLATFORM=
offscreen` widget tests) has no visible top-level ancestor at all, so
every descendant's `isVisible()` returns `False` -- even immediately
after an explicit `child.setVisible(True)` call on that exact widget.
Confirmed directly: a `QLabel` parented to a never-shown top-level
`QWidget` still reports `isVisible() == False` after
`label.setVisible(True)`.

Caught while writing `tests/verify/verify_claude_desk_widget.py`: a
`wait_until(lambda: widget._permission_label.isVisible())` check timed
out (even at 90 seconds) despite the underlying feature working
correctly the whole time -- confirmed by the very next real assertion
in the same test (clicking the Allow button resolved a real pending
permission and the file got created). The check itself, not the
product code, was broken.

Use `child.isVisibleTo(ancestor)` instead, which reports the explicit
visibility flag relative to a given ancestor rather than actual
on-screen visibility -- or check the widget's own underlying state
directly (e.g. a plain Python list/flag the widget already tracks)
rather than a Qt visibility query, when a test never calls `.show()`
on anything (which most of this project's own widget tests correctly
don't, to stay fast and headless).

## `watchdog`'s dispatch thread re-enters caller code *while holding its own internal lock* -- so a caller must never hold its own lock across a call into `Observer.schedule()`/`unschedule()`

`watchdog.observers.api.BaseObserver.dispatch_events` wraps its entire
per-event handler loop in `with self._lock:` (its own internal
`RLock`), and that loop calls straight into every registered
`FileSystemEventHandler.dispatch()` -- i.e. into caller code -- without
ever releasing the lock first. This isn't documented anywhere obvious
(it reads like an implementation detail of watchdog's own bookkeeping,
not something a caller's event handler needs to know about), but it
means: **any lock a caller's event-handler callback acquires must never
also be a lock that caller's own `schedule()`/`unschedule()` call sits
behind** -- otherwise a thread already holding that lock and calling
`schedule()` (which needs watchdog's lock) can deadlock against
watchdog's dispatch thread (which holds its lock and needs the
caller's lock to invoke the handler) -- a textbook AB-BA cycle, not a
rare one: it fires reliably whenever a new `schedule()` call races an
in-flight dispatch on any other already-scheduled watch.

Found the hard way: `desk_services.file_watcher.service.
FileWatcherService.watch()` (TODO `578cb6b`) called `self._observer.
schedule(...)` while holding its own `self._lock`, and its
`_NormalizingHandler` called back into `self._dispatch`, which also
needed `self._lock` -- exactly this cycle. It reliably hung Desk on
ordinary launch (`DeskWindow.__init__` schedules a new watch right as
earlier-registered watches are actively dispatching from
`_provision_temp_ui`'s own file writes), reported as the whole app
hanging with no window ever painting, recoverable only via Ctrl+C. Not
a rare interleaving -- it happens on a large fraction of real launches,
since Desk always has multiple watches active by the time it schedules
its last one. Fixed (TODO `c4d79f0`) by never holding `self._lock`
while calling into `self._observer.schedule()`: compute what's needed
under the lock, release it, call `schedule()`, then re-acquire briefly
to record the result (re-checking that the key is still wanted, to
avoid leaking the native watch if every subscriber cancelled while
`schedule()` was in flight).

The general rule this implies: treat *any* watchdog `Observer` call
(`schedule`, `unschedule`, `unschedule_all`) the same way you'd treat a
call that might re-enter your own code -- never make it from inside a
lock that your own event-handler callback (directly or transitively)
also needs.

## A single, manually-bumped integer shared by two concurrent branches from the same base collides silently at merge time, with nothing recording that it happened

`src/desk/temp_ui.py`'s `TEMPUI_DOC_VERSION` (a plain `int`, bumped by
exactly 1 per meaningful doc change, TODO `f7b1611`) looked safe because
every *individual* bump was reviewed and correct in isolation. It wasn't
safe across two branches: TODO `63bfd42` (pipe-chained verb DSL) and
TODO `4eb3d9e` (promoted-widget staleness) both started from the same
base version (43) on separate branches and each independently bumped it
to 44 -- a completely ordinary, correct-looking change on either branch
alone. Merging them (`9caf3c6`) required `git` to reconcile two
`TEMPUI_DOC_VERSION = 44` assignments; whoever resolved the conflict
renumbered one side's content to 45 (and a third, dependent bump,
`bf32b3c`, to 46) so the two sets of changelog entries wouldn't literally
collide -- but the ~280-line hand-written bump-log comment directly above
the constant, and `TODO.md`'s own "bumped to 44"/"bumped to 45" prose for
those two items, were never touched by that renumbering (nothing
automatic ties them to the constant), so they quietly went stale at
exactly the moment of the merge, with no error, no test failure, and no
diff anyone was likely to scrutinize for it.

The general lesson: a single global counter (version number, sequence id,
anything meant to be "the next one") that's bumped by hand on more than
one active branch is a merge hazard *by construction*, not just a style
nit -- the value itself can be reconciled mechanically, but any prose
that asserts what the value's history was (a changelog, a bump-log
comment, a commit message) can't be, and nothing will flag the mismatch
afterward. Prefer a scheme where each contributor mints their own
unique identifier (e.g. a hash derived from content or a timestamp,
`desk.temp_ui.generate_tag`, TODO `6839365`) instead of incrementing a
shared counter, whenever two branches minting one concurrently is a real
possibility.

TODO-less follow-up to `a5f66cc`: the claim above that the running Desk
app "is not at risk" was wrong for quitting a desk containing
`kind: "html"` widgets (observed with `draw-with.desk`: "Release of
profile requested but WebEnginePage still not deleted" then a segfault
on every quit). `app.exec()` returning is not enough -- `main()` must
itself delete the window and drain `DeferredDelete` (a few passes,
since the profile's `deleteLater()` is queued by the page's
destruction) before returning, or interpreter shutdown races
Chromium's profile teardown. Fixed in `desk/app.py`.

TODO `99eb1bc` (project widgets under `desk_widgets/`): a new source of
entries for `DeskWindow.self._widgets` has a real ordering constraint
that isn't obvious from `self._widgets`' own type (`dict[str,
WidgetInfo]`) or from `_load_desk_widgets`'s signature -- it has to be
merged in *before* `_load_desk_widgets` runs, not after, because
`_load_desk_widgets` resolves each saved widget instance's `widget_id`
by a plain `self._widgets.get(state.widget_id)` and silently drops the
instance (no error, just never placed) if that lookup misses. Got this
backwards on the first pass here (planned to merge project widgets in
*after* `_load_desk_widgets`, matching where the analogous discovery
call sat in an earlier sketch) and only caught it by actually reading
`_load_desk_widgets`'s body before wiring up the call site, not by
inference from names/types. The same trap applies to
`_refresh_builtin_schemas` (a widget's own `state_schema` needs it
re-run after any new source populates `self._widgets`, or that
source's schema silently doesn't take effect until the next unrelated
hot-reload). General lesson: before adding a new call that populates
`self._widgets` from anywhere, trace forward to every place that reads
`self._widgets` synchronously afterward in the same code path (not just
grep for "self._widgets =" assignments) -- a dict lookup that quietly
returns `None`/misses gives no signal that ordering was wrong.

TODO `20ca851` (`ClaudeSession` turn pairing): `claude_agent_sdk.ClaudeSDKClient`
has exactly **one** shared, unlabeled message stream per connection --
no request/turn id on any frame -- and `receive_response()` is just an
`async for` over it that stops at the first `ResultMessage`. Two
non-obvious consequences: (1) two overlapping consumers silently split
the stream between them; (2) worse, and needing no overlap at all,
anything the CLI emits while *no* consumer is iterating (a
`ScheduleWakeup` continuation, a background-task notification) stays
buffered, and the next `receive_response()` consumes it -- including its
stale `ResultMessage`, ending the new turn early and leaving the real
answer for the turn after, a permanent constant offset (observed: -3).
The old per-prompt `receive_response()` consumer could not notice either.
Fix: one persistent reader as the only consumer (`receive_messages()`),
turns serialized by a lock, every message tagged with a turn id and an
unsolicited flag. Recognize the symptom as replies consistently filed
under an earlier request. Unfixable without CLI-side request ids: an
unsolicited turn that begins after our query is sent but runs first is
still attributed to our turn.

TODO `53779f4` (`WidgetFrame.stale_changed` -> `WorkspaceView.frames_changed`):
connecting a *lambda* to the new `WidgetFrame.stale_changed` signal inside
`WorkspaceView.add_widget` (`frame.stale_changed.connect(lambda _s:
self.frames_changed.emit())`) deterministically broke
`verify_widget_focus.py`, `verify_trap_widget_tab_focus.py` (focused/unfocused
titlebar colors never updated) and made `verify_stale_marker_click_dialog.py`
segfault, even though nothing ever emitted the signal in those tests.
Connecting a bound method on the view
(`frame.stale_changed.connect(self._on_frame_stale_changed)`) made all of them
pass again. The mechanism wasn't pinned down (it looks like an interaction
between a Python closure slot on a `WidgetFrame` and the focus-tracking/
teardown of frames), so: when adding signal wiring on `WidgetFrame`, use a
bound method on a long-lived object, not a lambda, and run the focus and stale
verify scripts. Found because the full `tests/verify/` sweep caught it; the
isolated new-feature script (`verify_open_widgets.py`) passed either way.

TODO `9585a5a` (widget shapes distort at low zoom): the report was real and
general (every widget kind regrew at low zoom, not just Claude (Desk)), and
TODO `33d3e8d`'s `SetNoConstraint` + one deferred `_reassert_size` only
covered part of the cause. A `WidgetFrame`'s *derived* minimum size is the
largest minimum over **all** `QStackedLayout` pages -- the hidden normal page
counts even while the greeked page is showing, and its counter-scaled chrome
(`CONST / view_scale` local px) is enormous at low zoom -- plus the content's
own minimum; `QGraphicsProxyWidget`'s embedding silently grows the proxy up to
it. At any zoom, content whose minimum exceeds its placed size does the same
(Claude (Desk)'s top row had grown to ~620px in a 480px frame through several
TODOs' worth of added labels). Fix: an explicit `setMinimumSize(1, 1)` on the
frame. Lessons: (1) when a widget is "too small to fit", clip it, don't let
Qt regrow the frame; (2) a headless `WorkspaceView` repro (place real widgets,
`view._rescale(...)`, pump events, compare `proxy.size()`) reproduces this
faithfully -- the "no live repro" in the original report was avoidable, and the
screenshot concern in it doesn't apply; (3) every label added to a crowded
widget row widens its minimum -- check `minimumSizeHint()` against
`default_size` when adding to one.

`EventSubscription` + a test-local `EventMediator` (found via
`verify_minimap.py` aborting with `-6` at interpreter exit, intermittently
passing): `EventSubscription` connects `destroyed` to a closure calling
`mediator.unsubscribe_all(instance_id)`. If a test builds a widget with a
mediator that is only referenced from a test function's locals, the mediator
can be garbage collected before the widget at shutdown, and the callback hits a
half-torn-down mediator (`AttributeError: ... no attribute '_lock'`) -- an abort,
not a failure, and order-dependent so it passes most runs. Keep every test
mediator alive for the whole run (the `_keep` helper in the newer
`verify_*` scripts).

## Focus moving between controls of ONE embedded widget fires no scene-level signal

TODO `b4d99a1` (the focus logger): `QGraphicsScene.focusItemChanged` reports a change
of *proxy item*, so focus moving from one `QLineEdit` to another inside the same
`WidgetFrame` produces no `focus_item` at all (confirmed directly, headlessly). The
only place to see it is the per-widget `QEvent.FocusIn`/`FocusOut` (with their
`reason()`), which an app-level event filter receives for each embedded control. A
diagnosis built only on `focusItemChanged` is blind to "the caret jumped to another
box in the same widget". Handy corollary: both signals are delivered *synchronously*
from inside `setFocus()`, so a Python slot's own call stack
(`sys._getframe`) contains the Python code that requested the focus change; if it
contains none, Qt itself (key/mouse handling) did it.

## A focus slot's Python stack always contains the event-loop entry, so "no Python frame" never shows up

TODO `48fd3e0`: the focus logger's `py=` was meant to read `native` when Qt itself changed
focus (see the entry above), but in the real app it never did. Every Python slot Qt calls from
the event loop has `main` and `<module>` beneath it (`app.exec()` is called from there), so
the collected stack was never empty: a change Qt made on its own and one made inside Qt's C++
handling of an input event both read `py=app.py:62:main<__main__.py:6:<module>`. That made the
first real capture of the "caret jumps" bug (`investigations/text-focus-stability.md`) ambiguous.
Stripping hard-coded names (`main`, `<module>`) would also hide a genuine direct call. What works
is capturing, from a `QTimer.singleShot(0, ...)` slot, the `(code, line)` of the Python frames
beneath that slot and dropping a matching outermost run from later stacks. The *line* must match
as well as the code: the entry frames always sit on one `exec()` line, whereas a test (or
startup code) driving the loop from several `processEvents()` lines needs a single call site
for the stripping to apply, and a direct `setFocus()` from the same function at another line
must not be stripped. Related: `sys._getframe(2)` raises `ValueError` when a slot runs with no
Python frame beneath it (teardown); guard it.

## Native-style branch/section arrows recurred in the Markdown widget (follow-up to the `QTreeView` branch-arrow entry above)

The same bug recurred in the Markdown widget's TOC (TODO `333bebf`): the symptom there was large arrows detached from their rows, far below the tree. Any new `QTreeView`/`QTreeWidget` in a widget should use `desk.shell.qt_controls.painted_branches`, and `QToolButton.setArrowType()` should be avoided in favor of a painted `QIcon` (its size ignores the font).

## `QComboBox` in a zoomed `QGraphicsProxyWidget`: native painting desyncs, the popup is placed with untransformed `mapToGlobal`, and parenting it to the embedded frame shifts it again

Reported on Claude (Desk)'s dropdowns (TODOs `0f2c458`, `7bc07a8`, `ff0628a`, `5303de6`). The collapsed control is native-style painted and the list is a separate top-level window, so under canvas zoom the control scales wrongly and the list lands detached from it. Use `desk.shell.qt_controls.PaintedComboBox`, which paints itself and places the popup from the control's real on-screen rect (proxy -> scene -> view). Three traps it encodes:

- **Never parent the `Qt.Popup` to the embedded `WidgetFrame`.** `Qt.Popup` is documented as always globally positioned, but with that "alien" parent macOS placed it a roughly constant offset away (about 212pt right, 15-25pt down in the live app). Qt's own geometry getters echoed the requested position and hid it; only real screen pixels (`QScreen.grabWindow(0)`, `QCursor.pos()`) showed it. A constant offset that doesn't scale with zoom means a coordinate-origin bug, not arithmetic. `parent=None` fixes it.
- **Don't emit from a closed `WA_DeleteOnClose` popup through a `QTimer` closure.** Same crash as `_DeskListPopup` (see the entry on that above): emit synchronously after `close()`, defer on the long-lived container's connection with `desk.shell.qt_utils.deferred`.
- **A pan/zoom while the popup is open strands it** (it's an OS window that never moves), and the control ignores the wheel so this is easy to trigger; the control closes the popup when its on-screen rect drifts.

The offscreen QPA platform misled the investigation twice: it showed a "settling" effect (showing the popup changed the control's computed rect) that never happens on real macOS, and it can't show OS window placement at all. `desk_screenshot_widget`/`desk_screenshot_desk` use `QWidget.grab()`, which can't see a separate top-level popup either. Verify placement in a real (cocoa) process with a screen capture, or live. The full chronology is on branch `investigations/combo-box-misplacement`.

## `compute_version_hash` read a job's whole self-managed venv, so install timed out every time

TODO `e5b5567`. An Installed Job's version hash reads every byte of every file under the job directory. A python job with its own `.venv/` (opencv/easyocr/torch: ~27,000 files, ~1 GB) took 5.0-5.5 s to hash, just over `GuiBridge.call`'s 5 s timeout, so `desk_install_job` and `desk_run_installed_job` (which recomputes the hash first) failed with "GuiBridge: GUI thread did not respond in time" on every attempt: not racy, not session-dependent, not fixed by a reboot. The misleading part: `GuiBridge` does not abort the work when the waiting thread gives up, so the install usually *succeeded* in the background while the tool reported failure, and other `desk_*` tools kept working, which made a stuck-UI or concurrent-session theory look plausible (the first report blamed a blocking `.gitignore` dialog, TODO `0593797`, a real but different problem). Recognize it by: the same timeout on one specific job, every time, with the GUI otherwise responsive. Fix: the hash skips the job's top-level `.venv/`; dependency versions stay covered through `requirements.txt`/lockfiles outside it. Any new generated-artifact directory inside a job needs the same carve-out (as `target/` has), or its first appearance changes the approved hash too.

## `QMediaPlayer`'s default FFmpeg multimedia backend can hang the whole app on close, once it's actually played something

Found chasing `FEEDBACK-DESK-closing-a-kind-python-widget-that-owns-a-qmediaplayer-qtmult-2026-11-22-2258` (`desk_widgets/video_player/widget.py`, a `kind: "python"` widget). Closing the widget while a video was playing hung all of Desk, requiring a force-quit, with nothing in `desk.log` (consistent with a true deadlock, not a raised exception). Bracketed logging around the widget's own `destroyed` handler proved the hang was *downstream* of that handler -- every one of its own teardown steps (`sink.videoFrameChanged.disconnect()`, `player.stop()`, `watcher.stop()`) logged completing, including the very last line, before the app froze. So no amount of rearranging this widget's own teardown code could have fixed it: the bug is in Qt's own post-`destroyed` child-`QObject` cleanup.

Isolating it further: an instance that was placed but never played closed fine; one that had played and was then explicitly paused well before closing still hung — "is something actively playing at the moment of close" is not the right mental model; "has this `QMediaPlayer` ever actually decoded anything" is closer. A web search then matched this to multiple independently-reported Qt6/PyQt6 freeze/hang bugs against `QMediaPlayer` specifically on the FFmpeg backend (the default on macOS/Windows/Linux/Android since Qt 6.5; AVFoundation was default before that, in 6.4) -- including [QTBUG-120198](https://qt-project.atlassian.net/browse/QTBUG-120198), a process aborting in a *static destructor* inside `Qt6Multimedia`, in a platform media-devices singleton -- a process-lifetime teardown path, not anything a single widget's code could reach.

Fix, confirmed live (full Desk restart, played the same file that previously hung, closed it): set the `QT_MEDIA_BACKEND` environment variable to `"darwin"` before anything in the process constructs its first `QtMultimedia` object (`os.environ.setdefault(...)`, at the top of the widget module, before the `PyQt6.QtMultimedia` import) -- this switches Qt to the native AVFoundation backend instead. Two things make this easy to get wrong:

- **The backend is resolved and cached once per process, on first real use** -- not per `QMediaPlayer` instance, and not something a later `os.environ` change can retroactively undo. Setting the env var after anything in the process has already touched `QtMultimedia` (including in an already-running Desk session mid-investigation) has no effect at all; a full restart is required to actually test a change to it.
- **This is process-wide, not per-widget.** Any other widget using `QtMultimedia` (e.g. `QCamera`/`QScreenCapture` in `desk_widgets/video_preview/widget.py`, TODO `d95a323`) shares whichever backend got resolved first -- each such widget module sets the same `os.environ.setdefault` defensively, so the fix holds regardless of which one happens to touch `QtMultimedia` first in a given session, but only one of them actually "wins" the resolution; the `setdefault` on the others is a no-op by the time they run.

## A `destroyed`-connected slot can't safely touch the object whose signal just fired, even read-only

Found while adding diagnostic logging to the hang above. The intuitive assumption -- "`destroyed` fires at the very start of a `QObject`'s own destructor, before its children are deleted, so `self` should still be a valid, readable object at that exact moment" -- is wrong in a way that matters: calling `self.thread()` from inside a slot connected to `self.destroyed` raised `RuntimeError: wrapped C/C++ object of type VideoPlayerWidget has been deleted`, confirmed directly in a headless repro. Whatever PyQt6/sip's own "has this wrapper been invalidated" bookkeeping checks, it treats the object as gone before (or concurrently with) emitting its own `destroyed` signal to Python slots -- not after, as the signal's name and documented emission point might suggest.

This is why `desk_widgets/video_player/widget.py`'s and `desk_widgets/video_preview/widget.py`'s own `destroyed`-connected teardown closures capture every resource they need as separate local variables (`player = self._player`, `session = self._session`, ...) *before* connecting the closure, and never reference `self` (or call any method on it) inside the closure body itself -- those captured objects, being `self`'s own children rather than `self` itself, are still genuinely safe to touch at that point (per `destroyed`'s own documented ordering: a parent's children are only deleted *after* its `destroyed` signal is emitted). `self` itself is the one object in scope that's already off-limits.

## `QTimer.singleShot(ms, lambda: ...)` isn't tied to any object's lifetime -- it can fire after the object its closure captures has already been destroyed

Found in the same `video_preview` widget (TODO `d95a323`) while adding a grace-period check ("has camera/screen capture actually gone active within N seconds, or is macOS silently withholding permission with no error signal at all -- confirmed separately that `QCamera`/`QScreenCapture`'s own `errorOccurred`/`error()` just never fire for a denied permission here"). The first version used `QTimer.singleShot(3000, lambda: self._check_startup_stalled(token))`; a headless repro that deleted the widget *before* that 3 s elapsed crashed with the same `RuntimeError: wrapped C/C++ object ... has been deleted`, this time from inside the lambda, well after the widget (and its child `QCamera`, also referenced in the same closure) had already been torn down. Unlike a signal/slot connection -- where Qt's own machinery disconnects (and, with `Qt.ConnectionType` defaults, simply never invokes) a slot whose receiver object has been destroyed -- a bare `QTimer.singleShot` call schedules its callback against an anonymous, static timer with no owning `QObject` at all; nothing about deleting `self` (or anything `self` owns) cancels it.

Fix: construct a real `QTimer(self)` instead (parented, so it's a genuine child `QObject` destroyed along with `self` the same safe way any other child is -- see the `destroyed`-ordering entry above), `setSingleShot(True)`, connect its `timeout` signal to the handler, `.start(ms)`. A child timer being destroyed stops its own pending timer event as part of normal `QObject` teardown, so it can no longer fire at all once that happens -- as opposed to a bare `singleShot` callback, which exists independently of any object and will try to run regardless.

## DeskRecorder's own in-progress recording file can't be read as video while it's still being written

Investigated for TODO `d95a323`, considering "stream a live preview by reading the file DeskRecorder is already writing to disk" as an alternative to adding a new frame-forwarding message to its own control protocol. Confirmed directly: `ffmpeg -i <path>` against an actively-recording DeskRecorder screen capture's own output file failed with `moov atom not found` / `Invalid data found when processing input` -- not a transient race, a structural property of how the file is written. Qt's `QMediaRecorder` (which DeskRecorder's `VideoFeature` pipeline uses, `src/desk/recorder_app/features.py`) writes a plain (non-fragmented) MP4: the `moov` atom -- the index a demuxer needs to make any sense of the file at all, including just discovering it has a video track -- is only written once, at finalize/stop, not incrementally. A *fragmented* MP4 (moov written once up front with just codec parameters, followed by a stream of `moof`+`mdat` fragments) would be tailable this way, but Qt Multimedia's own public recorder API doesn't expose a way to request that muxer mode. Don't assume "it's writing to disk anyway, so the growing file must be a valid read source" for any MP4-recording pipeline without checking this first -- the fix that actually worked instead was tapping the recorder's own already-live `QVideoSink` (already wired to the same `QMediaCaptureSession` for stall detection) and forwarding throttled JPEG snapshots over the existing control socket, not reading the file at all.

## `QPlainTextEdit.setExtraSelections` takes a `QTextEdit.ExtraSelection`, not a `QPlainTextEdit.ExtraSelection` -- the latter doesn't exist

While building the Video Timeline widget's (TODO `9493c8d`) transcript-highlight-follows-playhead feature: `QPlainTextEdit.ExtraSelection()` raises `AttributeError: type object 'QPlainTextEdit' has no attribute 'ExtraSelection'. Did you mean: 'extraSelections'?` at runtime -- not a typo, and not caught by any static check run on this code (PyQt6 stubs accepted it; only an actual headless construction call surfaced it). `ExtraSelection` is a nested struct type defined once on `QTextEdit`; `QPlainTextEdit` (a sibling implementation sharing the same text-layout engine, not a `QTextEdit` subclass) reuses that same type for its own `setExtraSelections()`/`extraSelections()` methods rather than defining its own copy, which PyQt6's naming makes easy to assume incorrectly the other way (every other `QPlainTextEdit` API that mirrors `QTextEdit` -- `setPlainText`, `textCursor`, etc. -- really is defined directly on `QPlainTextEdit`). Fix: `from PyQt6.QtWidgets import QTextEdit` and construct `QTextEdit.ExtraSelection()` even in a file that otherwise only ever touches a `QPlainTextEdit`.

## `pyqtSignal(int)` silently wraps a value outside the 32-bit C `int` range instead of raising

Found while revising the Video Timeline widget (TODO `ffe443b`) to show every recording at once: a custom `_TimelineRuler.playhead_moved`/`query_requested` signal, declared `pyqtSignal(int)` and carrying an absolute epoch-ms position (routinely ~1.8e12, always far past +/-2,147,483,647), delivered a **wrong, silently-corrupted value** to the connected slot -- not an exception, not a warning, just a different, smaller number with no indication anything went wrong. Confirmed directly and minimally: a bare `QObject` with both a `pyqtSignal(int)` and a `pyqtSignal(object)`, emitting the identical large Python `int` on each -- the `object` signal's slot receives it unchanged, the `int` signal's slot receives a wrapped-around value. `pyqtSignal(int)` maps the Python type name to Qt's underlying C++ `int` (platform-dependent, but 32-bit on every platform Desk runs on) for the real cross-boundary marshalling, the same way a Python `int` argument has no size limit but a C `int` always does -- PyQt accepts any Python `int` at the call site (no type error, since Python has no 32-bit `int` subtype to statically distinguish), then truncates/wraps silently at the signal-emission boundary. This is a different failure mode than the `_SAFE_PX`-motivated `OverflowError` already documented for direct Qt API calls (`drawLine`/`drawText`) elsewhere in this same widget's history -- those at least raise loudly; a signal's `int` argument type does not. Any custom Qt signal whose payload is a "just a number" Python value that isn't actually bounded to 32 bits (a timestamp, a byte offset, a hash, anything epoch- or file-size-shaped) needs `pyqtSignal(object)` instead (passes the real Python object through unboxed, no marshalling/truncation at all) -- never assume `pyqtSignal(int)` is a safe, no-op-converting default just because the value happens to be a Python `int` at the call site.

## A quoted (forward-reference-style) `dataclasses` field annotation containing anything other than a bare dotted name crashes `@dataclass` itself, but only when the class's own module was never registered in `sys.modules`

Found while adding two new fields to the Video Timeline widget's `Track` dataclass (TODO `73bf5ee`): writing them the same way an *existing* field already was (`entry: "recording_catalog.Entry"`, quoted) -- `thumbnail: "QImage | None" = None` -- made the whole module fail to import with `AttributeError: 'NoneType' object has no attribute '__dict__'`, raised from deep inside `dataclasses._process_class` (Python 3.13's `_is_type`, added to detect the `KW_ONLY` sentinel in a *string* annotation). Root cause, confirmed directly by reading `dataclasses.py`: for every field whose annotation is a string, `_process_class` asks `_is_type(...)` "is this literally `dataclasses.KW_ONLY`?" -- which first checks whether the string matches `_MODULE_IDENTIFIER_RE` (a bare `name` or `dotted.name` pattern, nothing else). A plain dotted name (`"recording_catalog.Entry"`) *matches* that regex, which then looks up `sys.modules.get(cls.__module__)` to resolve the module part -- and when that module isn't actually registered in `sys.modules` (this project's own widget loader, `desk.shell.python_widget._load_widget_module`, uses `importlib.util.spec_from_file_location` + `exec_module` *without* registering the result, specifically so a `kind: "python"` widget's hot-reload gets a fresh, independent module object each time), `sys.modules.get(...)` returns `None`, and the lookup's own `if module and ...` guard short-circuits cleanly -- no crash, just correctly "not a KW_ONLY marker." A string annotation that does **not** match that narrow dotted-name regex (`"QImage | None"`, anything with a `|`, brackets, or spaces) takes a different branch that was *not* written with an unregistered module in mind, and dereferences `sys.modules.get(cls.__module__).__dict__` unconditionally -- crashing the instant `cls.__module__` isn't registered. The pre-existing field survived by accident (it happened to match the lenient regex path), not because quoting was ever actually necessary there -- nothing in this module needs forward-reference string annotations at all (no real circular-import problem to solve), since every referenced name is already imported unconditionally at module load time. Fix: don't quote a dataclass field's type annotation unless an actual forward reference requires it; write `thumbnail: QImage | None = None` the same unquoted way `end_ms: int | None = None` already does. More generally: a `kind: "python"` widget module is never registered in `sys.modules` by this project's own loader, so *any* dataclass in one that quotes a field annotation is one `|`/`[...]` character away from this exact crash -- test a widget via the real unregistered-module load path (`importlib.util.spec_from_file_location` + `module_from_spec` + `exec_module`, no `sys.modules[name] = module` step), not just via a normal `import`, which would never reproduce this.

## Calling `QMediaPlayer.play()` purely to grab one `QVideoSink` frame from a real video file can segfault the whole process, not just hang

While adding a static first-frame thumbnail to the Video Timeline widget's bars (TODO `73bf5ee`): the obvious-looking approach -- construct a `QMediaPlayer`, attach a `QVideoSink`, `setSource()`, `play()` just long enough to get one real decoded frame, then `pause()` -- is not safe here, confirmed directly against two different real DeskRecorder recordings, outside any widget (a bare script, `QApplication` + `QMediaPlayer` + `QVideoSink`, nothing else). A small (~2 MB, several-minute) screen recording delivered **zero** frames to the sink after 6+ real seconds of `play()` with the event loop genuinely pumped (`player.position()` climbing in real time, `player.mediaStatus()` reporting a healthy `BufferedMedia`, no error signal) -- not hung, just never once reaching `videoFrameChanged`. A larger (~140 MB) screen recording, identical setup, **segfaulted the whole Python process** -- confirmed via the process dying with `Segmentation fault: 11` on this exact script, no Python traceback, no chance for any `try`/`except` here to help. Switching `QT_MEDIA_BACKEND` (`darwin` vs. the default) and switching between `play()`-then-`pause()` and `pause()`-then-`setPosition(0)` changed nothing in quick testing -- not a one-off fluke of a specific call shape. This is a different, worse failure mode than the already-documented `QMediaPlayer` close-hang (`QT_MEDIA_BACKEND=darwin` workaround, several `LEARNINGS.md` entries and widgets already guard against it): that one is a hang on *teardown* of a player that had already played successfully; this is a crash *during* ordinary playback of an ordinary file, with no decode-and-discard failure mode to even detect and avoid in code -- there is no signal that fires to say "this file is about to take the process down." Until a safe, in-process way to grab a single frame is found (or this is moved to a separate process so a crash there can't take the GUI down with it -- the leading candidate, see the matching `PARKINGLOT.md` item), don't call `.play()`/`.pause()` on a `QMediaPlayer` wired to a `QVideoSink` for a real file just to capture a thumbnail; `durationChanged` alone (no sink, no `play()`) is confirmed safe and is as far as any widget here should go.

## Opening ~30 `QMediaPlayer`s at once deadlocks the whole app inside AVFoundation (darwin backend)

Desk froze on load, with nothing in `desk.log` and no crash file, once Video Timeline's `default.desk` had about 40 recordings: the widget opened one `QMediaPlayer` per recording to read its duration. `sample <pid>` showed the main thread in `-[AVAsset metadata]` -> `-[NSCondition waitUntilDate:]` while the `com.apple.avplayeritem.figplaybackitem.accessor` queue waited on the main queue. Python's `faulthandler` showed only `app.exec()` (the stuck frames are native, so a Python-level watchdog cannot see it). No single file was at fault: every file probed fine alone and 24 at once was fine; ~32 at once hung, with `QT_MEDIA_BACKEND=darwin` set. Don't open more than a handful of players concurrently (Video Timeline caps at 4 and times a probe out after 8 s so a file that never reports can't hold a slot), and prefer not to probe at all: durations are cached in the file's `audio`/`video` metadata tag (`desk.media_metadata`, TODO c8a362c). To diagnose a similar silent freeze on macOS, run `sample <pid> 3` rather than relying on Python tracebacks.

## `QT_QPA_PLATFORM=offscreen` (this repo's own `tests/verify/` headless convention) can't stand in for real QtMultimedia verification -- a real file never even reached `LoadedMedia`

While investigating the Recordings widget's paused-frame/playback-reset bugs (TODO `67fb7cd`): before deciding whether `setSource()` immediately followed by `setPosition(0)` (no `play()`) could safely coax an initial video frame out of a `QMediaPlayer`/`QVideoSink` -- as a less risky alternative to the already-documented-unsafe `play()`-then-`pause()` flash (the entry above) -- tried to verify it directly with a bare script (`QApplication` + `QMediaPlayer` + `QVideoSink`, the same shape the entry above used), against a real DeskRecorder screen recording from this project, with `QT_QPA_PLATFORM=offscreen` set (this repo's own convention for every `tests/verify/` script) and `QT_MEDIA_BACKEND=darwin`. The player never advanced past `MediaStatus.LoadingMedia` in 10 pumped seconds -- not `LoadedMedia`, not an error, nothing -- so `mediaStatusChanged`-gated code never got a chance to run at all. The offscreen platform plugin is missing a real windowing/graphics surface that this backend's loading path apparently depends on even before any video widget is shown, so a headless probe like this can neither confirm nor rule out real playback behavior; it can only hang short of ever starting. Don't treat an inconclusive offscreen probe as a safety check for a QtMultimedia question, and don't bother writing one as a first attempt -- go straight to asking for (or scheduling) real, in-process, GUI-session verification (a `DeskProc`, or asking the user to exercise it live) instead. This is consistent with why `verify_recordings_widget.py` and friends only ever check listing/selection/signal-wiring logic, never real decoded frames or audio.

## A paintEvent that lazily triggers async background work (a subprocess, a network call, ...) can fire that work from *any* test that merely paints the widget -- not just the one testing that feature

While adding real screen/camera thumbnail capture to the Video Timeline widget via a separate-process frame grabber (TODO `dd10108`): `_paint_thumbnails` follows the same lazy "compute once, cache on the Track" pattern `_paint_waveform` already used (set a `_requested` flag, kick off the real work the first time a bar is painted wide enough) -- but unlike the waveform's synchronous, cheap CPU computation, triggering a real `QProcess` subprocess from inside `paintEvent` has consequences that outlive the one `check()` meant to exercise it. `tests/verify/verify_video_timeline_widget.py` paints the ruler in dozens of unrelated places (box-zoom, pan, tick-interval math, ...) using real-shaped `screen`/`camera` tracks (garbage-byte placeholder files, same as every other fixture in that script) -- every one of those incidental paints now also requested a real thumbnail capture, spawning a real child `python3` process against a file that isn't a real video. Confirmed directly: this produced `QProcess: Destroyed while process ... is still running` warnings and, worse, a later crash (`RuntimeError: wrapped C/C++ object of type _TimelineRuler has been deleted`) when one of those subprocesses' `finished` signal was eventually delivered (apparently via some other Qt call incidentally pumping the event queue, with no explicit `app.exec()`/`processEvents()` anywhere in the script) after the widget that had requested it was already closed. The fix: patch the triggering method out at the **class** level right after the module loads (`module.VideoTimelineWidget._start_thumbnail_job = lambda self, key, track: self._media_queue.release()`), covering every `module.build()` call in the file at once, rather than hunting down and fixing each incidental paint call site -- the real subprocess-spawning logic is exercised directly/synthetically instead (calling the "process finished" handler with pre-written fake output files). The general rule: before adding async side effects to a `paintEvent` (or any other method a test suite calls incidentally for unrelated reasons), grep that test file for how many places already call it, and patch the triggering method at the class level before relying on real-looking fixtures anywhere in the same script.
