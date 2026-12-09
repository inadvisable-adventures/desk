# Media metadata (`<file>.deskmetadata`)

See `desk-temporary-ui.md` (in this same directory) for this directory's own overview and its current set of
tags. This is not a tempui-DSL file type: it is a small service for attaching **tags** (what kind of media this
is, how long, what was said in it, key terms...) to any media file, shared by every widget, Python module and
agent in Desk so they stop keeping their own sidecars and re-probing the same files.

## The file

Each media file may have one metadata file named after it, with `.deskmetadata` added: `clip.wav` →
`clip.wav.deskmetadata`. It is JSON with exactly three top-level properties:

```json
{
  "filename": "clip.wav",
  "filesize": 1048576,
  "tags": {
    "audio": { "format": "wav", "sample_rate": 48000, "channels": 1, "sample_width": 2, "duration_ms": 5400 },
    "recording": { "frame0_ms": 1795480848817 },
    "key-terms": ["todo widget", "demo"]
  }
}
```

- `filename` -- the media file's name (no directory).
- `filesize` -- the media file's size in bytes **when the metadata was written**. This is the staleness check
  (there is no hash): if the file's size now differs, the tags describe different content and the API reports
  `stale: true`.
- `tags` -- `Record<string, "" | number | [] | {}>` by convention: a tag name mapped to a flag (`""`), a number,
  a list or an object holding the details. Names are lower-case, hyphenated.

**Where it lives.** Next to the media file whenever that works. If the directory is read-only, out of space or
otherwise not writable, it goes to `.desk_temp/metadata/<hash of the file's absolute directory>/<filename>.deskmetadata`
in the current Desk directory instead. Reads look next to the file first, then there. You never need to know
which: use the API and it returns `metadata_file`. Writes are atomic (temp file, then rename). Media in the project tree
keeps its metadata beside it even if the media file itself is git-ignored; the sidecar is meant to be committed
with the project.

## Using it

**Python code (including `python` widgets): use `desk.media_metadata` rather than inventing a sidecar.**

```python
from desk import media_metadata
info = media_metadata.get("recordings/clip.wav")          # relative paths resolve against the desk directory
info = media_metadata.set_tags("recordings/clip.wav", {"audio": {"duration_ms": 5400}})
media_metadata.get_tag(path, "audio")                      # just a value (None if absent or stale)
```

**html widgets** declare the capability `metadata`: `desk.metadata.get(path, { filesize })` and
`desk.metadata.set(path, tags, { filesize })`.

**Agents** use the MCP tools `desk_get_metadata` and `desk_set_metadata`.

All three take the file `path` (absolute, or relative to the Desk directory) and return the same object:

```json
{ "path": "/abs/clip.wav", "filename": "clip.wav", "filesize": 1048576,
  "metadata_filesize": 1048576, "stale": false, "exists": true,
  "metadata_file": "/abs/clip.wav.deskmetadata", "tags": { } }
```

`path` is the full absolute path and `filesize` is the media file's size **now**; `metadata_filesize` is the size
stored in the metadata (`stale` is whether they differ). `exists` is `false`, with empty `tags`, when nothing was
ever written. `set` has an extra `discarded_stale`. Rules:

- **Set merges.** The tags you pass replace those names only; a `null` value deletes that tag. The stored
  `filesize` becomes the file's current size.
- **Stale tags are dropped on set.** If the stored metadata is stale, its old tags are discarded before your
  merge (the result says `discarded_stale: true`); they described the previous contents. A read still returns
  stale tags (flagged) so a caller who knows better may use them.
- **Optional `filesize` on get and set** asserts the size you last saw. If the file is a different size now the
  call fails ("it changed; re-read it") instead of silently attaching tags to different content. Pass it when you
  computed the tags from a read of the file.
- **Values are not type-checked.** Any JSON value under any non-empty string name is stored. The shapes below are
  the Desk standard, a convention to follow so that other widgets can read what you wrote; the API will not
  reject a deviation.
- A missing media file is an error. A corrupt metadata file reads as absent.

Other processes may write the same file; the last write wins (writes within Desk are serialised). Keep tags small:
this is for descriptions and derived facts, not for the data itself (a long transcript is a pool/file; the tag
points to it).

## Desk-standard tags

Format tags (written when Desk or you first learn the file's format; every `duration_ms` is the media duration):

| tag | value |
| --- | --- |
| `audio` | `{ "format": "wav", "sample_rate": 48000, "channels": 1, "sample_width": 2, "duration_ms": 5400 }`. For compressed audio, `format` is the codec (`"mp3"`, `"aac"`...) and `sample_width` may be omitted. |
| `video` | `{ "container": "mp4", "video_codec": "h264", "audio_codec": "aac" or null, "duration_ms": 90000 }`; add `"width"`/`"height"`/`"fps"` when known. |
| `image` | `{ "format": "png", "width": 1280, "height": 720 }` |

Content tags (optional; add them as an agent or widget derives them):

| tag | value |
| --- | --- |
| `recording` | `{ "frame0_ms": <epoch ms> }` -- when DeskRecorder's first real frame/sample arrived (the exact start time, same clock as `desk.log`). Written by DeskRecorder for every screen/camera/audio recording; it stays true when the file is later rewritten, so readers accept it even when `stale`. Replaces the old `<file>.frame0_ms` file (still read for recordings that predate this). |
| `transcript` | `{ "session": "<transcript pool session id>" }` and/or `{ "text": "..." }` for a short one: what was said in the file. |
| `key-terms` | `["term", ...]` -- words or phrases that characterise the content. |
| `summary` | `"one or two sentences"` as a string value. |

Other tag names are fine -- name them clearly (`"my-widget-thumbnail-seconds"`), keep the value small, and if
others should rely on a tag, tell the Desk maintainers so it can be added to this table (this
doc is `tempui-media-metadata.md`).

## Related

- `tempui-custom-widgets.md` -- the Bridge API list, where `desk.metadata.*` is summarised.
- DeskRecorder (`desk.recorder.*`) writes `recording`, `audio` and `video` tags for everything it records, and
  Video Timeline caches durations there, so a known recording is not probed again.
