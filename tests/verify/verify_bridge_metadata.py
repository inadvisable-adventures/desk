"""TODO c8a362c: desk.metadata Bridge routes (capability `metadata`) and the MCP tools."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "tests" / "verify"))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: E402,F401  (must precede QApplication)
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

import asyncio  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from desk import media_metadata  # noqa: E402
from desk.shell import current_context, desk_mcp_server  # noqa: E402
from desk.server.bridge_client import BRIDGE_CLIENT_TEMPLATE, render_bridge_client  # noqa: E402
from desk.server.runner import start_server  # noqa: E402
from desk.widgets import WidgetInfo  # noqa: E402

passed = failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


class FakeWindow:
    def __init__(self, capabilities, directory=None):
        self._caps = list(capabilities)
        self.current_desk = SimpleNamespace(directory=directory)

    def get_widget_info(self, widget_id):
        return WidgetInfo(id=widget_id, path=Path("."), kind="html", name=widget_id, entry="index.html",
                          capabilities=self._caps, default_size=None)


def request(handle, method, path, body=None, widget_id="w"):
    headers = {"X-Desk-Token": handle.issue_credential(widget_id, "inst-1"), "X-Desk-Widget-Id": widget_id,
               "X-Desk-Instance-Id": "inst-1", "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://{handle.host}:{handle.port}{path}", data=data, headers=headers, method=method)
    out = {}

    def run():
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                out["r"] = (r.status, json.loads(r.read().decode()))
        except urllib.error.HTTPError as e:
            out["r"] = (e.code, json.loads(e.read().decode()))

    t = threading.Thread(target=run, daemon=True)
    t.start()
    end = time.time() + 30
    while "r" not in out and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    return out["r"]


tmp = tempfile.mkdtemp()
wd = Path(tmp) / "widgets"
wd.mkdir()
desk_dir = Path(tmp).resolve() / "desk"
(desk_dir / ".desk_temp").mkdir(parents=True)
media = desk_dir / "clip.wav"
media.write_bytes(b"w" * 64)
handle = start_server(widgets_dir=wd)
handle.gui_bridge.attach(FakeWindow(["metadata"], desk_dir))
try:
    status, body = request(handle, "GET", "/api/bridge/metadata/get?path=" + str(media))
    check("get: no metadata yet -> exists false, path + filesize present", status == 200 and body["exists"] is False and body["path"] == str(media) and body["filesize"] == 64 and body["tags"] == {})
    status, body = request(handle, "POST", "/api/bridge/metadata/set", {"path": "clip.wav", "tags": {"audio": {"sample_rate": 16000}, "key-terms": ["x"], "anything": 5}})
    check("set: relative path resolves against the desk dir; returns full path and filesize", status == 200 and body["path"] == str(media) and body["filesize"] == 64 and body["tags"]["anything"] == 5)
    check("set: wrote the adjacent .deskmetadata", json.loads((desk_dir / "clip.wav.deskmetadata").read_text())["tags"]["key-terms"] == ["x"])
    status, body = request(handle, "GET", "/api/bridge/metadata/get?path=clip.wav&filesize=64")
    check("get with a matching filesize", status == 200 and body["exists"] and body["stale"] is False)
    status, body = request(handle, "GET", "/api/bridge/metadata/get?path=clip.wav&filesize=1")
    check("get with a wrong filesize -> 400", status == 400 and "changed" in body["detail"])
    status, body = request(handle, "POST", "/api/bridge/metadata/set", {"path": "clip.wav", "tags": {"anything": None}, "filesize": 1})
    check("set with a wrong filesize -> 400, nothing changed", status == 400 and media_metadata.get(media, desk_dir)["tags"]["anything"] == 5)
    status, body = request(handle, "POST", "/api/bridge/metadata/set", {"path": "clip.wav", "tags": {"anything": None}})
    check("set null deletes", status == 200 and "anything" not in body["tags"])
    status, body = request(handle, "GET", "/api/bridge/metadata/get?path=missing.wav")
    check("missing media file -> 400", status == 400 and "No such file" in body["detail"])
    status, body = request(handle, "POST", "/api/bridge/metadata/set", {"path": "clip.wav"})
    check("set without tags -> 422", status == 422)
    media.write_bytes(b"w" * 70)
    status, body = request(handle, "GET", "/api/bridge/metadata/get?path=clip.wav")
    check("changed file -> stale true over the API", status == 200 and body["stale"] is True and body["metadata_filesize"] == 64 and body["filesize"] == 70)
    handle.gui_bridge.attach(FakeWindow(["widgets"], desk_dir))
    status, body = request(handle, "GET", "/api/bridge/metadata/get?path=clip.wav", widget_id="other")
    check("without the metadata capability -> 403", status == 403 and "metadata" in body["detail"])
finally:
    handle.stop()

check("client exposes desk.metadata.get/set", "metadata: {" in BRIDGE_CLIENT_TEMPLATE and "/api/bridge/metadata/get" in BRIDGE_CLIENT_TEMPLATE and "/api/bridge/metadata/set" in BRIDGE_CLIENT_TEMPLATE)

# --- MCP tools (called through their handlers, against the real module) ---
previous = current_context.get_current_desk_directory()
current_context.set_current_desk_directory(desk_dir)
try:
    names = {t.name for t in desk_mcp_server._TOOLS}
    check("both tools are registered", {"desk_get_metadata", "desk_set_metadata"} <= names)
    res = asyncio.run(desk_mcp_server._set_metadata.handler({"path": "clip.wav", "tags": {"transcript": {"session": "s1"}}}))
    out = json.loads(res["content"][0]["text"])
    check("desk_set_metadata returns path, filesize, tags", out["path"] == str(media) and out["filesize"] == 70 and out["tags"] == {"transcript": {"session": "s1"}} and out["discarded_stale"] is True)
    res = asyncio.run(desk_mcp_server._get_metadata.handler({"path": str(media)}))
    out = json.loads(res["content"][0]["text"])
    check("desk_get_metadata reads it back", out["tags"]["transcript"]["session"] == "s1" and out["stale"] is False and out["filesize"] == 70)
    res = asyncio.run(desk_mcp_server._get_metadata.handler({"path": "nope.wav"}))
    check("desk_get_metadata error is_error", res.get("is_error") is True)
    res = asyncio.run(desk_mcp_server._set_metadata.handler({"path": "clip.wav", "tags": {"a": 1}, "filesize": 3}))
    check("desk_set_metadata filesize mismatch is_error", res.get("is_error") is True)
finally:
    current_context.set_current_desk_directory(previous)
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
