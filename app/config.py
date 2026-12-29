"""Runtime configuration.

Values come from (lowest to highest priority):
  1. defaults below
  2. data/config.json
  3. environment variables PHOTOSLIDE_<KEY> (e.g. PHOTOSLIDE_SLIDESHOW_PORT=9000)
"""
import json
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PHOTOSLIDE_DATA_DIR", BASE_DIR / "data")).resolve()

DEFAULTS = {
    "bind_host": "0.0.0.0",
    "slideshow_port": 8080,
    "admin_port": 8443,
    "admin_https": True,          # self-signed cert generated on first start
    "max_upload_mb": 60,          # per file
    "max_raw_upload_mb": 150,     # per camera RAW file (.ARW etc. are big)
    "display_max_px": 2560,       # long edge of the image the slideshow shows
    "thumb_max_px": 400,
    "session_hours": 12,
    "trust_proxy_headers": False, # leave False on LAN; only True behind your own reverse proxy
}


def _load():
    cfg = dict(DEFAULTS)
    cfg_file = DATA_DIR / "config.json"
    if cfg_file.exists():
        try:
            cfg.update(json.loads(cfg_file.read_text(encoding="utf-8")))
        except Exception as exc:  # keep running on a bad file, but say so
            print(f"[config] could not read {cfg_file}: {exc} - using defaults", file=sys.stderr)
    for key, default in DEFAULTS.items():
        env = os.environ.get(f"PHOTOSLIDE_{key.upper()}")
        if env is None:
            continue
        if isinstance(default, bool):
            cfg[key] = env.strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(default, int):
            cfg[key] = int(env)
        else:
            cfg[key] = env
    return cfg


CONFIG = _load()

LIBRARY_DIR = DATA_DIR / "library"     # originals (uploads + imported copies)
CACHE_DIR = DATA_DIR / "cache"         # display/thumbnail renditions
CERT_DIR = DATA_DIR / "certs"
BRANDING_DIR = DATA_DIR / "branding"      # login wallpaper
SETUP_CODE_PATH = DATA_DIR / "SETUP-CODE.txt"
DB_PATH = DATA_DIR / "photoslide.db"
KEY_PATH = DATA_DIR / "secret.key"     # Fernet key for stored share passwords

for d in (DATA_DIR, LIBRARY_DIR, CACHE_DIR / "display", CACHE_DIR / "thumb", CERT_DIR, BRANDING_DIR):
    d.mkdir(parents=True, exist_ok=True)

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
from .raw import RAW_EXTS  # noqa: E402  camera RAW (converted to JPG for display)
IMAGE_EXTS = IMAGE_EXTS | RAW_EXTS
