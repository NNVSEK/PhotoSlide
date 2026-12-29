"""Write everything Photo Slide prints (incl. uvicorn) to data/logs/photoslide.log as well as the console.

Rotates at 5 MB, keeping photoslide.log.1 .. .3. Shown on the admin console > System > Log.
"""
import datetime
import os
import sys
import threading

from .config import DATA_DIR

LOG_DIR = DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "photoslide.log"
MAX_BYTES = 5 * 1024 * 1024
KEEP = 3
_lock = threading.Lock()


def _rotate():
    if LOG_FILE.exists() and LOG_FILE.stat().st_size > MAX_BYTES:
        for i in range(KEEP, 0, -1):
            src = LOG_FILE if i == 1 else LOG_FILE.with_name(f"photoslide.log.{i - 1}")
            dst = LOG_FILE.with_name(f"photoslide.log.{i}")
            if src.exists():
                os.replace(src, dst)


class _Tee:
    def __init__(self, original, fh):
        self.original, self.fh, self.at_line_start = original, fh, True

    def write(self, text):
        if not text:
            return 0
        with _lock:
            if self.original is not None:
                try:
                    self.original.write(text)
                except Exception:
                    pass
            try:
                out = []
                for chunk in text.splitlines(keepends=True):
                    if self.at_line_start:
                        out.append(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S "))
                    out.append(chunk)
                    self.at_line_start = chunk.endswith("\n")
                self.fh.write("".join(out))
                self.fh.flush()
                if self.fh.tell() > MAX_BYTES:
                    self.fh.close()
                    _rotate()
                    self.fh = open(LOG_FILE, "a", encoding="utf-8-sig", errors="replace")
            except Exception:
                pass
        return len(text)

    def flush(self):
        try:
            if self.original is not None:
                self.original.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    def fileno(self):
        if self.original is not None:
            return self.original.fileno()
        raise OSError("no console")


def setup():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _rotate()
    fh = open(LOG_FILE, "a", encoding="utf-8-sig", errors="replace")
    sys.stdout = _Tee(sys.__stdout__, fh)
    sys.stderr = _Tee(sys.__stderr__, fh)


def tail(lines=300):
    if not LOG_FILE.exists():
        return ""
    with open(LOG_FILE, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - 400_000))
        data = f.read().decode("utf-8", errors="replace").replace("\ufeff", "")
    return "\n".join(data.splitlines()[-lines:])
