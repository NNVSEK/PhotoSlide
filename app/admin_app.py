"""Admin console (default https://<host>:8443).

First run: a web setup wizard (protected by the one-time setup code printed by the installer and saved
in data/SETUP-CODE.txt) creates the admin, 2FA, recovery codes, PIN and first allow rule.
Afterwards: password + TOTP (or a one-time recovery code). Optional IP allowlist for this console too.
"""
import io
import re
import shutil
import sys
import time

import qrcode
import qrcode.image.svg
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__, backup, db, logs, music, photos, security, sources, system, timezone, updater, uploads
from .common import (COMMON_ZONES, page, STATIC_DIR, RecentLogLimiter, SecurityHeaders, apply_settings, public_settings,
                     serve_rendition)
from .config import BRANDING_DIR, CONFIG, DATA_DIR, LIBRARY_DIR

COOKIE = "ps_admin"
_pending_totp: dict[str, str] = {}  # session token hash -> secret awaiting confirmation
_blocked_log = RecentLogLimiter(60)

BLOCKED_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PhotoSlide Admin - not allowed</title><style>body{{background:#0b0d10;color:#e8e8e8;font:18px/1.5 system-ui,sans-serif;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}}code{{font-size:26px;color:#7cc4ff}}</style>
</head><body><div><h1>Admin console: this IP is not allowed</h1><p><code>{ip}</code></p>
<p>Use an allowed device, or on the server run:<br><code style="font-size:16px">python -m app.cli firewall admin off</code></p></div></body></html>"""


class AdminIPAllowlist(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        ip = security.client_ip(request)
        if not security.ip_allowed(ip, "admin"):
            if _blocked_log.should_log((ip, "admin")):
                db.log_event(ip, "admin", "blocked", f"{request.method} {request.url.path}")
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": "IP not allowed", "ip": ip}, status_code=403)
            return HTMLResponse(BLOCKED_PAGE.format(ip=ip), status_code=403,
                                headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
        return await call_next(request)


def has_admin() -> bool:
    return bool(db.query_one("SELECT 1 AS x FROM admins"))


def create_app() -> FastAPI:
    app = FastAPI(title="PhotoSlide Admin", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(AdminIPAllowlist)
    app.mount("/static", StaticFiles(directory=STATIC_DIR / "admin"), name="static")
    app.mount("/brand", StaticFiles(directory=STATIC_DIR / "brand"), name="brand")
    app.mount("/shared", StaticFiles(directory=STATIC_DIR / "shared"), name="shared")
    secure_cookie = bool(CONFIG["admin_https"])

    def set_cookie(resp, token, minutes=None):
        resp.set_cookie(COOKIE, token, httponly=True, secure=secure_cookie, samesite="strict",
                        max_age=(minutes * 60) if minutes else CONFIG["session_hours"] * 3600)

    def ip_of(request: Request):
        return security.client_ip(request)

    def session(request: Request, stage: str = "full"):
        s = security.get_session(request.cookies.get(COOKIE))
        if not s or s["stage"] != stage:
            raise HTTPException(401, "not signed in")
        return s

    def admin(request: Request):
        return session(request, "full")

    # ------------------------------------------------------------- pages / public
    @app.get("/")
    def index():
        return page(STATIC_DIR / "admin" / "index.html")

    @app.get("/api/time")
    def server_time():
        """Lets the sign-in page warn when the server clock is off (2FA codes then fail)."""
        return {"epoch": time.time()}

    @app.get("/login-bg")
    def login_bg():
        name = db.get_setting("login_wallpaper")
        path = BRANDING_DIR / name if name else None
        if not path or not path.exists():
            raise HTTPException(404, "no wallpaper")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})

    @app.get("/api/me")
    def me(request: Request):
        branding = {"wallpaper": bool(db.get_setting("login_wallpaper")), "dim": int(db.get_setting("login_dim"))}
        if not has_admin():
            security.setup_code()  # make sure one exists
            return {"stage": "setup", "branding": branding}
        s = security.get_session(request.cookies.get(COOKIE))
        if not s:
            return {"stage": "signed_out", "branding": branding}
        a = db.query_one("SELECT username FROM admins WHERE id=?", (s["admin_id"],))
        return {"stage": s["stage"], "username": a["username"] if a else None, "branding": branding}

    # ------------------------------------------------------------- first-run setup
    @app.post("/api/setup")
    async def setup(request: Request):
        ip = ip_of(request)
        if has_admin():
            raise HTTPException(409, "Setup is already done")
        wait = security.ip_login_throttle.locked_for(ip)
        if wait:
            raise HTTPException(429, f"Too many attempts. Try again in {wait // 60 + 1} min.")
        body = await request.json()
        if not security.check_setup_code(str(body.get("code", ""))):
            security.ip_login_throttle.fail(ip)
            db.log_event(ip, "admin", "setup_code_fail")
            raise HTTPException(401, "Wrong setup code - see data/SETUP-CODE.txt or the installer output")
        username = str(body.get("username", "")).strip()
        if not (3 <= len(username) <= 40) or not username.replace(".", "").replace("_", "").replace("-", "").isalnum():
            raise HTTPException(400, "Username: 3-40 letters, numbers, . _ -")
        pw = str(body.get("password", ""))
        probs = security.password_problems(pw)
        if probs:
            raise HTTPException(400, "Password needs " + ", ".join(probs))
        with db.tx() as c:
            cur = c.execute("INSERT INTO admins(username, password_hash, created_at) VALUES (?,?,?)",
                            (username, security.hash_password(pw), time.time()))
            aid = cur.lastrowid
        security.clear_setup_code()
        db.log_event(ip, "admin", "setup_admin_created", username)
        token = security.create_session(aid, "enroll", ip, minutes=30)
        resp = JSONResponse({"next": "enroll"})
        set_cookie(resp, token, 30)
        return resp

    # ------------------------------------------------------------- sign in
    @app.post("/api/login")
    async def login(request: Request):
        ip = ip_of(request)
        body = await request.json()
        username = str(body.get("username", "")).strip()
        key = f"{ip}|{username.lower()}"
        wait = max(security.login_throttle.locked_for(key), security.ip_login_throttle.locked_for(ip))
        if wait:
            raise HTTPException(429, f"Too many attempts. Try again in {wait // 60 + 1} min.")
        a = db.query_one("SELECT * FROM admins WHERE username=? COLLATE NOCASE", (username,))
        if not a or not security.verify_password(str(body.get("password", "")), a["password_hash"]):
            security.login_throttle.fail(key)
            security.ip_login_throttle.fail(ip)
            db.log_event(ip, "admin", "login_fail", username[:64])
            raise HTTPException(401, "Wrong username or password")
        security.login_throttle.ok(key)
        stage = "enroll" if not a["totp_secret"] else "password"
        token = security.create_session(a["id"], stage, ip, minutes=10)
        resp = JSONResponse({"next": stage})
        set_cookie(resp, token, 10)
        return resp

    @app.get("/api/2fa/enroll")
    def enroll_start(request: Request):
        s = session(request, "enroll")
        a = db.query_one("SELECT username FROM admins WHERE id=?", (s["admin_id"],))
        secret = _pending_totp.get(s["token_hash"]) or security.new_totp_secret()
        _pending_totp[s["token_hash"]] = secret
        uri = security.totp_uri(secret, a["username"])
        img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=10)
        buf = io.BytesIO()
        img.save(buf)
        return {"secret": secret, "uri": uri, "qr_svg": buf.getvalue().decode()}

    @app.post("/api/2fa/enroll")
    async def enroll_finish(request: Request):
        s = session(request, "enroll")
        secret = _pending_totp.get(s["token_hash"])
        body = await request.json()
        if not secret or not security.verify_totp(secret, str(body.get("code", "")), s["admin_id"]):
            db.log_event(ip_of(request), "admin", "totp_fail", "enrolment")
            raise HTTPException(401, "Code did not match. Check the clock warning above and try the next code.")
        plain, hashed = security.new_recovery_codes()
        with db.tx() as c:
            c.execute("UPDATE admins SET totp_secret=?, recovery_json=? WHERE id=?", (secret, hashed, s["admin_id"]))
        _pending_totp.pop(s["token_hash"], None)
        return _upgrade(request, s, {"recovery_codes": plain})

    @app.post("/api/2fa/verify")
    async def verify(request: Request):
        ip = ip_of(request)
        s = session(request, "password")
        key = f"totp|{s['admin_id']}"
        wait = security.login_throttle.locked_for(key)
        if wait:
            raise HTTPException(429, f"Too many attempts. Try again in {wait // 60 + 1} min.")
        a = db.query_one("SELECT * FROM admins WHERE id=?", (s["admin_id"],))
        body = await request.json()
        code = str(body.get("code", "")).strip()
        ok = security.verify_totp(a["totp_secret"], code, a["id"])
        used_recovery = False
        if not ok and any(ch.isalpha() for ch in code):
            ok = used_recovery = security.use_recovery_code(a, code)
        if not ok:
            security.login_throttle.fail(key)
            db.log_event(ip, "admin", "totp_fail", a["username"])
            raise HTTPException(401, "Wrong code")
        security.login_throttle.ok(key)
        if used_recovery:
            db.log_event(ip, "admin", "recovery_code_used", f"{security.recovery_left(a) - 1} left")
        return _upgrade(request, s)

    def _upgrade(request, s, extra=None):
        ip = ip_of(request)
        security.delete_session(request.cookies.get(COOKIE))
        token = security.create_session(s["admin_id"], "full", ip)
        db.log_event(ip, "admin", "login_ok")
        resp = JSONResponse({"next": "full", **(extra or {})})
        set_cookie(resp, token)
        return resp

    @app.post("/api/logout")
    def logout(request: Request):
        security.delete_session(request.cookies.get(COOKIE))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE)
        return resp

    # ------------------------------------------------------------- account
    @app.get("/api/account")
    def account(s=Depends(admin)):
        a = db.query_one("SELECT * FROM admins WHERE id=?", (s["admin_id"],))
        return {"username": a["username"], "recovery_left": security.recovery_left(a)}

    @app.post("/api/account/password")
    async def change_password(request: Request, s=Depends(admin)):
        body = await request.json()
        a = db.query_one("SELECT * FROM admins WHERE id=?", (s["admin_id"],))
        if not security.verify_password(str(body.get("current", "")), a["password_hash"]):
            raise HTTPException(400, "Current password is wrong")
        new = str(body.get("new", ""))
        probs = security.password_problems(new)
        if probs:
            raise HTTPException(400, "Password needs " + ", ".join(probs))
        with db.tx() as c:
            c.execute("UPDATE admins SET password_hash=? WHERE id=?", (security.hash_password(new), a["id"]))
        security.delete_all_sessions(a["id"])
        db.log_event(ip_of(request), "admin", "password_changed", a["username"])
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE)
        return resp

    @app.post("/api/account/recovery-codes")
    async def regen_recovery(request: Request, s=Depends(admin)):
        body = await request.json()
        a = db.query_one("SELECT * FROM admins WHERE id=?", (s["admin_id"],))
        if not security.verify_totp(a["totp_secret"], str(body.get("code", "")), a["id"]):
            raise HTTPException(401, "Enter a current 6-digit code from your authenticator")
        plain, hashed = security.new_recovery_codes()
        with db.tx() as c:
            c.execute("UPDATE admins SET recovery_json=? WHERE id=?", (hashed, a["id"]))
        db.log_event(ip_of(request), "admin", "recovery_codes_regenerated")
        return {"recovery_codes": plain}

    # ------------------------------------------------------------- dashboard
    @app.get("/api/status")
    def status(request: Request, s=Depends(admin)):
        total = db.query_one("SELECT COUNT(*) AS n FROM photos")["n"]
        uploads = db.query_one("SELECT COUNT(*) AS n FROM photos WHERE source_id IS NULL")["n"]
        lib_bytes = sum(f.stat().st_size for f in LIBRARY_DIR.rglob("*") if f.is_file())
        du = shutil.disk_usage(DATA_DIR)
        day_ago = time.time() - 86400
        blocked_24h = db.query_one(
            "SELECT COUNT(*) AS n FROM access_log WHERE event='blocked' AND ts>?", (day_ago,))["n"]
        return {
            "version": __version__,
            "photos": total, "uploads": uploads,
            "sources": db.query_one("SELECT COUNT(*) AS n FROM sources")["n"],
            "library_mb": round(lib_bytes / 1048576, 1),
            "disk_free_gb": round(du.free / 1073741824, 1),
            "slideshow_urls": [f"http://{ip}:{CONFIG['slideshow_port']}/" for ip in security.local_ips()
                               if not ip.startswith("127.") and ":" not in ip],
            "your_ip": ip_of(request),
            "allowlist_enforced": db.get_setting("allowlist_enforced") == "1",
            "admin_allowlist_enforced": db.get_setting("admin_allowlist_enforced") == "1",
            "rules": db.query_one("SELECT COUNT(*) AS n FROM ip_rules WHERE enabled=1")["n"],
            "blocked_24h": blocked_24h,
            "pin_set": bool(db.get_setting("slideshow_pin_hash")),
            "heic": photos.HEIF_OK,
            "server_epoch": time.time(),
            "update": _update_summary(),
        }

    def _update_summary():
        import json as _j
        try:
            info = _j.loads(db.get_setting("update_info") or "{}")
        except Exception:
            info = {}
        try:
            err = _j.loads(db.get_setting("update_check_error") or "null")
        except Exception:
            err = None
        commit = ""
        try:
            commit = backup._commit()[:7]
        except Exception:
            pass
        return {"available": bool(info.get("available")), "remote_version": info.get("remote_version"),
                "last_check": info.get("last_check"), "error": err, "commit": commit}

    # ------------------------------------------------------------- firewall (both consoles)
    def _guard_admin_lockout(request, rules=None, enforced=None):
        """Refuse a change that would lock the current admin out of this console."""
        ip = ip_of(request)
        if not security.ip_allowed(ip, "admin", rules=rules, enforced=enforced):
            raise HTTPException(400, f"That change would block your own IP ({ip}) from the admin console. "
                                     f"Add an allow rule for it (scope Admin or Both) first.")

    def _rules_after(change):
        rules = db.query("SELECT id, cidr, action, scope, enabled FROM ip_rules")
        rules = change(rules)
        return [r for r in rules if r["enabled"]]

    @app.get("/api/rules")
    def rules(s=Depends(admin)):
        return db.query("SELECT * FROM ip_rules ORDER BY action DESC, id")

    @app.get("/api/rules/host")
    def host_rules(s=Depends(admin)):
        return sorted(security.host_ips(), key=lambda x: (":" in x, x))

    @app.post("/api/rules")
    async def add_rule(request: Request, s=Depends(admin)):
        body = await request.json()
        try:
            cidr = security.normalise_cidr(str(body.get("cidr", "")))
        except ValueError:
            raise HTTPException(400, "Enter an IP (192.168.1.50) or a range (192.168.1.0/24)")
        action = body.get("action", "allow")
        scope = body.get("scope", "slideshow")
        if action not in ("allow", "deny") or scope not in ("slideshow", "admin", "both"):
            raise HTTPException(400, "invalid action or scope")
        if db.query_one("SELECT 1 AS x FROM ip_rules WHERE cidr=? AND action=? AND scope=?", (cidr, action, scope)):
            raise HTTPException(400, "That rule already exists")
        if action == "deny" and scope in ("admin", "both"):
            new = {"id": 0, "cidr": cidr, "action": action, "scope": scope, "enabled": 1}
            _guard_admin_lockout(request, rules=_rules_after(lambda rs: rs + [new]))
        with db.tx() as c:
            c.execute("INSERT INTO ip_rules(cidr, action, scope, label, enabled, created_at) VALUES (?,?,?,?,1,?)",
                      (cidr, action, scope, str(body.get("label", ""))[:80], time.time()))
        db.log_event(ip_of(request), "admin", "rule_added", f"{action} {cidr} ({scope})")
        return {"ok": True, "cidr": cidr}

    @app.patch("/api/rules/{rule_id}")
    async def edit_rule(rule_id: int, request: Request, s=Depends(admin)):
        body = await request.json()
        if "enabled" in body or "scope" in body:
            def change(rs):
                for r in rs:
                    if r["id"] == rule_id:
                        if "enabled" in body:
                            r["enabled"] = 1 if body["enabled"] else 0
                        if "scope" in body:
                            r["scope"] = body["scope"]
                return rs
            _guard_admin_lockout(request, rules=_rules_after(change))
        with db.tx() as c:
            if "enabled" in body:
                c.execute("UPDATE ip_rules SET enabled=? WHERE id=?", (1 if body["enabled"] else 0, rule_id))
            if "label" in body:
                c.execute("UPDATE ip_rules SET label=? WHERE id=?", (str(body["label"])[:80], rule_id))
            if "scope" in body and body["scope"] in ("slideshow", "admin", "both"):
                c.execute("UPDATE ip_rules SET scope=? WHERE id=?", (body["scope"], rule_id))
        return {"ok": True}

    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: int, request: Request, s=Depends(admin)):
        _guard_admin_lockout(request, rules=_rules_after(lambda rs: [r for r in rs if r["id"] != rule_id]))
        r = db.query_one("SELECT * FROM ip_rules WHERE id=?", (rule_id,))
        with db.tx() as c:
            c.execute("DELETE FROM ip_rules WHERE id=?", (rule_id,))
        if r:
            db.log_event(ip_of(request), "admin", "rule_deleted", f"{r['action']} {r['cidr']} ({r['scope']})")
        return {"ok": True}

    @app.post("/api/firewall")
    async def firewall_mode(request: Request, s=Depends(admin)):
        body = await request.json()
        portal = body.get("portal", "slideshow")
        if portal not in ("slideshow", "admin"):
            raise HTTPException(400, "portal must be slideshow or admin")
        on = bool(body.get("enforced", True))
        if portal == "admin" and on:
            _guard_admin_lockout(request, enforced=True)
        db.set_setting(security.ENFORCE_KEY[portal], "1" if on else "0")
        db.log_event(ip_of(request), "admin", f"{portal}_allowlist_" + ("on" if on else "off"))
        return {"ok": True}

    @app.get("/api/blocked")
    def blocked(s=Depends(admin)):
        rows = db.query(
            """SELECT ip, portal, COUNT(*) AS hits, MAX(ts) AS last FROM access_log
               WHERE event='blocked' AND ts > ?
               GROUP BY ip, portal ORDER BY last DESC LIMIT 50""",
            (time.time() - 7 * 86400,),
        )
        return [r for r in rows if not security.ip_allowed(r["ip"], r["portal"])]

    @app.get("/api/log")
    def access_log(limit: int = 200, s=Depends(admin)):
        return db.query("SELECT * FROM access_log ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 1000),))

    # ------------------------------------------------------------- system diagnostics
    @app.get("/api/system")
    async def system_info(s=Depends(admin)):
        clock, fw = await run_in_threadpool(lambda: (system.clock_info(), system.firewall_info()))
        return {"summary": system.summary(), "clock": clock, "firewall": fw, "version": __version__}

    @app.get("/api/system/timezone")
    async def tz_info(s=Depends(admin)):
        cur = await run_in_threadpool(timezone.current)
        out = {"current": cur}
        if cur["is_default"]:
            out["suggestion"] = await run_in_threadpool(timezone.suggest)
        return out

    @app.get("/api/system/timezones")
    async def tz_list(s=Depends(admin)):
        return await run_in_threadpool(timezone.available)

    @app.post("/api/system/timezone")
    async def tz_set(request: Request, s=Depends(admin)):
        body = await request.json()
        try:
            cur = await run_in_threadpool(timezone.apply, str(body.get("id", "")))
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc))
        db.log_event(ip_of(request), "admin", "timezone_set", cur["id"])
        return {"ok": True, "current": cur}

    @app.get("/api/system/log")
    def system_log(lines: int = 300, s=Depends(admin)):
        return {"text": logs.tail(min(max(lines, 20), 3000)), "file": str(logs.LOG_FILE)}

    @app.get("/api/system/log/download")
    def system_log_download(s=Depends(admin)):
        if not logs.LOG_FILE.exists():
            raise HTTPException(404, "no log yet")
        return FileResponse(logs.LOG_FILE, media_type="text/plain", filename="photoslide.log")

    @app.post("/api/system/repair-firewall")
    async def repair_fw(request: Request, s=Depends(admin)):
        res = await run_in_threadpool(system.repair_windows_firewall)
        db.log_event(ip_of(request), "admin", "os_firewall_repair", "ok" if res.get("ok") else "failed")
        return res

    @app.post("/api/system/resync-clock")
    async def resync(request: Request, s=Depends(admin)):
        res = await run_in_threadpool(system.resync_clock)
        db.log_event(ip_of(request), "admin", "clock_resync", "ok" if res.get("ok") else "failed")
        return res

    # ------------------------------------------------------------- updates & backups
    @app.get("/api/update")
    async def update_status(s=Depends(admin)):
        return await run_in_threadpool(updater.status)

    @app.post("/api/update/check")
    async def update_check(request: Request, s=Depends(admin)):
        try:
            res = await run_in_threadpool(updater.check)
            db.set_setting("update_check_error", "")
            return {"ok": True, **res}
        except Exception as exc:
            msg = str(exc)
            if "Authentication" in msg or "could not read Username" in msg or "403" in msg or "404" in msg:
                msg += "  - add or renew the GitHub token below."
            return {"ok": False, "error": msg[:600]}

    @app.post("/api/update/install")
    async def update_install(request: Request, s=Depends(admin)):
        body = await request.json()
        a = db.query_one("SELECT * FROM admins WHERE id=?", (s["admin_id"],))
        if not security.verify_totp(a["totp_secret"], str(body.get("code", "")), a["id"]):
            raise HTTPException(401, "Enter a current 6-digit code from your authenticator")
        go_back = bool(body.get("go_back"))
        db.log_event(ip_of(request), "admin", "update_started", "go back to stable" if go_back else None)
        try:
            updater.start_install(go_back)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc))
        return {"ok": True}

    @app.post("/api/update/token")
    async def update_token(request: Request, s=Depends(admin)):
        body = await request.json()
        tok = str(body.get("token", "")).strip()
        if not re.fullmatch(r"(github_pat_|ghp_|gho_|ghs_)[A-Za-z0-9_]{20,255}", tok):
            raise HTTPException(400, "That doesn't look like a GitHub token (github_pat_… or ghp_…)")
        db.set_setting("github_token_enc", security.encrypt(tok))
        db.log_event(ip_of(request), "admin", "github_token_set")
        return {"ok": True}

    @app.delete("/api/update/token")
    def update_token_clear(request: Request, s=Depends(admin)):
        db.set_setting("github_token_enc", "")
        db.log_event(ip_of(request), "admin", "github_token_removed")
        return {"ok": True}

    @app.get("/api/backups")
    def backups(s=Depends(admin)):
        return backup.list_backups()

    @app.post("/api/backups")
    async def backup_now(request: Request, s=Depends(admin)):
        p = await run_in_threadpool(backup.create_backup, "manual")
        db.log_event(ip_of(request), "admin", "backup_created", p.name)
        return {"ok": True, "name": p.name}

    @app.get("/api/backups/{name}")
    def backup_download(name: str, request: Request, s=Depends(admin)):
        try:
            p = backup.backup_path(name)
        except (ValueError, FileNotFoundError):
            raise HTTPException(404, "not found")
        db.log_event(ip_of(request), "admin", "backup_downloaded", name)
        return FileResponse(p, media_type="application/zip", filename=name)

    @app.delete("/api/backups/{name}")
    def backup_delete(name: str, request: Request, s=Depends(admin)):
        try:
            backup.backup_path(name).unlink()
        except (ValueError, FileNotFoundError):
            raise HTTPException(404, "not found")
        db.log_event(ip_of(request), "admin", "backup_deleted", name)
        return {"ok": True}

    # ------------------------------------------------------------- slideshow settings & PIN & branding
    @app.get("/api/settings")
    def get_settings(s=Depends(admin)):
        return {"settings": public_settings(), "pin_set": bool(db.get_setting("slideshow_pin_hash")),
                "raw_quality": db.get_setting("raw_quality"), "raw_pairs": db.get_setting("raw_pairs"),
                "login_wallpaper": bool(db.get_setting("login_wallpaper")),
                "login_dim": int(db.get_setting("login_dim")), "zones": COMMON_ZONES}

    @app.post("/api/settings")
    async def save_settings(request: Request, s=Depends(admin)):
        body = await request.json()
        apply_settings(body)
        if body.get("raw_quality") in ("fast", "best"):
            db.set_setting("raw_quality", body["raw_quality"])
        if body.get("raw_pairs") in ("jpeg", "raw"):
            db.set_setting("raw_pairs", body["raw_pairs"])
        if "login_dim" in body:
            d = int(body["login_dim"])
            if not 0 <= d <= 90:
                raise HTTPException(400, "dim must be 0-90")
            db.set_setting("login_dim", d)
        return {"ok": True, "settings": public_settings()}

    @app.post("/api/update/channel")
    async def update_channel(request: Request, s=Depends(admin)):
        ch = str((await request.json()).get("channel", ""))
        if ch not in updater.CHANNELS:
            raise HTTPException(400, "channel must be testing or stable")
        db.set_setting("update_channel", ch)
        db.set_setting("update_info", "")  # the old result was for the other channel
        try:
            return {"ok": True, **updater.check()}
        except Exception as exc:
            return {"ok": True, "error": str(exc)[:300]}

    @app.post("/api/update/check-hour")
    async def update_check_hour(request: Request, s=Depends(admin)):
        body = await request.json()
        h = int(body.get("hour", 3))
        if not 0 <= h <= 23:
            raise HTTPException(400, "hour must be 0-23")
        db.set_setting("update_check_hour", h)
        return {"ok": True}

    @app.post("/api/branding/wallpaper")
    async def set_wallpaper(request: Request, file: UploadFile = File(...), s=Depends(admin)):
        data = await file.read(40 * 1024 * 1024 + 1)
        if len(data) > 40 * 1024 * 1024:
            raise HTTPException(400, "Image too large (max 40 MB)")

        def render():
            img = Image.open(io.BytesIO(data))
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((2560, 2560), Image.LANCZOS)
            name = f"login-{int(time.time())}.jpg"
            img.save(BRANDING_DIR / name, "JPEG", quality=85, optimize=True, progressive=True)
            return name

        try:
            name = await run_in_threadpool(render)
        except Exception:
            raise HTTPException(400, "Not a supported image")
        old = db.get_setting("login_wallpaper")
        db.set_setting("login_wallpaper", name)
        if old and old != name:
            (BRANDING_DIR / old).unlink(missing_ok=True)
        db.log_event(ip_of(request), "admin", "login_wallpaper_set")
        return {"ok": True}

    @app.delete("/api/branding/wallpaper")
    def clear_wallpaper(request: Request, s=Depends(admin)):
        old = db.get_setting("login_wallpaper")
        db.set_setting("login_wallpaper", "")
        if old:
            (BRANDING_DIR / old).unlink(missing_ok=True)
        return {"ok": True}

    @app.post("/api/pin")
    async def set_pin(request: Request, s=Depends(admin)):
        body = await request.json()
        pin = str(body.get("pin", "")).strip()
        if pin == "":
            db.set_setting("slideshow_pin_hash", "")
            db.log_event(ip_of(request), "admin", "pin_cleared")
            return {"ok": True, "pin_set": False}
        if not (pin.isdigit() and 4 <= len(pin) <= 12):
            raise HTTPException(400, "PIN must be 4-12 digits")
        db.set_setting("slideshow_pin_hash", security.hash_password(pin))
        db.log_event(ip_of(request), "admin", "pin_set")
        return {"ok": True, "pin_set": True}

    # ------------------------------------------------------------- sources
    def _source_from_body(body, existing=None):
        kind = body.get("kind", existing["kind"] if existing else "local")
        mode = body.get("mode", existing["mode"] if existing else "import")
        if kind not in ("local", "smb") or mode not in ("import", "live"):
            raise HTTPException(400, "invalid kind or mode")
        path = str(body.get("path", existing["path"] if existing else "")).strip()
        if not path:
            raise HTTPException(400, "path is required")
        src = {
            "id": existing["id"] if existing else None,
            "name": str(body.get("name") or (existing["name"] if existing else path))[:80],
            "kind": kind, "mode": mode, "path": path,
            "username": (str(body.get("username", "")).strip() or None) if kind == "smb" else None,
            "password_enc": existing["password_enc"] if existing else None,
            "recursive": 1 if body.get("recursive", existing["recursive"] if existing else 1) else 0,
            "scan_minutes": int(body.get("scan_minutes", existing["scan_minutes"] if existing else 30)),
            "enabled": 1 if body.get("enabled", existing["enabled"] if existing else 1) else 0,
            "media": (existing["media"] if existing else (body.get("media") if body.get("media") in ("photos", "music") else "photos")),
        }
        if kind == "smb":
            try:
                sources.parse_unc(path)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
            if body.get("password"):
                src["password_enc"] = security.encrypt(str(body["password"]))
        else:
            src["password_enc"] = None
        return src

    def _public_source(r):
        r = dict(r)
        r["has_password"] = bool(r.pop("password_enc", None))  # the password itself never leaves the server
        table = "tracks" if (r.get("media") or "photos") == "music" else "photos"
        r["photos"] = db.query_one(f"SELECT COUNT(*) AS n FROM {table} WHERE source_id=?", (r["id"],))["n"]
        r["progress"] = sources.progress(r["id"])
        return r

    @app.get("/api/sources")
    def list_sources(s=Depends(admin)):
        return [_public_source(r) for r in db.query("SELECT * FROM sources ORDER BY name")]

    @app.post("/api/sources/test")
    async def test_source(request: Request, s=Depends(admin)):
        body = await request.json()
        existing = db.query_one("SELECT * FROM sources WHERE id=?", (int(body["id"]),)) if body.get("id") else None
        src = _source_from_body(body, existing)
        try:
            return await run_in_threadpool(sources.test_source, src)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:400]}

    @app.post("/api/sources")
    async def add_source(request: Request, s=Depends(admin)):
        src = _source_from_body(await request.json())
        with db.tx() as c:
            cur = c.execute(
                """INSERT INTO sources(name, kind, mode, path, username, password_enc, recursive,
                                       scan_minutes, enabled, created_at, media) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (src["name"], src["kind"], src["mode"], src["path"], src["username"], src["password_enc"],
                 src["recursive"], src["scan_minutes"], src["enabled"], time.time(), src["media"]))
            sid = cur.lastrowid
        db.log_event(ip_of(request), "admin", "source_added", src["name"])
        sources.scan_async(sid)
        return {"ok": True, "id": sid}

    @app.put("/api/sources/{source_id}")
    async def edit_source(source_id: int, request: Request, s=Depends(admin)):
        existing = db.query_one("SELECT * FROM sources WHERE id=?", (source_id,))
        if not existing:
            raise HTTPException(404, "not found")
        src = _source_from_body(await request.json(), existing)
        if src["mode"] != existing["mode"]:
            raise HTTPException(400, "Mode can't be changed - delete the source and add it again")
        with db.tx() as c:
            c.execute(
                """UPDATE sources SET name=?, kind=?, path=?, username=?, password_enc=?, recursive=?,
                                      scan_minutes=?, enabled=? WHERE id=?""",
                (src["name"], src["kind"], src["path"], src["username"], src["password_enc"], src["recursive"],
                 src["scan_minutes"], src["enabled"], source_id))
        return {"ok": True}

    @app.post("/api/sources/{source_id}/scan")
    def scan_now(source_id: int, s=Depends(admin)):
        sources.scan_async(source_id)
        return {"ok": True}

    @app.delete("/api/sources/{source_id}")
    def delete_source(source_id: int, request: Request, s=Depends(admin)):
        src = db.query_one("SELECT * FROM sources WHERE id=?", (source_id,))
        if not src:
            raise HTTPException(404, "not found")
        for p in db.query("SELECT id FROM photos WHERE source_id=?", (source_id,)):
            photos.delete_photo(p["id"])
        for t in db.query("SELECT id FROM tracks WHERE source_id=?", (source_id,)):
            music.delete_track(t["id"])
        shutil.rmtree(music.MUSIC_DIR / "sources" / str(source_id), ignore_errors=True)
        shutil.rmtree(LIBRARY_DIR / "sources" / str(source_id), ignore_errors=True)
        with db.tx() as c:
            c.execute("DELETE FROM sources WHERE id=?", (source_id,))
        db.log_event(ip_of(request), "admin", "source_deleted", src["name"])
        return {"ok": True}

    # ------------------------------------------------------------- photos
    @app.get("/api/photos")
    def list_photos(page: int = 1, per_page: int = 60, source: str = "all", album: str = "", s=Depends(admin)):
        per_page = min(max(per_page, 1), 200)
        where, params = "1=1", []
        if source == "uploads":
            where = "p.source_id IS NULL"
        elif source.isdigit():
            where, params = "p.source_id=?", [int(source)]
        if album:
            where += " AND p.source_id IS NULL AND COALESCE(p.album,'Uploads')=?"
            params.append(album)
        total = db.query_one(f"SELECT COUNT(*) AS n FROM photos p WHERE {where}", params)["n"]
        rows = db.query(
            f"""SELECT p.id, p.orig_name, p.album, p.width, p.height, p.taken_at, p.added_at, p.enabled, p.storage,
                       p.source_id, p.file_size, s.name AS source_name
                FROM photos p LEFT JOIN sources s ON s.id=p.source_id WHERE {where}
                ORDER BY p.added_at DESC, p.id DESC LIMIT ? OFFSET ?""",
            params + [per_page, (max(page, 1) - 1) * per_page])
        return {"total": total, "page": page, "per_page": per_page, "items": rows}

    @app.patch("/api/photos/{photo_id}")
    async def toggle_photo(photo_id: int, request: Request, s=Depends(admin)):
        body = await request.json()
        with db.tx() as c:
            c.execute("UPDATE photos SET enabled=? WHERE id=?", (1 if body.get("enabled") else 0, photo_id))
        return {"ok": True}

    @app.delete("/api/photos/{photo_id}")
    def remove_photo(photo_id: int, s=Depends(admin)):
        if not photos.delete_photo(photo_id):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @app.get("/api/upload/info")
    def upload_info(s=Depends(admin)):
        return uploads.info()

    @app.post("/api/upload/check")
    async def upload_check(request: Request, s=Depends(admin)):
        return uploads.check(await request.json())

    @app.post("/api/upload")
    async def upload(request: Request, files: list[UploadFile] = File(...), album: str = Form(""),
                     name: str = Form(""), s=Depends(admin)):
        return await uploads.receive(files, album, name.strip(), ip_of(request), "admin")

    @app.post("/api/upload/done")
    async def upload_done(request: Request, s=Depends(admin)):
        return uploads.log_summary(await request.json(), ip_of(request), "admin")

    # ------------------------------------------------------------- music
    @app.get("/api/music/upload/info")
    def music_upload_info(s=Depends(admin)):
        return uploads.music_info()

    @app.post("/api/music/upload/check")
    async def music_upload_check(request: Request, s=Depends(admin)):
        return uploads.music_check(await request.json())

    @app.post("/api/music/upload")
    async def music_upload(request: Request, files: list[UploadFile] = File(...), album: str = Form(""),
                           name: str = Form(""), s=Depends(admin)):
        return await uploads.music_receive(files, album, name.strip(), ip_of(request), "admin")

    @app.post("/api/music/upload/done")
    async def music_upload_done(request: Request, s=Depends(admin)):
        return uploads.log_summary(await request.json(), ip_of(request), "admin")

    @app.get("/api/music/tracks")
    def music_tracks(q: str = "", playlist: str = "", s=Depends(admin)):
        sql = """SELECT t.id, t.title, t.artist, t.album, t.folder, t.duration, t.orig_name, t.has_cover, t.source_id,
                        s.name AS source_name FROM tracks t LEFT JOIN sources s ON s.id=t.source_id"""
        args, where = [], []
        if playlist.isdigit():
            sql += " JOIN playlist_tracks p ON p.track_id=t.id AND p.playlist_id=?"
            args.append(int(playlist))
        if q:
            where.append("(t.title LIKE ? OR t.artist LIKE ? OR t.album LIKE ? OR t.folder LIKE ?)")
            args += [f"%{q}%"] * 4
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY t.folder, t.album, t.title LIMIT 2000"
        return db.query(sql, args)

    @app.delete("/api/music/tracks/{track_id}")
    def music_delete(track_id: int, s=Depends(admin)):
        if not music.delete_track(track_id):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @app.get("/api/music/playlists")
    def music_playlists(s=Depends(admin)):
        return db.query("""SELECT p.id, p.name, COUNT(pt.track_id) AS n FROM playlists p
                           LEFT JOIN playlist_tracks pt ON pt.playlist_id=p.id GROUP BY p.id ORDER BY p.name""")

    @app.post("/api/music/playlists")
    async def music_playlist_new(request: Request, s=Depends(admin)):
        name = str((await request.json()).get("name", "")).strip()[:80]
        if not name:
            raise HTTPException(400, "name required")
        with db.tx() as c:
            pid = c.execute("INSERT INTO playlists(name) VALUES (?)", (name,)).lastrowid
        return {"ok": True, "id": pid}

    @app.delete("/api/music/playlists/{pl_id}")
    def music_playlist_del(pl_id: int, s=Depends(admin)):
        with db.tx() as c:
            c.execute("DELETE FROM playlist_tracks WHERE playlist_id=?", (pl_id,))
            c.execute("DELETE FROM playlists WHERE id=?", (pl_id,))
        if db.get_setting("music_playlist") == str(pl_id):
            db.set_setting("music_playlist", "all")
        return {"ok": True}

    @app.post("/api/music/playlists/{pl_id}/tracks")
    async def music_playlist_edit(pl_id: int, request: Request, s=Depends(admin)):
        body = await request.json()
        if not db.query_one("SELECT 1 AS x FROM playlists WHERE id=?", (pl_id,)):
            raise HTTPException(404, "playlist not found")
        with db.tx() as c:
            pos = (c.execute("SELECT COALESCE(MAX(pos),0) FROM playlist_tracks WHERE playlist_id=?", (pl_id,)).fetchone()[0])
            for tid in body.get("add") or []:
                pos += 1
                c.execute("INSERT OR IGNORE INTO playlist_tracks(playlist_id, track_id, pos) VALUES (?,?,?)", (pl_id, int(tid), pos))
            for tid in body.get("remove") or []:
                c.execute("DELETE FROM playlist_tracks WHERE playlist_id=? AND track_id=?", (pl_id, int(tid)))
        return {"ok": True}

    @app.get("/api/music/settings")
    def music_settings_get(s=Depends(admin)):
        return music.settings()

    @app.post("/api/music/settings")
    async def music_settings_set(request: Request, s=Depends(admin)):
        try:
            music.apply_settings(await request.json())
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"ok": True, "settings": music.settings()}

    @app.get("/music/{track_id}")
    def music_file_admin(track_id: int, s=Depends(admin)):
        from .slideshow_app import _music_file
        return _music_file(track_id)

    @app.get("/music/{track_id}/cover")
    def music_cover_admin(track_id: int, s=Depends(admin)):
        from .slideshow_app import _music_cover
        return _music_cover(track_id)

    @app.get("/api/albums")
    def albums(s=Depends(admin)):
        return photos.upload_albums()

    @app.get("/img/{photo_id}")
    def img(photo_id: int, w: int = 0, blur: int = 0, s=Depends(admin)):
        return serve_rendition(photo_id, "display", w=max(0, min(w, 8000)), blur=bool(blur))

    @app.get("/thumb/{photo_id}")
    def thumb(photo_id: int, s=Depends(admin)):
        return serve_rendition(photo_id, "thumb")

    return app
