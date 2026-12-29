"""Settings backups: database, config, encryption key, certificate and wallpaper (not the photo library).

Photos are never touched by an update, so a backup stays small. Back up the whole data folder
(e.g. to the NAS) if you also want a copy of the photo library.
"""
import datetime
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from . import __version__
from .config import BASE_DIR, DATA_DIR, DB_PATH

BACKUP_DIR = DATA_DIR / "backups"
KEEP = {"pre-update": 5, "manual": 10, "pre-restore": 3}
NAME_RE = re.compile(r"^(pre-update|manual|pre-restore)-[0-9A-Za-z._-]+\.zip$")
EXTRA_FILES = ["config.json", "secret.key"]
EXTRA_DIRS = ["certs", "branding"]


def _commit():
    head = BASE_DIR / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref:"):
            p = BASE_DIR / ".git" / ref.split(" ", 1)[1]
            return p.read_text().strip()[:12] if p.exists() else ""
        return ref[:12]
    except Exception:
        return ""


def create_backup(kind="manual") -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{kind}-v{__version__}-{stamp}.zip"
    target = BACKUP_DIR / name
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = Path(tmp) / "photoslide.db"
        if DB_PATH.exists():  # consistent copy even while the app is running
            src = sqlite3.connect(DB_PATH)
            dst = sqlite3.connect(db_copy)
            with dst:
                src.backup(dst)
            dst.close()
            src.close()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps({
                "app": "PhotoSlide", "version": __version__, "commit": _commit(), "kind": kind,
                "created": datetime.datetime.now().isoformat(timespec="seconds")}, indent=2))
            if db_copy.exists():
                z.write(db_copy, "photoslide.db")
            for f in EXTRA_FILES:
                if (DATA_DIR / f).exists():
                    z.write(DATA_DIR / f, f)
            for d in EXTRA_DIRS:
                for f in (DATA_DIR / d).rglob("*") if (DATA_DIR / d).exists() else []:
                    if f.is_file():
                        z.write(f, f"{d}/{f.relative_to(DATA_DIR / d).as_posix()}")
    try:
        target.chmod(0o600)
    except Exception:
        pass
    _prune(kind)
    return target


def _prune(kind):
    files = sorted(BACKUP_DIR.glob(f"{kind}-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[KEEP.get(kind, 5):]:
        old.unlink(missing_ok=True)


def list_backups():
    if not BACKUP_DIR.exists():
        return []
    out = []
    for p in sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
        info = {"name": p.name, "size_kb": round(p.stat().st_size / 1024)}
        try:
            with zipfile.ZipFile(p) as z:
                m = json.loads(z.read("manifest.json"))
                info.update(version=m.get("version"), commit=m.get("commit"), kind=m.get("kind"))
        except Exception:
            pass
        info["created"] = p.stat().st_mtime
        out.append(info)
    return out


def backup_path(name: str) -> Path:
    if not NAME_RE.match(name or ""):
        raise ValueError("bad backup name")
    p = BACKUP_DIR / name
    if not p.exists():
        raise FileNotFoundError(name)
    return p


def restore_backup(path: Path, include_key=True):
    """Restore settings from a backup zip. Only call while PhotoSlide is NOT serving
    (CLI with the service stopped, or the updater's rollback before start-up)."""
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "photoslide.db" not in names:
            raise ValueError("backup has no database")
        if DB_PATH.exists():
            create_backup("pre-restore")
        for suffix in ("-wal", "-shm"):
            Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
        tmp = DB_PATH.with_suffix(".restore")
        with z.open("photoslide.db") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.replace(tmp, DB_PATH)
        for f in EXTRA_FILES:
            if f in names and (f != "secret.key" or include_key):
                (DATA_DIR / f).write_bytes(z.read(f))
        for n in names:
            if any(n.startswith(d + "/") for d in EXTRA_DIRS) and not n.endswith("/"):
                dest = DATA_DIR / n
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(n))
