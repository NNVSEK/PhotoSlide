"""Pieces shared by the slideshow app and the admin app."""
import time

from fastapi import HTTPException, Request
import re as _re

from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__, db, photos
from .config import BASE_DIR

STATIC_DIR = BASE_DIR / "static"

SETTING_KEYS = {
    "layout": str,
    "tile_grid": str,
    "interval_seconds": int,
    "transition": str,
    "shuffle": bool,
    "fit": str,
    "show_clock": bool,
    "dual_clock": bool,
    "clock1_label": str,
    "clock1_tz": str,
    "clock2_label": str,
    "clock2_tz": str,
    "show_splash": bool,
    "clock_24h": bool,
    "show_date": bool,
    "show_caption": bool,
    "clock_color": str,
    "clock_backdrop": bool,
    "panel_opacity": float,
    "include_uploads": bool,
}
CHOICES = {
    "layout": {"single", "tile", "mix"},
    "tile_grid": {"2x2", "3x2", "3x3", "4x3"},
    "transition": {"fade", "slide", "kenburns", "none"},
    "fit": {"contain", "cover", "stretch"},
    "clock_color": {"auto", "white", "black"},
}


def public_settings():
    out = {}
    for k, typ in SETTING_KEYS.items():
        v = db.get_setting(k)
        if typ is bool:
            out[k] = v == "1"
        elif typ is int:
            out[k] = int(v)
        elif typ is float:
            out[k] = float(v)
        else:
            out[k] = v
    return out


def apply_settings(body: dict):
    for k, typ in SETTING_KEYS.items():
        if k not in body:
            continue
        v = body[k]
        if typ is bool:
            db.set_setting(k, "1" if v in (True, 1, "1", "true", "on") else "0")
        elif typ is int:
            iv = int(v)
            if k == "interval_seconds" and not 3 <= iv <= 3600:
                raise HTTPException(400, "interval must be 3-3600 seconds")
            db.set_setting(k, iv)
        elif typ is float:
            fv = float(v)
            if k == "panel_opacity" and not 0.3 <= fv <= 1.0:
                raise HTTPException(400, "opacity must be 0.3-1.0")
            db.set_setting(k, round(fv, 2))
        else:
            if k in CHOICES and v not in CHOICES[k]:
                raise HTTPException(400, f"invalid {k}")
            if k.endswith("_tz"):
                v = str(v).strip()
                if not valid_tz(v):
                    raise HTTPException(400, f"unknown time zone: {v} (use a name like America/Toronto or Asia/Kolkata)")
            if k.endswith("_label"):
                v = str(v).strip()[:12]
            db.set_setting(k, v)


# time zones offered for the dual clock (any valid IANA name is accepted)
COMMON_ZONES = [
    ("America/New_York", "Eastern - New York/Toronto"), ("America/Toronto", "Eastern - Toronto/Montreal"), ("America/Chicago", "Central - Chicago"),
    ("America/Denver", "Mountain - Denver"), ("America/Vancouver", "Pacific - Vancouver/Los Angeles"),
    ("America/Halifax", "Atlantic - Halifax"), ("UTC", "UTC"), ("Europe/London", "London"), ("Europe/Paris", "Paris/Berlin"),
    ("Asia/Dubai", "Dubai"), ("Asia/Kolkata", "India - IST"), ("Asia/Singapore", "Singapore"), ("Asia/Tokyo", "Tokyo"),
    ("Australia/Sydney", "Sydney"),
]


def valid_tz(name: str) -> bool:
    try:
        import zoneinfo
        zoneinfo.ZoneInfo(name)
        return bool(name)
    except Exception:
        return False


def photo_or_404(photo_id: int):
    p = db.query_one("SELECT * FROM photos WHERE id=?", (photo_id,))
    if not p:
        raise HTTPException(404, "not found")
    return p


def serve_rendition(photo_id: int, kind: str, w: int = 0, blur: bool = False):
    p = photo_or_404(photo_id)
    head = {"Cache-Control": "private, max-age=604800, immutable"}
    if kind == "display" and blur:
        path = photos.ensure_blur(p)
        if path:
            return FileResponse(path, media_type="image/jpeg", headers=head)
    elif kind == "display" and w and p.get("kind") != "gif":
        step = photos.snap_width(w)
        path = photos.ensure_sized(p, step) if step else None
        if path:
            return FileResponse(path, media_type="image/jpeg", headers=head)
    anim = kind == "display" and p.get("kind") == "gif"
    path = (photos.anim_file(p["sha256"]) if anim else photos.display_file(p["sha256"])) if kind == "display" \
        else photos.thumb_file(p["sha256"])
    if not path.exists() and not photos.ensure_renditions(p):
        raise HTTPException(404, "image unavailable")
    return FileResponse(
        path,
        media_type="image/gif" if anim else "image/jpeg",
        headers={"Cache-Control": "private, max-age=604800, immutable"},
    )


def playlist_payload():
    rows = photos.playlist()
    items = [
        {
            "id": r["id"],
            "src": f"/img/{r['id']}?v={r['sha256'][:12]}",
            "w": r["width"],
            "h": r["height"],
            "taken": r["taken_at"],
            "name": r["orig_name"],
            "gif": r.get("kind") == "gif",
        }
        for r in rows
    ]
    version = str(hash(tuple(i["src"] for i in items)))
    return {"version": version, "count": len(items), "items": items, "settings": public_settings(),
            "play_only": db.get_setting("play_only") or "", "zone_offsets": zone_offsets()}


def zone_offsets():
    """Current UTC offset (minutes) of the dual-clock zones, for browsers without Intl time zones (iOS 9)."""
    import datetime
    import zoneinfo
    out = {}
    for k in ("clock1_tz", "clock2_tz"):
        tz = db.get_setting(k)
        try:
            out[tz] = int(datetime.datetime.now(zoneinfo.ZoneInfo(tz)).utcoffset().total_seconds() // 60)
        except Exception:
            pass
    return out


def page(path):
    """Serve an HTML page with ?v=<version> on its own CSS/JS, so browsers fetch fresh files after an update."""
    html = path.read_text(encoding="utf-8")
    html = _re.sub(r'(/(?:static|shared)/[\w.-]+\.(?:js|css))"', rf'\1?v={__version__}"', html)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


class SecurityHeaders(BaseHTTPMiddleware):
    """Basic hardening headers + CSRF guard (state-changing API calls must carry X-PhotoSlide: 1)."""

    async def dispatch(self, request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            if request.headers.get("x-photoslide") != "1":
                return JSONResponse({"detail": "missing request header"}, status_code=403)
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] != request.headers.get("host", ""):
                return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith(("/static/", "/brand/", "/shared/")):
            resp.headers["Cache-Control"] = "no-cache"  # always revalidate (cheap 304) so updates show at once
        return resp


class RecentLogLimiter:
    """Avoid flooding the access log: one entry per (ip, event) per minute."""

    def __init__(self, seconds=60):
        self.seconds = seconds
        self.last = {}

    def should_log(self, key) -> bool:
        now = time.time()
        if now - self.last.get(key, 0) < self.seconds:
            return False
        self.last[key] = now
        if len(self.last) > 5000:
            self.last = {k: v for k, v in self.last.items() if now - v < self.seconds}
        return True
