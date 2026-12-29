"""Viewer app (default port 8080). Only IPs on the admin allowlist get in.

The gear menu (upload, slideshow settings) is unlocked with the slideshow PIN set in the admin console.
"""
import asyncio
import re
import secrets
import time

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from . import db, music, photos, security, uploads
from .common import (COMMON_ZONES, page, STATIC_DIR, RecentLogLimiter, SecurityHeaders, apply_settings, playlist_payload,
                     public_settings, serve_rendition)
from .config import CONFIG

UNLOCK_COOKIE = "ps_unlock"
UNLOCK_MINUTES = 15
_unlocks: dict[str, float] = {}  # token -> expiry
_blocked_log = RecentLogLimiter(60)

BLOCKED_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Photo Slide - not allowed</title>
<style>body{{background:#0b0d10;color:#e8e8e8;font:18px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;display:flex;
align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}}code{{font-size:28px;color:#7cc4ff}}</style>
</head><body><div><h1>This device is not allowed</h1><p>Your IP address is</p><p><code>{ip}</code></p>
<p>Ask the admin to allow it in the Photo Slide admin console &rarr; Firewall.</p></div></body></html>"""


def _music_file(track_id):
    t = db.query_one("SELECT * FROM tracks WHERE id=?", (track_id,))
    if not t:
        raise HTTPException(404, "not found")
    try:
        path, mt = music.file_for(t)
    except Exception as exc:
        raise HTTPException(404, f"track unavailable ({exc})"[:200])
    return FileResponse(path, media_type=mt, headers={"Cache-Control": "private, max-age=86400"})


def _music_cover(track_id):
    t = db.query_one("SELECT sha256, has_cover FROM tracks WHERE id=?", (track_id,))
    p = music.COVER_DIR / f"{t['sha256']}.jpg" if t else None
    if not p or not p.exists():
        raise HTTPException(404, "no cover")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=604800"})


class IPAllowlist(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        ip = security.client_ip(request)
        if not security.ip_allowed(ip, "slideshow"):
            if _blocked_log.should_log((ip, "blocked")):
                db.log_event(ip, "slideshow", "blocked", f"{request.method} {request.url.path}")
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": "IP not allowed", "ip": ip}, status_code=403)
            # The blocked page uses an inline style, so it relaxes the CSP for itself only.
            return HTMLResponse(BLOCKED_PAGE.format(ip=ip), status_code=403,
                                headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
        request.state.ip = ip
        return await call_next(request)


def create_app() -> FastAPI:
    app = FastAPI(title="PhotoSlide", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(IPAllowlist)  # added last = runs first
    app.mount("/static", StaticFiles(directory=STATIC_DIR / "slideshow"), name="static")
    app.mount("/brand", StaticFiles(directory=STATIC_DIR / "brand"), name="brand")
    app.mount("/shared", StaticFiles(directory=STATIC_DIR / "shared"), name="shared")

    def is_unlocked(request: Request) -> bool:
        tok = request.cookies.get(UNLOCK_COOKIE)
        exp = _unlocks.get(tok or "")
        if not exp or exp < time.time():
            _unlocks.pop(tok or "", None)
            return False
        return True

    def require_unlock(request: Request):
        if not is_unlocked(request):
            raise HTTPException(401, "locked")

    @app.get("/")
    def index():
        return page(STATIC_DIR / "slideshow" / "index.html")

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse({
            "name": "Photo Slide", "short_name": "Photo Slide", "display": "fullscreen",
            "background_color": "#000000", "theme_color": "#000000", "start_url": "/",
            "icons": [{"src": "/brand/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/brand/icon-512.png", "sizes": "512x512", "type": "image/png"}],
        }, media_type="application/manifest+json")

    @app.get("/api/playlist")
    def playlist():
        return playlist_payload()

    @app.get("/api/status")
    def status(request: Request):
        return {
            "unlocked": is_unlocked(request),
            "pin_set": bool(db.get_setting("slideshow_pin_hash")),
            "max_upload_mb": CONFIG["max_upload_mb"],
            "heic": photos.HEIF_OK,
        }

    @app.get("/img/{photo_id}")
    def img(photo_id: int, w: int = 0, blur: int = 0):
        return serve_rendition(photo_id, "display", w=max(0, min(w, 8000)), blur=bool(blur))

    @app.get("/thumb/{photo_id}")
    def thumb(photo_id: int):
        return serve_rendition(photo_id, "thumb")

    @app.post("/api/unlock")
    async def unlock(request: Request):
        ip = request.state.ip
        wait = security.pin_throttle.locked_for(ip)
        if wait:
            raise HTTPException(429, f"too many attempts, try again in {wait // 60 + 1} min")
        stored = db.get_setting("slideshow_pin_hash")
        if not stored:
            raise HTTPException(403, "no PIN set yet - set one in the admin console")
        body = await request.json()
        if not security.verify_password(str(body.get("pin", "")), stored):
            security.pin_throttle.fail(ip)
            db.log_event(ip, "slideshow", "pin_fail")
            raise HTTPException(401, "wrong PIN")
        security.pin_throttle.ok(ip)
        tok = secrets.token_urlsafe(24)
        now = time.time()
        for k in [k for k, v in _unlocks.items() if v < now]:
            _unlocks.pop(k, None)
        _unlocks[tok] = now + UNLOCK_MINUTES * 60
        db.log_event(ip, "slideshow", "unlocked")
        resp = JSONResponse({"ok": True, "minutes": UNLOCK_MINUTES})
        resp.set_cookie(UNLOCK_COOKIE, tok, max_age=UNLOCK_MINUTES * 60, httponly=True, samesite="strict")
        return resp

    @app.post("/api/lock")
    def lock(request: Request):
        _unlocks.pop(request.cookies.get(UNLOCK_COOKIE, ""), None)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(UNLOCK_COOKIE)
        return resp

    @app.get("/api/settings")
    def get_settings(request: Request):
        require_unlock(request)
        srcs = db.query("SELECT id, name, mode, enabled FROM sources ORDER BY name")
        counts = {r["source_id"]: r["n"] for r in db.query(
            "SELECT source_id, COUNT(*) AS n FROM photos GROUP BY source_id")}
        for s in srcs:
            s["photos"] = counts.get(s["id"], 0)
        import json as _j
        off = {a.lower() for a in _j.loads(db.get_setting("albums_off") or "[]")}
        albums = [{"album": a["album"], "photos": a["n"], "enabled": a["album"].lower() not in off}
                  for a in photos.upload_albums()]
        return {"settings": public_settings(), "sources": srcs, "uploads": counts.get(None, 0), "albums": albums,
                "zones": COMMON_ZONES}

    @app.post("/api/settings")
    async def save_settings(request: Request):
        require_unlock(request)
        body = await request.json()
        apply_settings(body)
        if isinstance(body.get("albums"), dict):
            import json as _j
            db.set_setting("albums_off", _j.dumps(sorted(a for a, on in body["albums"].items() if not on)))
        for sid, on in (body.get("sources") or {}).items():
            with db.tx() as c:
                c.execute("UPDATE sources SET enabled=? WHERE id=?", (1 if on else 0, int(sid)))
        return {"ok": True, "settings": public_settings()}

    # ---------------- background music
    @app.get("/api/music")
    def music_state():
        return {"settings": music.settings(), "queue": music.queue() if music.settings()["on"] else []}

    @app.get("/music/{track_id}")
    def music_file(track_id: int):
        return _music_file(track_id)

    @app.get("/music/{track_id}/cover")
    def music_cover(track_id: int):
        return _music_cover(track_id)

    @app.get("/api/music/options")
    def music_options(request: Request):
        require_unlock(request)
        return {"settings": music.settings(),
                "playlists": [{"id": "all", "name": "All music"}] + [{"id": str(p["id"]), "name": p["name"]} for p in
                                                                    db.query("SELECT id, name FROM playlists ORDER BY name")],
                "tracks": db.query_one("SELECT COUNT(*) AS n FROM tracks")["n"],
                "folders": [{"id": "folder:" + f["folder"], "name": f["folder"], "n": f["n"]} for f in music.folders()]}

    # ------------------------------------------------------------- album picker (behind the PIN)
    @app.get("/api/albums-menu")
    def albums_menu(request: Request):
        require_unlock(request)
        return {"current": db.get_setting("play_only") or "", "choices": photos.album_choices()}

    @app.post("/api/play-only")
    async def play_only(request: Request):
        require_unlock(request)
        try:
            photos.set_play_only((await request.json()).get("key", ""))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        db.log_event(security.client_ip(request), "slideshow", "album", db.get_setting("play_only") or "all photos")
        return {"ok": True, "current": db.get_setting("play_only") or ""}

    @app.post("/api/music/settings")
    async def music_save(request: Request):
        require_unlock(request)
        try:
            music.apply_settings(await request.json())
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"ok": True, "settings": music.settings()}

    @app.get("/api/upload/info")
    def upload_info(request: Request):
        require_unlock(request)
        return uploads.info()

    @app.post("/api/upload/check")
    async def upload_check(request: Request):
        require_unlock(request)
        return uploads.check(await request.json())

    @app.post("/api/upload")
    async def upload(request: Request, files: list[UploadFile] = File(...), album: str = Form(""), name: str = Form("")):
        require_unlock(request)
        return await uploads.receive(files, album, name.strip(), request.state.ip, "slideshow")

    @app.post("/api/upload/done")
    async def upload_done(request: Request):
        require_unlock(request)
        return uploads.log_summary(await request.json(), request.state.ip, "slideshow")

    return app
