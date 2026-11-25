"""TODO c8a362c: desk.media_metadata -- the `<file>.deskmetadata` sidecar service."""
import json
import os
import stat
import sys
import tempfile
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from desk import media_metadata as mm  # noqa: E402

passed = failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except mm.MetadataError as e:
        return str(e)
    return None


with tempfile.TemporaryDirectory() as d:
    root = Path(d).resolve()
    desk = root / "desk"
    (desk / ".desk_temp").mkdir(parents=True)
    media_dir = root / "media"
    media_dir.mkdir()
    f = media_dir / "a.wav"
    f.write_bytes(b"x" * 100)

    r = mm.get(f, desk)
    check("no metadata: exists false, empty tags, full path and filesize", r["exists"] is False and r["tags"] == {} and r["path"] == str(f) and r["filesize"] == 100 and r["stale"] is False)

    r = mm.set_tags(f, {"audio": {"sample_rate": 48000}, "key-terms": ["a", "b"], "note": "", "n": 3, "o": {}}, desk)
    adjacent = media_dir / "a.wav.deskmetadata"
    check("set writes the adjacent file", adjacent.is_file() and r["metadata_file"] == str(adjacent))
    on_disk = json.loads(adjacent.read_text())
    check("file has exactly filename, filesize, tags", set(on_disk) == {"filename", "filesize", "tags"} and on_disk["filename"] == "a.wav" and on_disk["filesize"] == 100)
    check("untyped values stored as given", on_disk["tags"] == {"audio": {"sample_rate": 48000}, "key-terms": ["a", "b"], "note": "", "n": 3, "o": {}})
    check("set returns path, filesize and tags", r["path"] == str(f) and r["filesize"] == 100 and r["tags"]["n"] == 3 and r["stale"] is False)

    r = mm.set_tags(f, {"n": 4, "note": None}, desk)
    check("set merges, null deletes", r["tags"]["n"] == 4 and "note" not in r["tags"] and r["tags"]["audio"] == {"sample_rate": 48000})

    check("get_tag fresh", mm.get_tag(f, "n", desk) == 4 and mm.get_tag(f, "nope", desk) is None)
    check("relative path resolves against the desk dir", mm.get(Path(os.path.relpath(f, desk)), desk)["path"] == str(f))

    # staleness
    f.write_bytes(b"y" * 150)
    r = mm.get(f, desk)
    check("size change -> stale, tags still visible", r["stale"] is True and r["metadata_filesize"] == 100 and r["filesize"] == 150 and r["tags"]["n"] == 4)
    check("get_tag hides stale unless allowed", mm.get_tag(f, "n", desk) is None and mm.get_tag(f, "n", desk, allow_stale=True) == 4)
    r = mm.set_tags(f, {"fresh": 1}, desk)
    check("set on stale metadata drops the old tags", r["discarded_stale"] is True and r["tags"] == {"fresh": 1} and r["stale"] is False)
    check("a normal set does not report discarding", mm.set_tags(f, {"x": 1}, desk)["discarded_stale"] is False)

    # expected-filesize assertion
    check("expected filesize mismatch is an error", raises(mm.get, f, desk, 1) is not None and raises(mm.set_tags, f, {"z": 1}, desk, 1) is not None)
    check("expected filesize match is fine", raises(mm.get, f, desk, 150) is None)

    # errors
    check("missing media file", "No such file" in (raises(mm.get, media_dir / "nope.wav", desk) or ""))
    check("tags must be an object", raises(mm.set_tags, f, ["a"], desk) is not None)
    check("empty tag name rejected", raises(mm.set_tags, f, {"": 1}, desk) is not None)
    check("get_tag on a missing file is None, no raise", mm.get_tag(media_dir / "nope.wav", "x", desk) is None)
    adjacent.write_text("not json")
    check("a corrupt metadata file reads as absent", mm.get(f, desk)["exists"] is False)

    # fallback location: a read-only directory
    ro = root / "ro"
    ro.mkdir()
    g = ro / "b.mp4"
    g.write_bytes(b"z" * 10)
    os.chmod(ro, stat.S_IRUSR | stat.S_IXUSR)
    try:
        if os.access(ro, os.W_OK):
            print("SKIP: running as a user that can write to read-only dirs")
        else:
            r = mm.set_tags(g, {"video": {"duration_ms": 5}}, desk)
            expected = mm.fallback_path(g, desk)
            check("read-only dir -> fallback under .desk_temp/metadata/<hash>/", r["metadata_file"] == str(expected) and expected.is_file()
                  and expected.parent.parent == desk / ".desk_temp" / "metadata" and expected.name == "b.mp4.deskmetadata")
            check("nothing written next to a read-only file", not (ro / "b.mp4.deskmetadata").exists())
            check("fallback is read back", mm.get(g, desk)["tags"] == {"video": {"duration_ms": 5}} and mm.get(g, desk)["metadata_file"] == str(expected))
            check("fallback without a desk dir is a clear error", "no Desk directory" in (raises(mm.set_tags, g, {"a": 1}, None) or ""))

            # TODO dd10108: store_thumbnail falls back the same way
            thumb_name = "b.mp4.first.thumb.png"
            thumb_stored = mm.store_thumbnail(g, thumb_name, b"PNGDATA", desk)
            check(
                "store_thumbnail falls back to the same per-parent-dir directory as the metadata sidecar",
                thumb_stored == expected.parent / thumb_name and thumb_stored.is_file(),
            )
            check("nothing written next to a read-only file for the thumbnail either", not (ro / thumb_name).exists())
            check("thumbnail_path resolves the fallback copy", mm.thumbnail_path(g, thumb_name, desk) == thumb_stored)
    finally:
        os.chmod(ro, stat.S_IRWXU)

    h1, h2 = root / "p1" / "same.wav", root / "p2" / "same.wav"
    check("fallback dir hash depends on the directory, not just the filename", mm.fallback_path(h1, desk).parent != mm.fallback_path(h2, desk).parent and mm.fallback_path(h1, desk).name == mm.fallback_path(h2, desk).name)

    # TODO dd10108: store_thumbnail/thumbnail_path -- colocated with the
    # media's own metadata sidecar (desk_widgets/video_timeline/widget.py's
    # own screen/camera thumbnail cache).
    thumb_media = media_dir / "a.wav"
    thumb_filename = "a.wav.first.thumb.png"
    thumb_path = mm.store_thumbnail(thumb_media, thumb_filename, b"\x89PNG-fake-bytes")
    check("store_thumbnail writes adjacent to the media file", thumb_path == thumb_media.with_name(thumb_filename) and thumb_path.read_bytes() == b"\x89PNG-fake-bytes")
    check("thumbnail_path resolves an adjacent thumbnail", mm.thumbnail_path(thumb_media, thumb_filename) == thumb_path)
    check("a never-written thumbnail name resolves to None", mm.thumbnail_path(thumb_media, "nope.first.thumb.png") is None)
    check("overwriting an existing thumbnail replaces its bytes", mm.store_thumbnail(thumb_media, thumb_filename, b"new-bytes") == thumb_path and thumb_path.read_bytes() == b"new-bytes")

    # adjacent write later succeeds -> the fallback copy goes away
    stale_fb = mm.fallback_path(f, desk)
    stale_fb.parent.mkdir(parents=True, exist_ok=True)
    stale_fb.write_text(json.dumps({"filename": "a.wav", "filesize": 150, "tags": {"old": 1}}))
    r = mm.set_tags(f, {"new": 1}, desk)
    check("a successful adjacent write removes a lingering fallback copy", not stale_fb.exists() and r["metadata_file"] == str(adjacent))

    # frame0 helper
    k = media_dir / "rec.wav"
    k.write_bytes(b"1234")
    check("recording_frame0_ms: none yet", mm.recording_frame0_ms(k, desk) is None)
    Path(f"{k}.frame0_ms").write_text("1700000000000")
    check("recording_frame0_ms: legacy sidecar", mm.recording_frame0_ms(k, desk) == 1700000000000)
    mm.set_tags(k, {"recording": {"frame0_ms": 1700000000123}}, desk)
    k.write_bytes(b"12345678")
    check("recording_frame0_ms: tag wins and survives staleness", mm.recording_frame0_ms(k, desk) == 1700000000123)

    # concurrent writers don't lose tags
    m = media_dir / "c.bin"
    m.write_bytes(b"c")
    threads = [threading.Thread(target=mm.set_tags, args=(m, {f"t{i}": i}, desk)) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    check("20 concurrent set_tags all land", len(mm.get(m, desk)["tags"]) == 20)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
