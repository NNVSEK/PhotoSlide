"""Share folders: local paths (incl. mounted drives and Windows UNC) and SMB shares with credentials.

mode 'import' : new/changed files are copied into data/library; they stay even if removed from the share.
mode 'live'   : files are played from the share; removed files drop out of the slideshow on the next scan.
"""
import os
import re
import threading
import time
import traceback
from pathlib import Path

from . import db, photos, security
from .config import IMAGE_EXTS

MAX_FILE_BYTES = 200 * 1024 * 1024


# ------------------------------------------------------------------ file systems
class LocalFS:
    def __init__(self, root: str):
        self.root = Path(root)

    def check(self):
        if not self.root.exists():
            raise FileNotFoundError(f"path not found: {self.root}")
        if not self.root.is_dir():
            raise NotADirectoryError(f"not a folder: {self.root}")

    def walk(self, recursive=True, exts=None):
        exts = exts or IMAGE_EXTS
        self.check()
        it = self.root.rglob("*") if recursive else self.root.glob("*")
        for p in it:
            try:
                if p.is_file() and p.suffix.lower() in exts and not p.name.startswith("._"):
                    st = p.stat()
                    yield p.relative_to(self.root).as_posix(), st.st_size, st.st_mtime
            except OSError:
                continue

    def read(self, rel: str) -> bytes:
        target = (self.root / rel).resolve()
        if self.root.resolve() not in target.parents and target != self.root.resolve():
            raise PermissionError("path escapes the source folder")
        return target.read_bytes()


def parse_unc(path: str):
    """'\\\\nas\\photos\\family' | '//nas/photos/family' | 'smb://nas/photos/family' -> ('nas', 'photos', 'family')"""
    p = path.strip()
    p = re.sub(r"^smb:", "", p, flags=re.I)
    parts = [x for x in re.split(r"[\\/]+", p) if x]
    if len(parts) < 2:
        raise ValueError("SMB path must look like \\\\server\\share or \\\\server\\share\\folder")
    return parts[0], parts[1], "\\".join(parts[2:])


class SMBFS:
    def __init__(self, unc: str, username: str | None, password: str | None):
        self.server, self.share, self.sub = parse_unc(unc)
        self.username, self.password = username or None, password or None
        self._registered = False

    def _base(self):
        b = rf"\\{self.server}\{self.share}"
        return b + (("\\" + self.sub) if self.sub else "")

    def _session(self):
        import smbclient

        if not self._registered:
            smbclient.register_session(self.server, username=self.username, password=self.password,
                                       connection_timeout=15)
            self._registered = True
        return smbclient

    def check(self):
        smb = self._session()
        if not smb.path.isdir(self._base()):
            raise FileNotFoundError(f"folder not found on share: {self._base()}")

    def walk(self, recursive=True, exts=None):
        exts = exts or IMAGE_EXTS
        smb = self._session()
        base = self._base()
        stack = [""]
        while stack:
            rel_dir = stack.pop()
            full = base + (("\\" + rel_dir) if rel_dir else "")
            for entry in smb.scandir(full):
                name = entry.name
                if name.startswith(".") or name.startswith("@"):  # skip .snapshot, @eaDir (Synology) etc.
                    continue
                rel = (rel_dir + "\\" + name) if rel_dir else name
                if entry.is_dir():
                    if recursive:
                        stack.append(rel)
                elif os.path.splitext(name)[1].lower() in exts:
                    st = entry.stat()
                    yield rel.replace("\\", "/"), st.st_size, st.st_mtime

    def read(self, rel: str) -> bytes:
        smb = self._session()
        if ".." in re.split(r"[\\/]+", rel):
            raise PermissionError("path escapes the share folder")
        with smb.open_file(self._base() + "\\" + rel.replace("/", "\\"), mode="rb") as fh:
            return fh.read()


def open_fs(src: dict):
    if src["kind"] == "smb":
        pw = security.decrypt(src["password_enc"]) if src.get("password_enc") else None
        return SMBFS(src["path"], src.get("username"), pw)
    return LocalFS(src["path"])


# ------------------------------------------------------------------ scanning
_scan_locks: dict[int, threading.Lock] = {}
_progress: dict[int, dict] = {}


def progress(source_id: int):
    return _progress.get(source_id)


def test_source(src: dict, sample=5):
    fs = open_fs(src)
    fs.check()
    found = []
    for i, item in enumerate(fs.walk(bool(src.get("recursive", 1)), _exts(src))):
        found.append(item[0])
        if i >= 499:
            break
    return {"ok": True, "images_seen": len(found), "capped": len(found) >= 500, "sample": found[:sample]}


def _exts(src):
    if (src.get("media") or "photos") == "music":
        from .music import AUDIO_EXTS
        return AUDIO_EXTS
    return IMAGE_EXTS


def scan_source(source_id: int):
    lock = _scan_locks.setdefault(source_id, threading.Lock())
    if not lock.acquire(blocking=False):
        return {"ok": False, "error": "scan already running"}
    try:
        src = db.query_one("SELECT * FROM sources WHERE id=?", (source_id,))
        if not src:
            return {"ok": False, "error": "source not found"}
        started = time.time()
        prog = {"running": True, "seen": 0, "added": 0, "updated": 0, "removed": 0, "errors": 0, "started": started}
        _progress[source_id] = prog
        is_music = (src.get("media") or "photos") == "music"
        from . import music
        table = "tracks" if is_music else "photos"
        known = {r["path"]: r for r in db.query(
            f"SELECT id, path, file_size, file_mtime FROM {table} WHERE source_id=?", (source_id,))}
        seen = set()
        fs = open_fs(src)
        listing = list(fs.walk(bool(src["recursive"]), _exts(src)))
        listing, twins = (listing, 0) if is_music else _drop_raw_twins(listing)
        prog["twins"] = twins
        for rel, size, mtime in listing:
            prog["seen"] += 1
            seen.add(rel)
            k = known.get(rel)
            if k and k["file_size"] == size and abs((k["file_mtime"] or 0) - mtime) < 2:
                continue
            if size > MAX_FILE_BYTES:
                prog["errors"] += 1
                continue
            try:
                if is_music:
                    music.store_from_source(src, rel, fs.read(rel), size, mtime)
                else:
                    photos.store_from_source(src, rel, fs.read(rel), size, mtime)
                prog["updated" if k else "added"] += 1
            except (photos.NotAnImage, music.NotAudio):
                prog["errors"] += 1
            except Exception as exc:
                prog["errors"] += 1
                print(f"[scan] {src['name']}: {rel}: {exc}")
        if src["mode"] == "live":
            for rel, row in known.items():
                if rel not in seen:
                    (music.delete_track if is_music else photos.delete_photo)(row["id"])
                    prog["removed"] += 1
        result = (f"OK {time.strftime('%Y-%m-%d %H:%M')}: {prog['seen']} seen, {prog['added']} added, "
                  + (f"{twins} RAW/JPEG twins skipped, " if twins else "") + 
                  f"{prog['updated']} updated, {prog['removed']} removed, {prog['errors']} errors "
                  f"({time.time() - started:.0f}s)")
        ok = True
    except Exception as exc:
        traceback.print_exc()
        result = f"FAILED {time.strftime('%Y-%m-%d %H:%M')}: {exc}"
        ok = False
    finally:
        if source_id in _progress:
            _progress[source_id]["running"] = False
        lock.release()
    with db.tx() as c:
        c.execute("UPDATE sources SET last_scan=?, last_result=? WHERE id=?", (time.time(), result, source_id))
    return {"ok": ok, "result": result}


def _drop_raw_twins(listing):
    """In each folder, keep only the preferred file of a RAW+JPEG pair (setting raw_pairs)."""
    from . import raw
    prefer_raw = db.get_setting("raw_pairs") == "raw"
    kinds = {}
    for rel, _, _ in listing:
        d, f = os.path.split(rel)
        kinds.setdefault((d.lower(), os.path.splitext(f)[0].lower()), set()).add(raw.is_raw(f))
    keep, dropped = [], 0
    for item in listing:
        d, f = os.path.split(item[0])
        k = kinds[(d.lower(), os.path.splitext(f)[0].lower())]
        if len(k) == 2 and raw.is_raw(f) != prefer_raw:
            dropped += 1
            continue
        keep.append(item)
    return keep, dropped


def scan_async(source_id: int):
    threading.Thread(target=scan_source, args=(source_id,), daemon=True, name=f"scan-{source_id}").start()


def scheduler_loop(stop: threading.Event):
    """Rescan each enabled source every scan_minutes."""
    while not stop.wait(30):
        try:
            for src in db.query("SELECT id, scan_minutes, last_scan FROM sources WHERE enabled=1"):
                minutes = int(src["scan_minutes"] or 0)
                if minutes <= 0:  # 0 = manual scans only
                    continue
                every = max(5, minutes) * 60
                if not src["last_scan"] or time.time() - src["last_scan"] >= every:
                    scan_source(src["id"])
        except Exception:
            traceback.print_exc()


def start_scheduler():
    stop = threading.Event()
    threading.Thread(target=scheduler_loop, args=(stop,), daemon=True, name="scan-scheduler").start()
    return stop
