"""Photo ingest: hashing, EXIF rotation, HEIC support, display/thumbnail renditions."""
import datetime
import json
import hashlib
import io
import os
import re
import threading
import time
from pathlib import Path

from PIL import Image, ImageOps

from . import db
from .config import CACHE_DIR, CONFIG, IMAGE_EXTS, LIBRARY_DIR

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_OK = True
except Exception:  # pragma: no cover
    HEIF_OK = False

Image.MAX_IMAGE_PIXELS = 250_000_000
_render_lock = threading.Lock()


class NotAnImage(Exception):
    pass


def is_image_name(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXTS


def _safe_name(name: str) -> str:
    name = os.path.basename(name.replace("\\", "/"))
    name = re.sub(r"[^A-Za-z0-9._ ()-]", "_", name).strip(" .") or "photo"
    return name[:120]


def _taken_at(img) -> float | None:
    try:
        exif = img.getexif()
        raw = None
        sub = exif.get_ifd(0x8769) if exif else {}
        raw = sub.get(36867) or sub.get(36868) or exif.get(306)
        if raw:
            return datetime.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    return None


def display_file(sha: str) -> Path:
    return CACHE_DIR / "display" / sha[:2] / f"{sha}.jpg"


def thumb_file(sha: str) -> Path:
    return CACHE_DIR / "thumb" / sha[:2] / f"{sha}.jpg"


SIZED_STEPS = (640, 960, 1280, 1600, 1920)  # screen-matched copies; larger screens get the normal display copy


def sized_file(sha: str, w: int) -> Path:
    return CACHE_DIR / "sized" / str(w) / sha[:2] / f"{sha}.jpg"


def blur_file(sha: str) -> Path:
    return CACHE_DIR / "blur" / sha[:2] / f"{sha}.jpg"


def snap_width(w: int):
    """Smallest step that covers the requested width; None = use the normal display copy."""
    for step in SIZED_STEPS:
        if w <= step:
            return step
    return None


def ensure_sized(photo, w: int):
    """A copy whose long edge is `w` px (never larger than the display copy), made once and cached."""
    out = sized_file(photo["sha256"], w)
    if out.exists():
        return out
    if not ensure_renditions(photo):
        return None
    src = display_file(photo["sha256"])
    with Image.open(src) as im:
        im = im.convert("RGB")
        if max(im.size) <= w:
            return src
        im.thumbnail((w, w), Image.LANCZOS)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".part")
        im.save(tmp, "JPEG", quality=88, optimize=True, progressive=True)
        tmp.replace(out)
    return out


def ensure_blur(photo):
    """Tiny pre-blurred, darkened copy for the background behind photos that don't fill the screen."""
    out = blur_file(photo["sha256"])
    if out.exists():
        return out
    if not ensure_renditions(photo):
        return None
    from PIL import ImageEnhance, ImageFilter
    with Image.open(thumb_file(photo["sha256"])) as im:
        im = im.convert("RGB")
        im.thumbnail((96, 96), Image.LANCZOS)
        im = im.filter(ImageFilter.GaussianBlur(4))
        im = ImageEnhance.Brightness(im).enhance(0.45)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".part")
        im.save(tmp, "JPEG", quality=80)
        tmp.replace(out)
    return out


def anim_file(sha: str) -> Path:
    """Animated GIF display copy (kept animated; resized if large)."""
    return CACHE_DIR / "display" / sha[:2] / f"{sha}.gif"


GIF_MAX_PX = 1280          # long edge of the animated display copy
GIF_MAX_FRAMES = 600


def _write_anim(data: bytes, img, sha: str):
    from PIL import ImageSequence
    target = anim_file(sha)
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    w, h = img.size
    tmp = target.with_suffix(".tmp")
    if max(w, h) <= GIF_MAX_PX:
        tmp.write_bytes(data)
    else:
        scale = GIF_MAX_PX / max(w, h)
        size = (max(1, int(w * scale)), max(1, int(h * scale)))
        frames, durations = [], []
        for i, fr in enumerate(ImageSequence.Iterator(img)):
            if i >= GIF_MAX_FRAMES:
                break
            durations.append(fr.info.get("duration", 100))
            frames.append(fr.convert("RGBA").resize(size, Image.LANCZOS))
        frames[0].save(tmp, "GIF", save_all=True, append_images=frames[1:], loop=0,
                       duration=durations, disposal=2, optimize=False)
    os.replace(tmp, target)


def _render(data: bytes, sha: str, name: str = ""):
    """Open image bytes (incl. camera RAW, animated GIF), write display + thumb renditions.
    Returns (width, height, taken_at, kind) where kind is "photo" or "gif"."""
    from . import raw as _raw
    kind = "photo"
    if _raw.is_raw(name):
        try:
            img, _ = _raw.to_image(data, db.get_setting("raw_quality") or "fast")
        except Exception as exc:
            raise NotAnImage(f"RAW file could not be read ({exc})") from exc
        taken = _raw.taken_at(data)
    else:
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
        except Exception as exc:
            raise NotAnImage(str(exc)) from exc
        taken = _taken_at(img)
        if getattr(img, "is_animated", False) and getattr(img, "n_frames", 1) > 1 and img.format == "GIF":
            with _render_lock:
                _write_anim(data, img, sha)
            img.seek(0)
            kind = "gif"
        img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, (0, 0, 0))
        try:
            bg.paste(img, mask=img.convert("RGBA").split()[-1])
            img = bg
        except Exception:
            img = img.convert("RGB")
    elif img.mode == "L":
        img = img.convert("RGB")
    w, h = img.size
    with _render_lock:
        for target, size, quality in (
            (display_file(sha), CONFIG["display_max_px"], 88),
            (thumb_file(sha), CONFIG["thumb_max_px"], 80),
        ):
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            copy = img.copy()
            copy.thumbnail((size, size), Image.LANCZOS)
            tmp = target.with_suffix(".tmp")
            copy.save(tmp, "JPEG", quality=quality, optimize=True, progressive=True)
            os.replace(tmp, target)
    return w, h, taken, kind


def clean_album(album: str | None) -> str:
    """'Trip 2025\\Day 1/' -> 'Trip 2025/Day 1'; empty -> 'Uploads'."""
    parts = [re.sub(r"[^\w .,&()'+-]", "_", p).strip(" .")[:60] for p in re.split(r"[\\/]+", album or "")]
    parts = [p for p in parts if p and p not in (".", "..")][:5]
    return "/".join(parts) or "Uploads"


def upload_by_name(name: str):
    return db.query_one("SELECT * FROM photos WHERE source_id IS NULL AND lower(orig_name)=lower(?) "
                        "ORDER BY id LIMIT 1", (_safe_name(name),))


def suggest_name(name: str, taken: set | None = None) -> str:
    """'IMG_0001.JPG' -> 'IMG_0001 (1).JPG' (first free number)."""
    taken = {t.lower() for t in (taken or set())}
    base, ext = os.path.splitext(_safe_name(name))
    base = re.sub(r" \(\d+\)$", "", base)
    for n in range(1, 10000):
        cand = f"{base} ({n}){ext}"
        if cand.lower() not in taken and not upload_by_name(cand):
            return cand
    return f"{base} ({int(time.time())}){ext}"


def stem(name: str) -> str:
    return os.path.splitext(os.path.basename((name or "").replace("\\", "/")))[0].lower()


def upload_by_stem(st: str, raw: bool):
    """An uploaded photo with this file stem that is (raw=True) / isn't (raw=False) a camera RAW."""
    from . import raw as _raw
    for r in db.query("SELECT * FROM photos WHERE source_id IS NULL AND lower(orig_name) LIKE ? || '.%'", (st,)):
        if _raw.is_raw(r["orig_name"]) == raw and stem(r["orig_name"]) == st:
            return r
    return None


def upload_albums():
    return db.query("SELECT COALESCE(album,'Uploads') AS album, COUNT(*) AS n FROM photos "
                    "WHERE source_id IS NULL GROUP BY COALESCE(album,'Uploads') ORDER BY album")


def store_upload(data: bytes, orig_name: str, album: str | None = None):
    """Save an uploaded file into the library. Returns (photo_row, created_bool)."""
    if not is_image_name(orig_name):
        raise NotAnImage("unsupported file type")
    album = clean_album(album)
    sha = hashlib.sha256(data).hexdigest()
    existing = db.query_one(
        "SELECT * FROM photos WHERE sha256=? AND source_id IS NULL", (sha,)
    )
    if existing:
        return existing, False
    w, h, taken, kind = _render(data, sha, orig_name)
    now = time.time()
    sub = datetime.datetime.now().strftime("%Y/%m")
    rel = f"uploads/{sub}/{sha[:12]}_{_safe_name(orig_name)}"
    dest = LIBRARY_DIR / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    with db.tx() as c:
        cur = c.execute(
            """INSERT INTO photos(sha256, source_id, storage, path, orig_name, file_size, file_mtime,
                                  width, height, taken_at, added_at, album, kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sha, None, "library", rel, _safe_name(orig_name), len(data), now, w, h, taken, now, album, kind),
        )
        pid = cur.lastrowid
    return db.query_one("SELECT * FROM photos WHERE id=?", (pid,)), True


def store_from_source(source: dict, rel_path: str, data: bytes, size: int, mtime: float):
    """Insert or update a photo found on a share. Import mode copies the original into the library."""
    sha = hashlib.sha256(data).hexdigest()
    w, h, taken, kind = _render(data, sha, rel_path)
    storage = "library" if source["mode"] == "import" else "live"
    stored_path = rel_path
    if storage == "library":
        lib_rel = f"sources/{source['id']}/" + "/".join(_safe_name(p) for p in re.split(r"[\\/]+", rel_path) if p)
        dest = LIBRARY_DIR / lib_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        stored_path = rel_path  # keep the share path as the identity; library copy is derived from it
    now = time.time()
    with db.tx() as c:
        c.execute(
            """INSERT INTO photos(sha256, source_id, storage, path, orig_name, file_size, file_mtime,
                                  width, height, taken_at, added_at, kind)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(source_id, path) DO UPDATE SET
                 sha256=excluded.sha256, file_size=excluded.file_size, file_mtime=excluded.file_mtime,
                 width=excluded.width, height=excluded.height, taken_at=excluded.taken_at, kind=excluded.kind""",
            (sha, source["id"], storage, stored_path, _safe_name(rel_path), size, mtime, w, h, taken, now, kind),
        )


def library_path_for(photo: dict) -> Path | None:
    if photo["storage"] != "library":
        return None
    if photo["source_id"] is None:
        return LIBRARY_DIR / photo["path"]
    rel = "/".join(_safe_name(p) for p in re.split(r"[\\/]+", photo["path"]) if p)
    return LIBRARY_DIR / f"sources/{photo['source_id']}/{rel}"


def ensure_renditions(photo: dict) -> bool:
    """Rebuild cache files if someone cleared data/cache. Returns True when available."""
    if display_file(photo["sha256"]).exists() and thumb_file(photo["sha256"]).exists() and \
            (photo.get("kind") != "gif" or anim_file(photo["sha256"]).exists()):
        return True
    data = None
    lib = library_path_for(photo)
    if lib and lib.exists():
        data = lib.read_bytes()
    elif photo["source_id"] is not None:
        from . import sources

        src = db.query_one("SELECT * FROM sources WHERE id=?", (photo["source_id"],))
        if src:
            try:
                data = sources.open_fs(src).read(photo["path"])
            except Exception as exc:
                print(f"[photos] cannot read {photo['path']} from source {src['name']}: {exc}")
    if data is None:
        return False
    try:
        _render(data, photo["sha256"], photo["orig_name"] or photo["path"])
        return True
    except NotAnImage:
        return False


def delete_photo(photo_id: int):
    photo = db.query_one("SELECT * FROM photos WHERE id=?", (photo_id,))
    if not photo:
        return False
    lib = library_path_for(photo)
    with db.tx() as c:
        c.execute("DELETE FROM photos WHERE id=?", (photo_id,))
    if lib and lib.exists():
        try:
            lib.unlink()
        except OSError:
            pass
    _drop_cache_if_unused(photo["sha256"])
    return True


def _drop_cache_if_unused(sha: str):
    if not db.query_one("SELECT 1 AS x FROM photos WHERE sha256=?", (sha,)):
        for f in (display_file(sha), thumb_file(sha), anim_file(sha), blur_file(sha),
                  *(sized_file(sha, w) for w in SIZED_STEPS)):
            try:
                f.unlink()
            except OSError:
                pass


def playlist():
    """Photos the slideshow should show, honouring source/upload toggles."""
    include_uploads = db.get_setting("include_uploads") == "1"
    try:
        off = {a.lower() for a in json.loads(db.get_setting("albums_off") or "[]")}
    except Exception:
        off = set()
    rows = db.query(
        """SELECT p.id, p.sha256, p.width, p.height, p.taken_at, p.orig_name, p.source_id, p.album, p.kind, p.path
           FROM photos p LEFT JOIN sources s ON s.id = p.source_id
           WHERE p.enabled = 1
             AND ((p.source_id IS NULL AND ?) OR (s.enabled = 1))
           ORDER BY COALESCE(p.taken_at, p.added_at)""",
        (1 if include_uploads else 0,),
    )
    if off:
        rows = [r for r in rows if r["source_id"] is not None or (r["album"] or "Uploads").lower() not in off]
    only = db.get_setting("play_only") or ""
    if only:
        picked = [r for r in rows if _in_choice(r, only)]
        if picked:  # an emptied/removed album falls back to everything rather than a blank screen
            rows = picked
    return rows


def _in_choice(r, key):
    if key.startswith("u:"):
        if r["source_id"] is not None:
            return False
        a, want = (r["album"] or "Uploads").lower(), key[2:].lower()
        return a == want or a.startswith(want + "/")
    if key.startswith("s:"):
        parts = key[2:].split(":", 1)
        if str(r["source_id"]) != parts[0]:
            return False
        if len(parts) == 1:
            return True
        path = (r.get("path") or "").replace("\\", "/")
        return path.lower().startswith(parts[1].lower() + "/")
    return True


def album_choices():
    """What the album button offers: upload albums, each share folder, and its top-level sub-folders."""
    out = [{"key": "", "label": "All photos", "group": "", "n": None}]
    for a in upload_albums():
        out.append({"key": "u:" + a["album"], "label": a["album"], "group": "Uploaded albums", "n": a["n"]})
    for s in db.query("SELECT id, name FROM sources WHERE enabled=1 AND COALESCE(media,'photos')='photos' ORDER BY name"):
        rows = db.query("SELECT path FROM photos WHERE source_id=?", (s["id"],))
        out.append({"key": f"s:{s['id']}", "label": f"{s['name']} (everything)", "group": "Share folders", "n": len(rows)})
        subs = {}
        for r in rows:
            parts = (r["path"] or "").replace("\\", "/").split("/")
            if len(parts) > 1:
                subs[parts[0]] = subs.get(parts[0], 0) + 1
        for name in sorted(subs, key=str.lower):
            out.append({"key": f"s:{s['id']}:{name}", "label": f"{s['name']} / {name}", "group": "Share folders", "n": subs[name]})
    return out


def set_play_only(key: str):
    key = (key or "").strip()
    if key and key not in {c["key"] for c in album_choices()}:
        raise ValueError("that album or folder no longer exists")
    db.set_setting("play_only", key)
