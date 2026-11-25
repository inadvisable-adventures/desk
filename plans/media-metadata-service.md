# Generic media metadata service (TODO c8a362c) -- COMPLETED

## Summary
A per-media-file JSON sidecar, `<media filename>.deskmetadata`, generalising the ad-hoc
`<path>.frame0_ms` sidecars and Video Timeline's per-load duration probing.

File format (top level, exactly three properties):
```json
{ "filename": "screen-1.mp4", "filesize": 123456, "tags": { "video": {...}, "recording": {"frame0_ms": 1} } }
```
`filesize` is the media file's size when the metadata was written; a later mismatch means the tags
describe different content (`stale`). No hashing.

Location: adjacent to the media file when a write there works (any `OSError`, including read-only
media and no space, falls back); otherwise `<desk>/.desk_temp/metadata/<sha256(abs parent dir)[:16]>/<filename>.deskmetadata`.
Reads look adjacent first, then the fallback. A successful adjacent write removes a stale fallback copy.

## API (all untyped about tag values)
- Python: `desk.media_metadata.get(path, desk_dir=None, filesize=None)` and
  `set_tags(path, tags, desk_dir=None, filesize=None)`. Both return
  `{path, filename, filesize, metadata_filesize, stale, exists, metadata_file, tags}`.
  `path` is absolute (relative paths resolve against the desk dir), `filesize` is the media file's
  current size. Passing `filesize` asserts what the caller believes it is; a mismatch raises
  `MetadataError`. `set_tags` merges tag keys (value `null` deletes a key); if the stored metadata is
  stale its old tags are dropped first (`discarded_stale: true` in the result).
- Bridge: `GET /api/bridge/metadata/get?path=&filesize=`, `POST /api/bridge/metadata/set {path, tags, filesize?}`,
  capability `metadata`; JS `desk.metadata.get(path, opts)` / `desk.metadata.set(path, tags, opts)`.
- MCP: `desk_get_metadata`, `desk_set_metadata`.

## Migrations
- DeskRecorder (`recorder_app/features.py`): the first-frame/sample time was written to `.frame0_ms` at the
  first frame. Now written as tag `recording: {frame0_ms}` at the first frame (survives a crash, flagged
  stale) and again when the file is finalised with the final size plus a `video`/`audio` format tag.
  Readers (`video_timeline.effective_start_ms`, `audio_repair`, `compositor`) read the tag
  (stale accepted for `frame0_ms`) and fall back to the legacy `.frame0_ms` file for old recordings.
- Video Timeline: a fresh `video`/`audio` tag with `duration_ms` skips the `QMediaPlayer` probe; a
  probed duration is written back as a tag.

## Docs
New `tempui-media-metadata.md` (format + standard tags), linked from the changelog entry and
`tempui-custom-widgets.md`; Python guidance in `python-widget-conventions.md`.

## Verification
`tests/verify/verify_media_metadata.py` (module), `verify_bridge_metadata.py` (routes + client),
`verify_mcp_metadata.py` (tools), `verify_tempui_metadata_doc.py`; update video timeline/audio repair/recorder pipeline scripts.

## As built
Also fixed in the same change: Video Timeline opened one QMediaPlayer per recording at once, which deadlocked Desk on load (LEARNINGS.md); probes are now capped at 4 and cached as tags. `audio_repair` re-writes the `audio` tag after a header repair, since the size does not change. The composite_recording job reads the adjacent `.deskmetadata` directly (it cannot import `desk`).

## Not verified
A real DeskRecorder audio/screen/camera recording producing the tags (the pipeline test covers audio only when a microphone is available); existing recordings gain `.deskmetadata` files next to them the first time Video Timeline probes them.
