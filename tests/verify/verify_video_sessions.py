"""desk.video_sessions: named, shared, project-level time ranges for
the Video Timeline widget (TODO 9a5c105). Plain filesystem/JSON logic,
no Qt needed."""
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from desk import video_sessions  # noqa: E402

passed = failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


with tempfile.TemporaryDirectory() as tmp:
    desk_dir = Path(tmp)

    # --- no file yet ---
    check("no sessions file yet loads as an empty list, not an exception", video_sessions.load_sessions(desk_dir) == [])

    # --- ids are unique and sortable-looking ---
    id1, id2 = video_sessions.new_session_id(), video_sessions.new_session_id()
    check("two ids generated back-to-back are different", id1 != id2)
    check("an id starts with the sess- prefix", id1.startswith("sess-"))

    # --- save and reload round-trips ---
    s1 = video_sessions.Session(id=id1, name="Morning standup", start_ms=1_000, end_ms=5_000)
    s2 = video_sessions.Session(id=id2, name="Afternoon demo", start_ms=10_000, end_ms=20_000)
    video_sessions.save_sessions(desk_dir, [s1, s2])
    reloaded = video_sessions.load_sessions(desk_dir)
    check("both sessions round-trip", reloaded == [s1, s2])

    # --- the file is real JSON at the expected path, atomically written (no leftover .tmp) ---
    path = video_sessions.sessions_path(desk_dir)
    check("the sessions file exists at the documented path", path.is_file())
    check("no leftover .tmp file after a save", not path.with_name(path.name + ".tmp").exists())

    # --- updating (overwriting) persists ---
    renamed = video_sessions.Session(id=id1, name="Morning standup (renamed)", start_ms=1_000, end_ms=6_000)
    video_sessions.save_sessions(desk_dir, [renamed, s2])
    check("a resaved session reflects the update", video_sessions.load_sessions(desk_dir) == [renamed, s2])

    # --- deleting (saving a shorter list) persists ---
    video_sessions.save_sessions(desk_dir, [s2])
    check("a removed session is gone after resaving without it", video_sessions.load_sessions(desk_dir) == [s2])

    # --- malformed file degrades gracefully ---
    path.write_text("not valid json at all {{{")
    check("a malformed file loads as an empty list, not an exception", video_sessions.load_sessions(desk_dir) == [])

    # --- one bad entry among good ones is skipped, not fatal ---
    path.write_text(
        '{"sessions": [{"id": "sess-1", "name": "ok", "start_ms": 1, "end_ms": 2}, {"id": "sess-2", "name": "bad"}]}'
    )
    partial = video_sessions.load_sessions(desk_dir)
    check("a bad entry is skipped while a good one survives", len(partial) == 1 and partial[0].id == "sess-1")

    # --- a file that isn't even a JSON object degrades too ---
    path.write_text("[1, 2, 3]")
    check("a JSON file that isn't an object loads as an empty list", video_sessions.load_sessions(desk_dir) == [])

print()
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
