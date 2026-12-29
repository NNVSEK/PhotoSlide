"""Start Photo Slide for real (fresh data folder) and check that both consoles answer.

Used by the GitHub checks on Linux and Windows:  python tests/smoke.py
"""
import os
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def get(url, ctx=None):
    with urllib.request.urlopen(url, timeout=5, context=ctx) as r:
        return r.status, r.read().decode("utf-8", "replace")


def main():
    data = tempfile.mkdtemp(prefix="photoslide-smoke-")
    env = dict(os.environ, PHOTOSLIDE_DATA_DIR=data, PYTHONUNBUFFERED="1")
    log = open(Path(data) / "smoke.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # the admin console uses a self-signed certificate
    ok = {}
    try:
        deadline = time.time() + 60
        while time.time() < deadline and len(ok) < 2:
            if proc.poll() is not None:
                break
            for name, url, c in (("slideshow", "http://127.0.0.1:8080/", None),
                                 ("admin", "https://127.0.0.1:8443/api/me", ctx)):
                if name in ok:
                    continue
                try:
                    status, body = get(url, c)
                    if status == 200:
                        ok[name] = body
                except Exception:
                    pass
            time.sleep(1)
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
    print((Path(data) / "smoke.log").read_text(errors="replace")[-3000:])
    if "slideshow" not in ok or "admin" not in ok:
        sys.exit(f"FAILED: consoles that answered: {sorted(ok)}")
    if '"stage":"setup"' not in ok["admin"].replace(" ", ""):
        sys.exit("FAILED: a fresh install should start in setup mode")
    if not (Path(data) / "SETUP-CODE.txt").exists():
        sys.exit("FAILED: no setup code was created")
    print("OK: slideshow on 8080 and admin on 8443 both answer; fresh install is in setup mode.")


if __name__ == "__main__":
    main()
