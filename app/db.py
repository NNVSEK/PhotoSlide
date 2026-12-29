"""SQLite storage. One small file holds metadata; the images themselves live on disk."""
import sqlite3
import threading
import time
from contextlib import contextmanager

from .config import DATA_DIR, DB_PATH

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admins (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    totp_secret   TEXT,                 -- NULL until 2FA enrolment is finished
    recovery_json TEXT,                 -- JSON list of hashed one-time recovery codes
    created_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    admin_id   INTEGER NOT NULL,
    stage      TEXT NOT NULL,           -- 'password' (needs TOTP) or 'full'
    ip         TEXT,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS ip_rules (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    cidr       TEXT NOT NULL,
    action     TEXT NOT NULL DEFAULT 'allow',   -- 'allow' | 'deny' (deny wins)
    scope      TEXT NOT NULL DEFAULT 'slideshow', -- 'slideshow' | 'admin' | 'both'
    label      TEXT,
    enabled    INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS access_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    ip      TEXT NOT NULL,
    portal  TEXT NOT NULL,              -- 'slideshow' | 'admin'
    event   TEXT NOT NULL,              -- 'blocked', 'login_ok', 'login_fail', 'totp_fail', 'pin_fail', ...
    detail  TEXT
);
CREATE INDEX IF NOT EXISTS idx_access_ts ON access_log(ts);

CREATE TABLE IF NOT EXISTS sources (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL,        -- 'local' (path / mounted / UNC on Windows) | 'smb'
    mode          TEXT NOT NULL,        -- 'import' (copy into library) | 'live' (play from share)
    path          TEXT NOT NULL,        -- local path, or \\\\server\\share\\folder for smb
    username      TEXT,
    password_enc  TEXT,
    recursive     INTEGER NOT NULL DEFAULT 1,
    scan_minutes  INTEGER NOT NULL DEFAULT 30,
    enabled       INTEGER NOT NULL DEFAULT 1,
    last_scan     REAL,
    last_result   TEXT,
    created_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256       TEXT NOT NULL,
    source_id    INTEGER,               -- NULL = uploaded
    storage      TEXT NOT NULL,         -- 'library' | 'live'
    path         TEXT NOT NULL,         -- library-relative path, or path on the share
    orig_name    TEXT,
    file_size    INTEGER,
    file_mtime   REAL,
    width        INTEGER,
    height       INTEGER,
    taken_at     REAL,
    added_at     REAL NOT NULL,
    enabled      INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_photos_src_path ON photos(source_id, path);
CREATE INDEX IF NOT EXISTS idx_photos_sha ON photos(sha256);
"""

DEFAULT_SETTINGS = {
    "update_channel": "stable",  # stable = only versions promoted with push.ps1 -Promote; testing = every push
    # slideshow look
    "layout": "single",            # single | tile | mix
    "tile_grid": "3x2",            # tile layout: 2x2 | 3x2 | 3x3 | 4x3
    "interval_seconds": "12",
    "transition": "fade",          # fade | slide | kenburns | none   (single layout)
    "shuffle": "1",
    "fit": "contain",              # contain (center, whole photo) | cover (fill, crop) | stretch
    "show_clock": "1",             # time (and date) on/off
    "dual_clock": "0",
    "play_only": "",               # "" = all photos; "u:<album>" / "s:<source id>" / "s:<id>:<folder>"             # two labelled clocks instead of one
    "clock1_label": "New York", "clock1_tz": "America/New_York",  # only used when two clocks are on;
    "clock2_label": "London", "clock2_tz": "Europe/London",       # existing installs keep their own choice
    "show_splash": "1",            # logo intro when the slideshow opens
    "clock_24h": "0",
    "show_date": "1",
    "show_caption": "0",
    "clock_color": "auto",         # auto (follows the photo) | white | black
    "clock_backdrop": "0",         # soft dark pill behind the clock
    "panel_opacity": "0.85",       # settings pop-up opacity on the slideshow
    "include_uploads": "1",
    "albums_off": "[]",            # JSON list of upload albums hidden from the slideshow
    "raw_quality": "fast",         # camera RAW: fast (embedded preview) | best (full development)
    "raw_pairs": "jpeg",           # RAW+JPEG of the same shot: show the jpeg | raw
    # background music
    "music_on": "0", "music_playlist": "all", "music_shuffle": "1", "music_volume": "60", "music_fade": "3",
    # security
    "slideshow_pin_hash": "",      # empty = gear menu locked until a PIN is set in admin
    "allowlist_enforced": "1",     # slideshow port
    "admin_allowlist_enforced": "0",  # admin port (off = any IP, still password + 2FA)
    # admin appearance
    "login_wallpaper": "",         # file name in data/branding, empty = default background
    "login_dim": "35",             # % darkening over the wallpaper
    # updates
    "github_token_enc": "",        # read-only GitHub token (encrypted) for self-update over HTTPS
    "update_info": "",             # JSON from the last update check
    "update_check_hour": "3",      # daily automatic check at this local hour (0-23)
    "update_check_error": "",      # last automatic check error (shown as a badge)
}


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


_conn = None


def get_conn():
    global _conn
    if _conn is None:
        _conn = connect()
    return _conn


def _remove_casting_leftovers():
    """TV casting was removed in 2.1.0. Clean up what older versions left behind: saved TVs, the /32
    firewall rules made when a TV was paired, the stream setting, the TV stream folder and the Windows
    TV-discovery firewall rule. Safe to run on every start (does nothing once clean)."""
    import shutil
    if get_setting("casting_removed") == "1":
        return
    with tx() as c:
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tvs'").fetchone():
            ids = [r[0] for r in c.execute("SELECT rule_id FROM tvs WHERE rule_id IS NOT NULL")]
            for rid in ids:
                c.execute("DELETE FROM ip_rules WHERE id=?", (rid,))
            c.execute("DROP TABLE tvs")
            print(f"[cleanup] TV casting removed: {len(ids)} TV firewall rule(s) deleted", flush=True)
        c.execute("DELETE FROM settings WHERE key='tv_quality'")
    tv_dir = DATA_DIR / "tv"
    if tv_dir.exists():
        shutil.rmtree(tv_dir, ignore_errors=True)
    from . import system
    try:
        system.remove_discovery_firewall()
    except Exception as exc:
        print(f"[cleanup] firewall rule check skipped: {exc}", flush=True)
    set_setting("casting_removed", "1")


def close():
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


@contextmanager
def tx():
    """Serialised transaction on the shared connection."""
    with _lock:
        conn = get_conn()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def query(sql, params=()):
    with _lock:
        return [dict(r) for r in get_conn().execute(sql, params).fetchall()]


def query_one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


def _migrate(c):
    """Add columns introduced after v1.0.0 to existing databases."""
    # servers installed before update channels existed are the test VMs: keep them on every push
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='admins'").fetchone() \
            and c.execute("SELECT 1 FROM admins LIMIT 1").fetchone() \
            and not c.execute("SELECT 1 FROM settings WHERE key='update_channel'").fetchone():
        c.execute("INSERT INTO settings(key, value) VALUES ('update_channel', 'testing')")
    cols = {r[1] for r in c.execute("PRAGMA table_info(ip_rules)")}
    if "scope" not in cols:
        c.execute("ALTER TABLE ip_rules ADD COLUMN scope TEXT NOT NULL DEFAULT 'slideshow'")
    cols = {r[1] for r in c.execute("PRAGMA table_info(photos)")}
    if "album" not in cols:
        c.execute("ALTER TABLE photos ADD COLUMN album TEXT")
        c.execute("UPDATE photos SET album='Uploads' WHERE source_id IS NULL")
    c.execute("CREATE INDEX IF NOT EXISTS idx_photos_name ON photos(lower(orig_name))")
    cols = {r[1] for r in c.execute("PRAGMA table_info(sources)")}
    if "media" not in cols:
        c.execute("ALTER TABLE sources ADD COLUMN media TEXT NOT NULL DEFAULT 'photos'")
    cols = {r[1] for r in c.execute("PRAGMA table_info(photos)")}
    if "kind" not in cols:
        c.execute("ALTER TABLE photos ADD COLUMN kind TEXT NOT NULL DEFAULT 'photo'")
    cols = {r[1] for r in c.execute("PRAGMA table_info(admins)")}
    if "recovery_json" not in cols:
        c.execute("ALTER TABLE admins ADD COLUMN recovery_json TEXT")


def init():
    with tx() as c:
        c.executescript(SCHEMA)
        _migrate(c)
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
    from . import music
    music.init()
    _remove_casting_leftovers()


def get_setting(key):
    row = query_one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else DEFAULT_SETTINGS.get(key)


def set_setting(key, value):
    with tx() as c:
        c.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )


def log_event(ip, portal, event, detail=None):
    with tx() as c:
        c.execute(
            "INSERT INTO access_log(ts, ip, portal, event, detail) VALUES (?, ?, ?, ?, ?)",
            (time.time(), ip, portal, event, detail),
        )
        # keep the log bounded (~90 days)
        c.execute("DELETE FROM access_log WHERE ts < ?", (time.time() - 90 * 86400,))
