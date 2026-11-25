"""TODO c8a362c: the media-metadata doc is shipped, linked, and matches the real API."""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: E402,F401
from desk import media_metadata, temp_ui  # noqa: E402
import desk.shell.desk_mcp_server as mcp  # noqa: E402

passed = failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


check("the changelog tag exists", any("Media metadata service" in t for t in temp_ui.CURRENT_TAGS))
check("the doc is shipped as a split doc", "tempui-media-metadata.md" in temp_ui.SPLIT_DOC_CONTENT)
doc = (REPO / "src/desk/tempui_content/tempui-media-metadata.md").read_text()
custom = (REPO / "src/desk/tempui_content/tempui-custom-widgets.md").read_text()
check("custom-widgets doc summarises desk.metadata and links the doc", "desk.metadata.get" in custom and "tempui-media-metadata.md" in custom)
entry = json.loads(next((REPO / "src/desk/tempui_content").glob("*media-metadata-service*.json")).read_text())[0]
check("changelog entry links the doc", "tempui-media-metadata.md" in entry["description"])
check("python conventions point at the service", "desk.media_metadata" in (REPO / "python-widget-conventions.md").read_text())
for name in ("desk_get_metadata", "desk_set_metadata"):
    check(f"MCP tool {name} registered and documented", any(getattr(t, "name", None) == name for t in mcp._TOOLS) and name in doc)
for key in ("filename", "filesize", "tags", "metadata_filesize", "stale", "exists", "metadata_file", "discarded_stale"):
    check(f"doc names `{key}`", f"`{key}`" in doc)
for tag in ("audio", "video", "image", "recording", "transcript", "key-terms"):
    check(f"doc lists the standard tag `{tag}`", f"`{tag}`" in doc)
check("doc names the suffix and the fallback location", media_metadata.SUFFIX in doc and ".desk_temp/metadata/" in doc)
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
