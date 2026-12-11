"""TODO d16c5eb: widgets persist project-relative paths, never absolute
ones for a file inside the project; old absolute values still restore."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, "src")

from desk.shell import current_context  # noqa: E402
from desk.persisted_path import persist_path, resolve_persisted_path  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402
import importlib.util  # noqa: E402

app = QApplication(sys.argv)
passed = failed = 0


def check(name, condition):
    global passed, failed
    passed, failed = (passed + 1, failed) if condition else (passed, failed + 1)
    print(f"{'PASS' if condition else 'FAIL'}: {name}")


def load(widget):
    spec = importlib.util.spec_from_file_location(f"w_{widget}", f"widgets/{widget}/widget.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside_tmp:
    project = Path(tmp).resolve()
    (project / "docs").mkdir()
    inside = project / "docs" / "a.md"
    inside.write_text("# hi\n")
    outside = Path(outside_tmp).resolve() / "b.md"
    outside.write_text("# out\n")
    current_context.set_current_desk_directory(project)

    check("inside path stored relative", persist_path(inside) == "docs/a.md")
    check("outside path stays absolute", persist_path(outside) == str(outside))
    check("None/empty -> None", persist_path(None) is None and persist_path("") is None)
    check("relative value resolves against project", resolve_persisted_path("docs/a.md") == inside)
    check("old absolute value still resolves", resolve_persisted_path(str(inside)) == inside)
    check("outside absolute resolves", resolve_persisted_path(str(outside)) == outside)
    check("missing file -> None", resolve_persisted_path("docs/nope.md") is None)

    for name in ("markdown", "editor", "git_diff"):
        mod = load(name)
        w = mod.build()
        w.set_widget_local_storage({"path": str(inside)})  # legacy absolute value
        saved = w.get_widget_local_storage()
        check(f"{name}: legacy absolute restores and re-saves relative", saved == {"path": "docs/a.md"})
        w2 = mod.build()
        w2.set_widget_local_storage(saved)
        check(f"{name}: relative round-trips", w2.get_widget_local_storage() == saved)
        w3 = mod.build()
        w3.set_widget_local_storage({"path": str(outside)})
        check(f"{name}: outside path kept absolute", w3.get_widget_local_storage() == {"path": str(outside)})

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
