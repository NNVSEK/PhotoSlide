"""Background music from your own library (optional; off by default).

Tracks come from uploads (admin console → Music) or from share sources whose contents are "Music".
Formats every browser/TV plays (MP3, M4A/AAC, WAV) are served as-is; others (FLAC, OGG, OPUS, WMA, AIFF...)
are converted once to AAC (.m4a) with ffmpeg (bundled via imageio-ffmpeg). Tags and cover art via mutagen.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import db
from .config import CACHE_DIR, DATA_DIR

MUSIC_DIR = DATA_DIR / "music"
CONV_DIR = CACHE_DIR / "music"
COVER_DIR = CACHE_DIR / "covers"
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff", ".alac"}
PLAYABLE = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav"}
MAX_MB = 200
_NO_WINDOW = 0x08000000 if sys.platform.startswith("win") else 0

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256     TEXT NOT NULL,
    source_id  INTEGER,                 -- NULL = uploaded
    path       TEXT NOT NULL,           -- library-relative (uploads/import) or path on the share (live)
    storage    TEXT NOT NULL,           -- 'library' | 'live'
    orig_name  TEXT,
    folder     TEXT,                    -- album/folder it was uploaded from
    title      TEXT, artist TEXT, album TEXT,
    duration   REAL,
    file_size  INTEGER, file_mtime REAL,
    has_cover  INTEGER NOT NULL DEFAULT 0,
    added_at   REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tracks_src_path ON tracks(source_id, path);
CREATE INDEX IF NOT EXISTS idx_tracks_sha ON tracks(sha256);
CREATE TABLE IF NOT EXISTS playlists (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist_tracks (
    playlist_id INTEGER NOT NULL,
    track_id    INTEGER NOT NULL,
    pos         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (playlist_id, track_id)
);
"""


def init():
    for d in (MUSIC_DIR, CONV_DIR, COVER_DIR):
        d.mkdir(parents=True, exist_ok=True)
    with db.tx() as c:
        c.executescript(SCHEMA)


class NotAudio(Exception):
    pass


def is_audio_name(name):
    return Path(name or "").suffix.lower() in AUDIO_EXTS


def _safe(name):
    name = os.path.basename((name or "").replace("\\", "/"))
    return (re.sub(r"[^A-Za-z0-9._ ()&'-]", "_", name).strip(" .") or "track")[:120]


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        import shutil
        return shutil.which("ffmpeg")


def _tags(path: Path):
    """(title, artist, album, duration, cover_bytes)"""
    try:
        import mutagen
        f = mutagen.File(str(path))
    except Exception:
        f = None
    if f is None:
        raise NotAudio("not a readable audio file")
    dur = float(getattr(f.info, "length", 0) or 0)
    t = {"title": None, "artist": None, "album": None}
    cover = None
    tags = f.tags or {}
    try:
        keys = {"title": ("TIT2", "\xa9nam", "title", "Title"), "artist": ("TPE1", "\xa9ART", "artist", "Author"),
                "album": ("TALB", "\xa9alb", "album", "WM/AlbumTitle")}
        present = {str(k).lower(): k for k in tags.keys()}  # Vorbis/FLAC tags are list-like: test keys, not membership
        for k, cands in keys.items():
            for c in cands:
                if c.lower() in present:
                    v = tags[present[c.lower()]]
                    v = v.text[0] if hasattr(v, "text") else (v[0] if isinstance(v, list) else v)
                    t[k] = str(v)[:200]
                    break
        for k in list(tags.keys()):
            if str(k).startswith("APIC"):
                cover = tags[k].data
                break
        if cover is None and "covr" in present:
            cover = bytes(tags["covr"][0])
        if cover is None and hasattr(f, "pictures") and f.pictures:
            cover = f.pictures[0].data
    except Exception:
        pass
    return t["title"], t["artist"], t["album"], dur, cover


def _convert(src: Path, sha: str) -> Path:
    out = CONV_DIR / f"{sha}.m4a"
    if out.exists():
        return out
    exe = ffmpeg_exe()
    if not exe:
        raise NotAudio("ffmpeg is not available to convert this format")
    tmp = out.with_suffix(".tmp.m4a")
    p = subprocess.run([exe, "-y", "-v", "error", "-i", str(src), "-vn", "-c:a", "aac", "-b:a", "192k", str(tmp)],
                       capture_output=True, text=True, timeout=600, creationflags=_NO_WINDOW)
    if p.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise NotAudio("conversion failed: " + (p.stderr or "")[-200:])
    os.replace(tmp, out)
    return out


def _ingest(src_path: Path, sha: str):
    title, artist, album, dur, cover = _tags(src_path)
    if Path(src_path).suffix.lower() not in PLAYABLE:
        _convert(src_path, sha)
    has_cover = 0
    if cover:
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(cover)).convert("RGB")
            im.thumbnail((500, 500))
            im.save(COVER_DIR / f"{sha}.jpg", "JPEG", quality=85)
            has_cover = 1
        except Exception:
            pass
    return title, artist, album, dur, has_cover


def store_upload(data: bytes, name: str, folder: str = ""):
    if not is_audio_name(name):
        raise NotAudio("unsupported audio type")
    sha = hashlib.sha256(data).hexdigest()
    ex = db.query_one("SELECT * FROM tracks WHERE sha256=? AND source_id IS NULL", (sha,))
    if ex:
        return ex, False
    rel = f"uploads/{sha[:12]}_{_safe(name)}"
    dest = MUSIC_DIR / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    try:
        title, artist, album, dur, cover = _ingest(dest, sha)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    now = time.time()
    with db.tx() as c:
        tid = c.execute("""INSERT INTO tracks(sha256, source_id, path, storage, orig_name, folder, title, artist, album,
                           duration, file_size, file_mtime, has_cover, added_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (sha, None, rel, "library", _safe(name), folder or "Music", title or Path(name).stem, artist,
                         album, dur, len(data), now, cover, now)).lastrowid
    return db.query_one("SELECT * FROM tracks WHERE id=?", (tid,)), True


def store_from_source(src: dict, rel: str, data: bytes, size: int, mtime: float):
    sha = hashlib.sha256(data).hexdigest()
    if src["mode"] == "import":
        stored = MUSIC_DIR / "sources" / str(src["id"]) / "/".join(_safe(p) for p in re.split(r"[\\/]+", rel) if p)
        stored.parent.mkdir(parents=True, exist_ok=True)
        stored.write_bytes(data)
        local = stored
    else:
        local = CONV_DIR / f"{sha}.src{Path(rel).suffix.lower()}"
        local.write_bytes(data)  # temporary copy for tags/conversion
    try:
        title, artist, album, dur, cover = _ingest(local, sha)
    finally:
        if src["mode"] != "import":
            local.unlink(missing_ok=True)
    folder = os.path.dirname(rel.replace("\\", "/")) or src["name"]
    now = time.time()
    with db.tx() as c:
        c.execute("""INSERT INTO tracks(sha256, source_id, path, storage, orig_name, folder, title, artist, album,
                     duration, file_size, file_mtime, has_cover, added_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(source_id, path) DO UPDATE SET sha256=excluded.sha256, title=excluded.title,
                     artist=excluded.artist, album=excluded.album, duration=excluded.duration,
                     file_size=excluded.file_size, file_mtime=excluded.file_mtime, has_cover=excluded.has_cover""",
                  (sha, src["id"], rel, "library" if src["mode"] == "import" else "live", _safe(rel), folder,
                   title or Path(rel).stem, artist, album, dur, size, mtime, cover, now))


def file_for(track: dict):
    """(path, media_type) the browser should get; may fetch/convert a live-share track on demand."""
    sha = track["sha256"]
    conv = CONV_DIR / f"{sha}.m4a"
    if conv.exists():
        return conv, "audio/mp4"
    ext = Path(track["path"]).suffix.lower()
    if track["storage"] == "library":
        local = MUSIC_DIR / track["path"] if track["source_id"] is None else \
            MUSIC_DIR / "sources" / str(track["source_id"]) / "/".join(_safe(p) for p in re.split(r"[\\/]+", track["path"]) if p)
        if ext in PLAYABLE:
            return local, PLAYABLE[ext]
        return _convert(local, sha), "audio/mp4"
    # live share: cache a playable copy
    cached = CONV_DIR / f"{sha}{ext if ext in PLAYABLE else '.m4a'}"
    if cached.exists():
        return cached, PLAYABLE.get(ext, "audio/mp4")
    from . import sources
    src = db.query_one("SELECT * FROM sources WHERE id=?", (track["source_id"],))
    data = sources.open_fs(src).read(track["path"])
    if ext in PLAYABLE:
        cached.write_bytes(data)
        return cached, PLAYABLE[ext]
    tmp = CONV_DIR / f"{sha}.src{ext}"
    tmp.write_bytes(data)
    try:
        return _convert(tmp, sha), "audio/mp4"
    finally:
        tmp.unlink(missing_ok=True)


def delete_track(tid: int):
    t = db.query_one("SELECT * FROM tracks WHERE id=?", (tid,))
    if not t:
        return False
    with db.tx() as c:
        c.execute("DELETE FROM tracks WHERE id=?", (tid,))
        c.execute("DELETE FROM playlist_tracks WHERE track_id=?", (tid,))
    if t["storage"] == "library" and t["source_id"] is None:
        (MUSIC_DIR / t["path"]).unlink(missing_ok=True)
    if not db.query_one("SELECT 1 AS x FROM tracks WHERE sha256=?", (t["sha256"],)):
        for f in (CONV_DIR / f"{t['sha256']}.m4a", COVER_DIR / f"{t['sha256']}.jpg"):
            f.unlink(missing_ok=True)
    return True


def queue():
    """Tracks for the slideshow, per the music settings."""
    pl = db.get_setting("music_playlist") or "all"
    if pl.startswith("folder:"):
        rows = db.query("""SELECT id, title, artist, album, duration, has_cover, sha256 FROM tracks
                           WHERE folder=? OR folder LIKE ? ORDER BY folder, album, title""", (pl[7:], pl[7:] + "/%"))
        if not rows:  # folder gone: play everything instead of silence
            pl = "all"
    if pl.startswith("folder:"):
        pass
    elif pl == "all":
        rows = db.query("SELECT id, title, artist, album, duration, has_cover, sha256 FROM tracks ORDER BY folder, album, title")
    else:
        rows = db.query("""SELECT t.id, t.title, t.artist, t.album, t.duration, t.has_cover, t.sha256 FROM playlist_tracks p
                           JOIN tracks t ON t.id=p.track_id WHERE p.playlist_id=? ORDER BY p.pos, t.title""", (int(pl),))
    return [{"id": r["id"], "src": f"/music/{r['id']}?v={r['sha256'][:10]}", "title": r["title"], "artist": r["artist"],
             "album": r["album"], "duration": r["duration"],
             "cover": f"/music/{r['id']}/cover" if r["has_cover"] else None} for r in rows]


def folders():
    """Music folders (upload folders and share sub-folders) with song counts, for the music picker."""
    return db.query("SELECT folder, COUNT(*) AS n FROM tracks GROUP BY folder ORDER BY lower(folder)")


def settings():
    return {"on": db.get_setting("music_on") == "1", "playlist": db.get_setting("music_playlist") or "all",
            "shuffle": db.get_setting("music_shuffle") == "1", "volume": int(db.get_setting("music_volume") or 60),
            "fade": int(db.get_setting("music_fade") or 3)}


def apply_settings(body: dict):
    if "on" in body:
        db.set_setting("music_on", "1" if body["on"] else "0")
    if "shuffle" in body:
        db.set_setting("music_shuffle", "1" if body["shuffle"] else "0")
    if "volume" in body:
        db.set_setting("music_volume", min(max(int(body["volume"]), 0), 100))
    if "fade" in body:
        db.set_setting("music_fade", min(max(int(body["fade"]), 0), 10))
    if "playlist" in body:
        pl = str(body["playlist"])
        if pl.startswith("folder:"):
            if not db.query_one("SELECT 1 AS x FROM tracks WHERE folder=? OR folder LIKE ?", (pl[7:], pl[7:] + "/%")):
                raise ValueError("music folder not found")
        elif pl != "all" and (not pl.isdigit() or not db.query_one("SELECT 1 AS x FROM playlists WHERE id=?", (int(pl),))):
            raise ValueError("playlist not found")
        db.set_setting("music_playlist", pl)
