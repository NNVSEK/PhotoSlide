"""Self-update from GitHub with backup, health check and automatic rollback.

Flow (Install from the admin console, confirmed with a 2FA code):
  1. back up settings (backup.create_backup("pre-update"))
  2. git merge --ff-only origin/<branch>      (data/ is git-ignored, so it is never touched)
  3. pip install -r requirements.txt
  4. test-import the new code in a separate Python process -> on failure: roll back, keep running
  5. write data/update-pending.json and restart
  6. on start-up the new version runs; once both servers are up it marks itself healthy.
     If it crashes on start (twice), main.py rolls back the code + database and restarts.
"""
import base64
import datetime
import json
import os
import re
import socket
import shutil
import subprocess
import sys
import threading
import time

from . import __version__, backup, db, security
from .config import BASE_DIR, DATA_DIR

PENDING = DATA_DIR / "update-pending.json"
LAST = DATA_DIR / "update-last.json"
_NO_WINDOW = 0x08000000 if sys.platform.startswith("win") else 0
_lock = threading.Lock()
job = {"running": False, "step": "", "log": [], "ok": None}
restart_callback = None   # set by main.py: stops both servers and re-launches


# ------------------------------------------------------------------ git helpers
def _git_exe():
    """git on PATH, or the standard Git for Windows location (a SYSTEM task started before Git was
    installed doesn't see the new PATH until the next reboot)."""
    found = shutil.which("git")
    if found:
        return found
    for p in (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files (x86)\Git\cmd\git.exe"):
        if os.path.exists(p):
            return p
    return None


def _token():
    enc = db.get_setting("github_token_enc")
    try:
        return security.decrypt(enc) if enc else ""
    except Exception:
        return ""


def _git(*args, timeout=120, auth=False):
    cmd = [_git_exe() or "git", "-c", f"safe.directory={BASE_DIR.as_posix()}", "-c", "credential.helper=",
           "-c", "core.fileMode=false"]  # chmod +x on the scripts is not a "local change"
    tok = _token() if auth else ""
    if tok:
        basic = base64.b64encode(f"x-access-token:{tok}".encode()).decode()
        cmd += ["-c", f"http.https://github.com/.extraheader=Authorization: Basic {basic}"]
    cmd += list(args)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_SSH_COMMAND=os.environ.get("GIT_SSH_COMMAND", "ssh -o BatchMode=yes"))
    p = subprocess.run(cmd, cwd=BASE_DIR, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, env=env, creationflags=_NO_WINDOW)  # git output is UTF-8, not the Windows code page
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    if tok:
        out = out.replace(tok, "***")
    if p.returncode != 0:
        raise RuntimeError(out or f"git {' '.join(args)} failed")
    return (p.stdout or "").strip()


def _safe_remote(url):
    return re.sub(r"//[^/@]+@", "//", url or "")


def git_available():
    return _git_exe() is not None and (BASE_DIR / ".git").exists()


def _branch():
    try:
        b = _git("rev-parse", "--abbrev-ref", "HEAD")
        return b if b != "HEAD" else "main"
    except Exception:
        return "main"


CHANNELS = ("testing", "stable")
STABLE_TAG = "stable"


def channel():
    c = db.get_setting("update_channel") or "stable"
    return c if c in CHANNELS else "stable"


_AUTH_ERR = re.compile(r"auth|401|403|could not read username|invalid credentials|bad credentials", re.I)


def _fetch(*refspecs):
    """git fetch with the saved token. If the token is rejected (e.g. expired), retry without it:
    the repository is public, so updates keep working even when an old token runs out."""
    args = ("fetch", "--quiet", "--force", "origin", *refspecs)
    try:
        return _git(*args, timeout=90, auth=True)
    except RuntimeError as exc:
        if _token() and _AUTH_ERR.search(str(exc)):
            print("[update] the saved GitHub token was refused; fetching without it", flush=True)
            return _git(*args, timeout=90, auth=False)
        raise


def _fetch_target():
    """Fetch from GitHub and return the git ref this server should be on, or None if its channel has nothing yet.
    testing = the newest push on the branch; stable = the commit tagged 'stable' by push.ps1 -Promote.
    "+" refspecs: the branch may have been replaced (history rewritten), not only moved forward."""
    br = _branch()
    _fetch(f"+refs/heads/{br}:refs/remotes/origin/{br}")
    if channel() == "testing":
        return f"origin/{br}"
    try:  # the tag moves on every promote, so force-update the local copy
        _fetch(f"+refs/tags/{STABLE_TAG}:refs/tags/{STABLE_TAG}")
        return _git("rev-parse", f"refs/tags/{STABLE_TAG}^{{commit}}")
    except Exception:
        return None


def _related(ref):
    """False when GitHub's history was replaced (no common commit with what this server runs)."""
    try:
        _git("merge-base", "HEAD", ref)
        return True
    except RuntimeError:
        return False


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_json(path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ------------------------------------------------------------------ status / check
def status():
    st = {"version": __version__, "git": git_available(), "token_set": bool(db.get_setting("github_token_enc")),
          "job": dict(job, log=job["log"][-30:]), "last_result": _read_json(LAST),
          "last_check": None, "available": None, "pending": PENDING.exists(),
          "check_hour": int(db.get_setting("update_check_hour") or 3), "channel": channel(),
          "hostname": socket.gethostname(), "platform": "Windows" if sys.platform == "win32" else "Linux"}
    info = db.get_setting("update_info")
    if info:
        try:
            st.update(json.loads(info))
        except Exception:
            pass
    if st["git"]:
        try:
            st["commit"] = _git("rev-parse", "--short", "HEAD")
            st["branch"] = _branch()
            st["remote"] = _safe_remote(_git("remote", "get-url", "origin"))
            st["https_remote"] = st["remote"].startswith("https://")
            st["dirty"] = [l[3:] for l in _git("status", "--porcelain", "--untracked-files=no").splitlines()]
        except Exception as exc:
            st["git_error"] = str(exc)[:300]
    return st


def check():
    if not git_available():
        raise RuntimeError("This copy isn't a git clone (or git isn't installed), so it can't update itself.")
    ref = _fetch_target()
    if ref is None:  # stable channel, nothing promoted yet
        info = {"last_check": time.time(), "available": False, "behind": 0, "ahead": 0, "remote_version": __version__,
                "commits": [], "notes": "", "channel": "stable", "no_stable": True}
        db.set_setting("update_info", json.dumps(info))
        return info
    if not _related(ref):
        return _check_replaced(ref)
    behind = int(_git("rev-list", "--count", f"HEAD..{ref}") or 0)
    ahead = int(_git("rev-list", "--count", f"{ref}..HEAD") or 0)
    commits = _git("log", "--format=%h %s", "-n", "20", f"HEAD..{ref}").splitlines() if behind else []
    remote_version, notes = __version__, ""
    if behind:
        m = re.search(r'__version__\s*=\s*"([^"]+)"', _git("show", f"{ref}:app/__init__.py"))
        remote_version = m.group(1) if m else "?"
        try:
            cl = _git("show", f"{ref}:CHANGELOG.md")
            parts = re.split(r"(?m)^## ", cl)
            notes = ("## " + parts[1]).strip()[:4000] if len(parts) > 1 else ""
        except Exception:
            pass
    info = {"last_check": time.time(), "available": bool(behind), "behind": behind, "ahead": ahead,
            "remote_version": remote_version, "commits": commits, "notes": notes, "channel": channel(), "no_stable": False}
    if behind and ahead:  # e.g. switched from testing to stable while on a build that was never promoted
        info.update(available=False, diverged=True)
    # On the Stable channel but running a newer testing build: offer "Go back to stable"
    if channel() == "stable" and ahead:
        m = re.search(r'__version__\s*=\s*"([^"]+)"', _git("show", f"{ref}:app/__init__.py"))
        info.update(can_go_back=True, stable_version=m.group(1) if m else "?")
    db.set_setting("update_info", json.dumps(info))
    return info


def _version_and_notes(ref):
    m = re.search(r'__version__\s*=\s*"([^"]+)"', _git("show", f"{ref}:app/__init__.py"))
    notes = ""
    try:
        parts = re.split(r"(?m)^## ", _git("show", f"{ref}:CHANGELOG.md"))
        notes = ("## " + parts[1]).strip()[:4000] if len(parts) > 1 else ""
    except Exception:
        pass
    return (m.group(1) if m else "?"), notes


def _check_replaced(ref):
    """GitHub's history was replaced (e.g. cleaned up before going public). Offer the new history as one
    update; installing it switches this server over with the usual backup, 2FA and automatic rollback."""
    same = _git("rev-parse", "HEAD^{tree}") == _git("rev-parse", f"{ref}^{{tree}}")
    remote_version, notes = _version_and_notes(ref)
    info = {"last_check": time.time(), "available": True, "behind": 1, "ahead": 0, "history_replaced": True,
            "remote_version": remote_version, "notes": notes, "channel": channel(), "no_stable": False,
            "commits": [_git("log", "-1", "--format=%h %s", ref) + "  (GitHub history was replaced"
                        + (" - same files as now)" if same else ")")]}
    db.set_setting("update_info", json.dumps(info))
    return info


def _seconds_until_hour(hour):
    now = datetime.datetime.now()
    nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += datetime.timedelta(days=1)
    return (nxt - now).total_seconds()


def auto_check_loop(stop: threading.Event):
    """Check once ~2 minutes after start-up, then every day at update_check_hour (local time).
    It only ever CHECKS; installing always needs the admin's click + 2FA code."""
    wait = 120
    while not stop.wait(wait):
        try:
            if git_available():
                check()
                db.set_setting("update_check_error", "")
        except Exception as exc:
            msg = str(exc)[:300]
            print(f"[update] automatic check failed: {msg}")
            try:
                db.set_setting("update_check_error", json.dumps({"time": time.time(), "message": msg}))
            except Exception:
                pass
        try:
            hour = min(max(int(db.get_setting("update_check_hour") or 3), 0), 23)
        except Exception:
            hour = 3
        wait = max(60, _seconds_until_hour(hour))


# ------------------------------------------------------------------ install
def _log(msg):
    stamp = datetime.datetime.now().strftime("%H:%M:%S")
    job["log"].append(f"{stamp}  {msg}")
    job["step"] = msg
    print(f"[update] {msg}")


def _reapply_lean(target):
    """Use the NEW release's pattern list for the lean server checkout before merging it."""
    from . import checkout
    try:
        if checkout.running_as_service():
            txt = _git("show", f"{target}:deploy/sparse-{checkout.OS_NAME}.txt")
            _log(f"Server file list: {checkout.apply(txt + chr(10))}")
    except Exception as exc:
        _log(f"Server file list unchanged ({str(exc)[:120]})")


def _pip():
    p = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(BASE_DIR / "requirements.txt")],
                       cwd=BASE_DIR, capture_output=True, text=True, timeout=900, creationflags=_NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("pip install failed: " + (p.stderr or p.stdout)[-600:])


def _self_test():
    code = ("import app.main, app.admin_app, app.slideshow_app; "
            "app.admin_app.create_app(); app.slideshow_app.create_app(); print('ok')")
    p = subprocess.run([sys.executable, "-c", code], cwd=BASE_DIR, capture_output=True, text=True, timeout=120,
                       env=dict(os.environ, PHOTOSLIDE_DATA_DIR=str(DATA_DIR)), creationflags=_NO_WINDOW)
    if p.returncode != 0 or "ok" not in p.stdout:
        raise RuntimeError("new version failed its self-test: " + (p.stderr or p.stdout)[-800:])


def start_install(go_back=False):
    if not _lock.acquire(blocking=False):
        raise RuntimeError("An update is already running")
    job.update(running=True, step="starting", log=[], ok=None)
    threading.Thread(target=_install, args=(go_back,), daemon=True, name="updater").start()


def _install(go_back=False):
    prev = None
    try:
        _log(f"Checking GitHub ({channel()} channel)…")
        info = check()
        if go_back:
            if not info.get("can_go_back"):
                raise RuntimeError("Nothing to go back to: this server already runs the stable version "
                                   "(going back is only offered on the Stable channel).")
            info["remote_version"] = info.get("stable_version", "?")
        elif info.get("diverged"):
            raise RuntimeError("This server runs a testing build that isn't part of the stable line; "
                               "it will update when a newer version is promoted to stable.")
        if not go_back and not info["behind"]:
            _log("Already up to date.")
            job["ok"] = True
            return
        dirty = [l for l in _git("status", "--porcelain", "--untracked-files=no").splitlines()]
        if dirty:
            raise RuntimeError("Local code files were changed on this server, so the update was stopped: "
                               + ", ".join(l[3:] for l in dirty[:5]))
        _log("Backing up settings and database…")
        bk = backup.create_backup("pre-update")
        _log(f"Backup saved: {bk.name}")
        prev = _git("rev-parse", "HEAD")
        target = _git("rev-parse", _fetch_target())
        if info.get("history_replaced") and not go_back:
            if _related(target):
                raise RuntimeError("GitHub changed while checking - click Check now and try again.")
            _log(f"GitHub's history was replaced; switching {prev[:7]} (v{__version__}) → {target[:7]} (v{info['remote_version']})…")
            _reapply_lean(target)
            _git("reset", "--hard", target)  # same safety as a normal update: backup above, rollback below
        elif go_back:
            _log(f"Going back to the stable version: {prev[:7]} (v{__version__}) → {target[:7]} (v{info['remote_version']})…")
            _reapply_lean(target)
            _git("reset", "--hard", target)  # database changes are add-only, so the older version runs on it
        else:
            _log(f"Updating code {prev[:7]} → {target[:7]} (v{info['remote_version']})…")
            _reapply_lean(target)
            _git("merge", "--ff-only", target)
        _log("Installing Python packages…")
        _pip()
        _log("Testing the new version…")
        _self_test()
        _write_json(PENDING, {"prev": prev, "target": target, "backup": bk.name, "attempts": 0,
                              "from_version": __version__, "to_version": info["remote_version"], "started": time.time()})
        _log("Restarting Photo Slide…")
        job["ok"] = True
        if restart_callback:
            threading.Timer(1.0, restart_callback).start()
    except Exception as exc:
        job["ok"] = False
        _log(f"FAILED: {exc}")
        if prev:
            try:
                _git("reset", "--hard", prev)
                _pip()
                _log(f"Rolled back to {prev[:7]} - nothing changed, Photo Slide keeps running.")
            except Exception as exc2:
                _log(f"Rollback problem: {exc2}")
        _write_json(LAST, {"ok": False, "time": time.time(), "message": str(exc)[:500]})
    finally:
        job["running"] = False
        _lock.release()


# ------------------------------------------------------------------ start-up hooks (called from main.py)
def startup_guard():
    """Before the servers start. Returns True if a rollback happened (caller must re-launch)."""
    p = _read_json(PENDING)
    if not p:
        return False
    p["attempts"] = p.get("attempts", 0) + 1
    _write_json(PENDING, p)
    if p["attempts"] > 2:
        rollback(p, "the new version did not start")
        return True
    return False


def rollback(p, reason):
    print(f"[update] ROLLING BACK to {p['prev'][:7]}: {reason}")
    try:
        _git("reset", "--hard", p["prev"])
        try:
            _pip()
        except Exception as exc:
            print(f"[update] pip during rollback: {exc}")
        bk = backup.BACKUP_DIR / p["backup"]
        if bk.exists():
            backup.restore_backup(bk)
        msg = f"Update to v{p.get('to_version')} failed ({reason}); rolled back to v{p.get('from_version')}."
        _write_json(LAST, {"ok": False, "time": time.time(), "message": msg})
    finally:
        PENDING.unlink(missing_ok=True)


def mark_healthy():
    p = _read_json(PENDING)
    if p:
        PENDING.unlink(missing_ok=True)
        _write_json(LAST, {"ok": True, "time": time.time(),
                           "message": f"Updated from v{p.get('from_version')} to v{__version__}."})
        try:
            db.set_setting("update_info", json.dumps({"last_check": time.time(), "available": False, "behind": 0,
                                                      "remote_version": __version__, "commits": [], "notes": ""}))
        except Exception:
            pass
        print(f"[update] v{__version__} is healthy")


def pending():
    return _read_json(PENDING)
