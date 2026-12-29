"""Upload helpers shared by the slideshow (PIN-unlocked) and the admin console.

Flow used by static/shared/uploader.js:
  1. POST /api/upload/check  {files:[{name,size,album}]}   -> per file: new | same | clash (+ preview info)
  2. POST /api/upload        one file per request, form fields: album, name (renamed name, optional)
"""
import os

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from . import db, photos, raw
from .config import CONFIG, IMAGE_EXTS

MAX_CHECK = 5000


def info():
    return {"exts": sorted(IMAGE_EXTS), "max_upload_mb": CONFIG["max_upload_mb"],
            "max_raw_upload_mb": CONFIG["max_raw_upload_mb"], "heic": photos.HEIF_OK}


def _public(row):
    return {"id": row["id"], "name": row["orig_name"], "size": row["file_size"], "taken": row["taken_at"],
            "added": row["added_at"], "album": row["album"] or "Uploads", "w": row["width"], "h": row["height"]}


def check(body: dict):
    files = body.get("files") or []
    if len(files) > MAX_CHECK:
        raise HTTPException(400, f"Up to {MAX_CHECK} files per upload")
    out, seen = [], {}
    for i, f in enumerate(files):
        raw = str(f.get("name", ""))
        name = photos._safe_name(raw)
        size = int(f.get("size") or 0)
        album = photos.clean_album(f.get("album"))
        entry = {"i": i, "name": name, "album": album}
        if not photos.is_image_name(name):
            entry["status"] = "unsupported"
        else:
            existing = photos.upload_by_name(name)
            key = name.lower()
            if existing and existing["file_size"] == size:
                entry.update(status="same", existing=_public(existing))       # same name + size = same photo
            elif existing:
                entry.update(status="clash", existing=_public(existing))
            elif key in seen and seen[key]["size"] != size:
                entry.update(status="clash", batch_with=seen[key]["i"])        # two files with this name in this upload
            elif key in seen:
                entry.update(status="same_batch", batch_with=seen[key]["i"])   # same file picked twice
            else:
                entry["status"] = "new"
            seen.setdefault(key, {"i": i, "size": size})
        out.append(entry)
    _mark_raw_pairs(out)
    # rename suggestions that don't collide with the library or each other
    taken = set(seen)
    for e in out:
        if e.get("status") == "clash":
            e["suggest"] = photos.suggest_name(e["name"], taken)
            taken.add(e["suggest"].lower())
    return {"files": out}


def _mark_raw_pairs(out):
    """RAW+JPEG of the same shot (e.g. DSC01234.ARW + DSC01234.JPG): keep only the preferred one."""
    prefer_raw = db.get_setting("raw_pairs") == "raw"
    live = [e for e in out if e.get("status") in ("new", "clash")]
    by_key = {}
    for e in live:
        by_key.setdefault((e["album"].lower(), photos.stem(e["name"])), []).append(e)
    for e in live:
        is_r = raw.is_raw(e["name"])
        if is_r == prefer_raw:
            continue  # this one is the preferred kind
        twins = [t for t in by_key[(e["album"].lower(), photos.stem(e["name"]))] if raw.is_raw(t["name"]) != is_r]
        lib = photos.upload_by_stem(photos.stem(e["name"]), raw=not is_r)
        twin_name = twins[0]["name"] if twins else (lib["orig_name"] if lib else None)
        if twin_name:
            e["status"] = "pair"
            e["reason"] = f"{'RAW' if is_r else 'JPEG'} twin of {twin_name} - skipped"


async def receive(files, album, rename, ip, portal):
    results = []
    for f in files:
        limit = (CONFIG["max_raw_upload_mb"] if raw.is_raw(f.filename or "") else CONFIG["max_upload_mb"]) * 1024 * 1024
        name = rename or f.filename or "photo"
        if rename:
            if os.path.splitext(rename)[1].lower() != os.path.splitext(f.filename or "")[1].lower():
                name = os.path.splitext(rename)[0] + os.path.splitext(f.filename or "")[1]  # keep the real extension
            if photos.upload_by_name(name):
                name = photos.suggest_name(name)
        try:
            data = await f.read(limit + 1)
            if len(data) > limit:
                results.append({"name": name, "ok": False, "error": f"larger than {limit // 1048576} MB"})
                continue
            row, created = await run_in_threadpool(photos.store_upload, data, name, album)
            results.append({"name": row["orig_name"], "ok": True, "id": row["id"], "duplicate": not created,
                            "album": row["album"]})
        except photos.NotAnImage as exc:
            results.append({"name": name, "ok": False, "error": f"not a supported image ({exc})"[:200]})
        finally:
            await f.close()
    ok = sum(1 for r in results if r["ok"])
    if results and (len(results) > 1 or not results[0]["ok"]):
        db.log_event(ip, portal, "upload", f"{ok}/{len(results)} files")
    return {"results": results, "ok": ok, "total": len(results)}


def log_summary(body: dict, ip, portal):
    ok, failed, skipped = (int(body.get(k) or 0) for k in ("ok", "failed", "skipped"))
    db.log_event(ip, portal, "upload", f"{ok} uploaded, {skipped} skipped, {failed} failed")
    return {"ok": True}


# ------------------------------------------------------------------ music uploads (same flow as photos)
def music_info():
    from . import music
    return {"exts": sorted(music.AUDIO_EXTS), "max_upload_mb": music.MAX_MB}


def music_check(body: dict):
    from . import music
    files = body.get("files") or []
    if len(files) > MAX_CHECK:
        raise HTTPException(400, f"Up to {MAX_CHECK} files per upload")
    out, seen = [], {}
    for i, f in enumerate(files):
        name = music._safe(str(f.get("name", "")))
        size = int(f.get("size") or 0)
        folder = photos.clean_album(f.get("album")).replace("Uploads", "Music", 1) if not f.get("album") else photos.clean_album(f.get("album"))
        e = {"i": i, "name": name, "album": folder}
        if not music.is_audio_name(name):
            e["status"] = "unsupported"
        else:
            ex = db.query_one("SELECT * FROM tracks WHERE source_id IS NULL AND lower(orig_name)=lower(?)", (name,))
            k = name.lower()
            if ex and ex["file_size"] == size:
                e.update(status="same")
            elif ex:
                e.update(status="clash", existing={"id": ex["id"], "name": ex["orig_name"], "size": ex["file_size"],
                                                  "album": ex["folder"], "taken": None, "music": True,
                                                  "title": ex["title"], "artist": ex["artist"]})
            elif k in seen:
                e.update(status="same_batch" if seen[k]["size"] == size else "clash", batch_with=seen[k]["i"])
            else:
                e["status"] = "new"
            seen.setdefault(k, {"i": i, "size": size})
        out.append(e)
    taken = set(seen)
    for e in out:
        if e.get("status") == "clash":
            base, ext = os.path.splitext(e["name"])
            n = 1
            while (f"{base} ({n}){ext}".lower() in taken or
                   db.query_one("SELECT 1 AS x FROM tracks WHERE lower(orig_name)=lower(?)", (f"{base} ({n}){ext}",))):
                n += 1
            e["suggest"] = f"{base} ({n}){ext}"
            taken.add(e["suggest"].lower())
    return {"files": out}


async def music_receive(files, folder, rename, ip, portal):
    from . import music
    limit = music.MAX_MB * 1024 * 1024
    results = []
    for f in files:
        name = rename or f.filename or "track"
        if rename and os.path.splitext(rename)[1].lower() != os.path.splitext(f.filename or "")[1].lower():
            name = os.path.splitext(rename)[0] + os.path.splitext(f.filename or "")[1]
        try:
            data = await f.read(limit + 1)
            if len(data) > limit:
                results.append({"name": name, "ok": False, "error": f"larger than {music.MAX_MB} MB"})
                continue
            row, created = await run_in_threadpool(music.store_upload, data, name, folder or "Music")
            results.append({"name": row["orig_name"], "ok": True, "id": row["id"], "duplicate": not created})
        except music.NotAudio as exc:
            results.append({"name": name, "ok": False, "error": str(exc)[:200]})
        finally:
            await f.close()
    return {"results": results, "ok": sum(1 for r in results if r["ok"]), "total": len(results)}
