"""The Desk Bridge API's client library, injected into every ChromiumWidget
page (see desk.shell.chromium_widget and plans/desk-bridge-api.md).

Deliberately plain JavaScript, not TypeScript/a build step: this is
built-in, always-shipped Desk infrastructure every "html" widget gets
unconditionally, not a Desk user's own custom widget code -- the same
reasoning already applied to the Console/Editor widgets being native-Qt
rather than Chromium (see design-docs/architecture.md's Key Design
Decisions). CLAUDE.md's "always use TypeScript in strict mode" for browser
code is about code a Desk user writes for their own kind:"html" widget.
"""

import json

from desk.deprecations import DeprecationRegistry, format_error, get_registry

BRIDGE_CLIENT_TEMPLATE = """
(function () {
  const WIDGET_ID = "%(widget_id)s";
  const INSTANCE_ID = "%(instance_id)s";
  const TOKEN = "%(token)s";

  async function call(method, path, body) {
    const options = {
      method,
      headers: {
        "X-Desk-Token": TOKEN,
        "X-Desk-Widget-Id": WIDGET_ID,
        "X-Desk-Instance-Id": INSTANCE_ID,
      },
    };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    if (!response.ok) {
      const text = await response.text();
      const err = new Error(`Desk Bridge ${path} failed (${response.status}): ${text}`);
      // TODO e86a31b: a structured property, not just embedded in the
      // message string -- lets calling code branch on e.g. err.status
      // === 403 (a capability rejection) vs. err.status === 400 (a
      // genuine not-found) without regex/substring-matching free text.
      err.status = response.status;
      throw err;
    }
    return response.json();
  }

  let logWarned = false;
  function sendLog(name, entries) {
    try {
      fetch("/api/bridge/log/append", {
        method: "POST",
        keepalive: true,
        headers: {
          "X-Desk-Token": TOKEN,
          "X-Desk-Widget-Id": WIDGET_ID,
          "X-Desk-Instance-Id": INSTANCE_ID,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ name, entries }),
      }).then((response) => {
        if (!response.ok && !logWarned) {
          logWarned = true;
          console.warn(`desk.log.append dropped entries (${response.status})`);
        }
      }, () => {});
    } catch (e) {
      // fire-and-forget: never throws into the caller
    }
  }

  // events.onMessage (TODO 6f9c51b): a long-poll loop, started lazily by
  // the first onMessage call and left running for the page's lifetime --
  // there's no offMessage in this first cut, since the whole page (and
  // its in-flight fetch) is torn down when the widget closes, so there's
  // nothing to leak in the common case.
  const eventListeners = [];
  let polling = false;

  async function pollEvents() {
    if (polling) return;
    polling = true;
    while (eventListeners.length > 0) {
      let event = null;
      try {
        ({ event } = await call("GET", "/api/bridge/events/poll?timeout=25"));
      } catch (e) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        continue;
      }
      if (event) {
        for (const listener of eventListeners) {
          listener(event.name, event.payload, event.sender_instance_id);
        }
      }
    }
    polling = false;
  }

  window.desk = {
    workspace: {
      getState: () => call("GET", "/api/bridge/workspace/getState"),
    },
    state: {
      get: (key, typeHint) =>
        call(
          "GET",
          `/api/bridge/state/get?key=${encodeURIComponent(key)}` +
            (typeHint !== undefined ? `&type_hint=${encodeURIComponent(typeHint)}` : "")
        ),
      set: (key, value, edit, typeHint) =>
        call("POST", "/api/bridge/state/set", { key, value, edit: edit ?? null, type_hint: typeHint ?? null }),
      getHistory: (key, limit) =>
        call(
          "GET",
          `/api/bridge/state/getHistory?key=${encodeURIComponent(key)}` +
            (limit !== undefined ? `&limit=${limit}` : "")
        ),
    },
    fs: {
      readFile: (path) =>
        call("GET", `/api/bridge/fs/readFile?path=${encodeURIComponent(path)}`),
      writeFile: (path, contents) =>
        call("POST", "/api/bridge/fs/writeFile", { path, contents }),
    },
    documents: {
      open: (path) => call("POST", "/api/bridge/documents/open", { path }),
      read: (handle, range) =>
        call("POST", "/api/bridge/documents/read", { handle, ...(range || {}) }),
      close: (handle) => call("POST", "/api/bridge/documents/close", { handle }),
    },
    widgets: {
      list: () => call("GET", "/api/bridge/widgets/list"),
      open: (widgetId, opts) =>
        call("POST", "/api/bridge/widgets/open", { widget_id: widgetId, ...(opts || {}) }),
      close: (instanceId) =>
        call("POST", "/api/bridge/widgets/close", { instance_id: instanceId }),
    },
    // agents (TODO 507b8d5): requires the "launch_agent" capability. Places
    // a fresh Claude (Desk) session whose first turn carries `instructions`;
    // resolves to { instance_id }. opts: { x, y } (scene coords; default is
    // just right of the calling widget).
    agents: {
      launch: (instructions, opts) =>
        call("POST", "/api/bridge/agents/launch", { instructions, ...(opts || {}) }),
    },
    events: {
      subscribe: (names) => call("POST", "/api/bridge/events/subscribe", { names }),
      unsubscribe: (names) => call("POST", "/api/bridge/events/unsubscribe", { names }),
      publish: (name, payload) => call("POST", "/api/bridge/events/publish", { name, payload }),
      onMessage: (callback) => {
        eventListeners.push(callback);
        pollEvents();
      },
    },
    // log (TODO 1f74c27): fire-and-forget -- both calls return undefined
    // (no promise to manage) and never throw; a failed send is dropped
    // (one console.warn per page). `t` is optional epoch ms; omitted, Desk
    // stamps arrival time. Requires the "log" capability.
    log: {
      append: (name, entries) => sendLog(name, entries),
      line: (name, s) => sendLog(name, [{ s }]),
    },
    // recorder (TODO b9689cd): requires the "recorder" capability. Controls
    // DeskRecorder.app: feature is "transcribe", "screen", "camera" or
    // "audio" (a standalone, timestamped recording of one picked input
    // device, independent of transcribe's own mic use). start resolves to
    // that feature's status ({ state, detail, path, ... });
    // pass opts.wait (seconds) to wait for the outcome (a permission prompt
    // can take a while). Requires the app to be installed.
    recorder: {
      status: () => call("GET", "/api/bridge/recorder/status"),
      start: (feature, opts) => call("POST", "/api/bridge/recorder/start", { feature, ...(opts || {}) }),
      stop: (feature) => call("POST", "/api/bridge/recorder/stop", { feature }),
      sources: () => call("GET", "/api/bridge/recorder/sources"),
    },
    // transcripts (TODO b9689cd): requires the "transcripts" capability.
    // The shared transcript pool: list() -> { sessions: [{ session, size,
    // modified_ms }] }. read(session, opts) -> { segments, next_offset };
    // opts.collapsed gives the whole session with the latest version of
    // each segment; otherwise only records after opts.offset (pass back the
    // previous next_offset to tail; a segment seen again with the same seq
    // replaces the earlier one).
    transcripts: {
      list: () => call("GET", "/api/bridge/transcripts/list"),
      read: (session, opts) => {
        const o = opts || {};
        return call(
          "GET",
          "/api/bridge/transcripts/read?session=" + encodeURIComponent(session) +
            (o.offset ? "&offset=" + o.offset : "") + (o.collapsed ? "&collapsed=true" : ""),
        );
      },
    },
    // metadata (TODO c8a362c): requires the "metadata" capability. Tags stored in a
    // `<file>.deskmetadata` file for one media file (format: tempui-media-metadata.md).
    // get(path, opts) -> { path, filename, filesize, metadata_filesize, stale, exists,
    // metadata_file, tags }; set(path, tags, opts) merges `tags` (a null value deletes
    // that tag) and returns the same shape. `path` may be relative to the desk
    // directory; opts.filesize, if given, asserts the file's current size (a mismatch
    // is an error). Tag values are untyped.
    metadata: {
      get: (path, opts) =>
        call(
          "GET",
          "/api/bridge/metadata/get?path=" + encodeURIComponent(path) +
            (opts && opts.filesize != null ? "&filesize=" + opts.filesize : ""),
        ),
      set: (path, tags, opts) =>
        call("POST", "/api/bridge/metadata/set", {
          path, tags, ...(opts && opts.filesize != null ? { filesize: opts.filesize } : {}),
        }),
    },
    hmsvc: {
      list: () => call("GET", "/api/bridge/hmsvc/list"),
      logs: (name, limit) =>
        call("GET", "/api/bridge/hmsvc/logs?name=" + encodeURIComponent(name) + (limit ? "&limit=" + limit : "")),
      start: (name) => call("POST", "/api/bridge/hmsvc/start", { name }),
      stop: (name) => call("POST", "/api/bridge/hmsvc/stop", { name }),
      restart: (name) => call("POST", "/api/bridge/hmsvc/restart", { name }),
    },
    introspect: {
      snapshot: (targetInstanceId) =>
        call("POST", "/api/bridge/introspect/snapshot", { target_instance_id: targetInstanceId }),
    },
    filetypes: {
      get: () => call("GET", "/api/bridge/filetypes/get"),
      set: (entries) => call("POST", "/api/bridge/filetypes/set", { entries }),
    },
    editor: {
      openOrScrap: (path) => call("POST", "/api/bridge/editor/openOrScrap", { path }),
    },
    popups: {
      show: (title, message, buttons, defaultButton) =>
        call("POST", "/api/bridge/popups/show", { title, message, buttons, default: defaultButton }),
    },
    transforms: {
      run: (transformId, input, config) =>
        call("POST", "/api/bridge/transforms/run", { transform_id: transformId, input, config: config ?? null }),
    },
    installedJobs: {
      run: (name, configPath) =>
        call("POST", "/api/bridge/installedJobs/run", { name, config_path: configPath ?? null }),
    },
    self: {
      getManifest: () => call("GET", "/api/bridge/self/getManifest"),
      getLocalStorage: () => call("GET", "/api/bridge/self/getLocalStorage"),
      getOpenedFile: () => call("GET", "/api/bridge/self/getOpenedFile"),
      setLocalStorage: (data) => call("POST", "/api/bridge/self/setLocalStorage", { data }),
      setSubtitle: (text) => call("POST", "/api/bridge/self/setSubtitle", { text: text ?? null }),
    },
  };
%(deprecated_stubs)s
})();
"""


_TOMBSTONE_JS = """
  (function () {
    const id = %(id)s;
    const path = %(path)s;
    const parts = path.split(".");
    let target = window.desk;
    for (const part of parts.slice(0, -1)) {
      target[part] = target[part] || {};
      target = target[part];
    }
    // TODO df8138a: a tombstone -- nothing behind the old name except telling
    // Desk it was used (the Bridge credential says which instance) and
    // rejecting with the message the server returns.
    target[parts[parts.length - 1]] = async function () {
      let message = %(fallback)s;
      try {
        const reported = await call("POST", "/api/bridge/deprecations/report", { id, detail: path });
        message = reported.message;
      } catch (e) {
        // Reporting is best effort; the rejection below is the point.
      }
      const err = new Error(message);
      err.deprecated = id;
      throw err;
    };
  })();
"""


def deprecated_stubs_js(registry: DeprecationRegistry | None = None) -> str:
    """JS that replaces every registered deprecated Bridge name (surface
    `bridge_js`, `old` a dotted path under `window.desk`) with a tombstone."""
    reg = registry or get_registry()
    return "".join(
        _TOMBSTONE_JS
        % {"id": json.dumps(dep.id), "path": json.dumps(dep.old), "fallback": json.dumps(format_error(dep))}
        for dep in reg.by_surface("bridge_js")
    )


def render_bridge_client(widget_id: str, instance_id: str, token: str, registry: DeprecationRegistry | None = None) -> str:
    return BRIDGE_CLIENT_TEMPLATE % {
        "widget_id": widget_id,
        "instance_id": instance_id,
        "token": token,
        "deprecated_stubs": deprecated_stubs_js(registry),
    }


# Executed via QWebEnginePage.runJavaScript directly against a *target*
# widget's own page (desk.shell.window.DeskWindow.start_dom_snapshot,
# TODO 9767c1a's introspect capability) -- never injected as part of
# BRIDGE_CLIENT_TEMPLATE above, so it needs no %-escaping despite that
# template's own %-style formatting. Bounded (depth/child-count/text
# -length caps) so a pathological page can't produce an unbounded
# payload: max depth 12, max 50 children per node, attribute/text values
# truncated to 200 characters.
DOM_SNAPSHOT_JS = """
(function () {
  const MAX_DEPTH = 12;
  const MAX_CHILDREN = 50;
  const MAX_TEXT_LENGTH = 200;

  function truncate(text) {
    return text.length > MAX_TEXT_LENGTH ? text.slice(0, MAX_TEXT_LENGTH) + "\\u2026" : text;
  }

  function snapshot(node, depth) {
    if (depth > MAX_DEPTH) {
      return { truncated: true };
    }
    if (node.nodeType === Node.TEXT_NODE) {
      const text = node.textContent.trim();
      return text ? { text: truncate(text) } : null;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) {
      return null;
    }
    const attrs = {};
    for (const attr of node.attributes) {
      attrs[attr.name] = truncate(attr.value);
    }
    const children = [];
    for (const child of node.childNodes) {
      if (children.length >= MAX_CHILDREN) {
        break;
      }
      const childSnapshot = snapshot(child, depth + 1);
      if (childSnapshot) {
        children.push(childSnapshot);
      }
    }
    return { tag: node.tagName.toLowerCase(), attrs: attrs, children: children };
  }

  return snapshot(document.documentElement, 0);
})();
"""
