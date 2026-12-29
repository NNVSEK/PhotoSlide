"""Shared test setup. Every test run uses a fresh, throw-away data folder (never the real data/)."""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_DATA = tempfile.mkdtemp(prefix="photoslide-test-")
os.environ["PHOTOSLIDE_DATA_DIR"] = _DATA

from app import db, security  # noqa: E402  (must come after the data folder is set)

db.init()

TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PASSWORD = "Test-Password-2026"
LAN_IP = "192.168.1.50"  # a normal (non-server) device on the network


def pytest_sessionfinish(session, exitstatus):
    try:
        db.close()
    except Exception:
        pass
    shutil.rmtree(_DATA, ignore_errors=True)


def _reset_tables():
    with db.tx() as c:
        for t in ("admins", "sessions", "ip_rules", "access_log"):
            try:
                c.execute(f"DELETE FROM {t}")
            except Exception:
                pass
    db.set_setting("allowlist_enforced", "0")
    db.set_setting("admin_allowlist_enforced", "0")
    for th in (security.login_throttle, security.ip_login_throttle, security.pin_throttle):
        th.fails.clear()
        th.locked.clear()
    security._used_codes.clear()


@pytest.fixture(autouse=True)
def clean_state():
    _reset_tables()
    yield


@pytest.fixture
def admin_user():
    with db.tx() as c:
        cur = c.execute(
            "INSERT INTO admins(username, password_hash, created_at, totp_secret, recovery_json) VALUES (?,?,?,?,?)",
            ("admin", security.hash_password(PASSWORD), time.time(), TOTP_SECRET, "[]"))
    return cur.lastrowid


def make_client(app_factory, ip):
    from starlette.testclient import TestClient
    return TestClient(app_factory(), base_url="https://testserver", client=(ip, 50000),
                      headers={"X-PhotoSlide": "1"})


@pytest.fixture
def admin_client():
    from app import admin_app
    return make_client(admin_app.create_app, LAN_IP)


@pytest.fixture
def slideshow_client():
    from app import slideshow_app
    return make_client(slideshow_app.create_app, LAN_IP)


def sign_in(client):
    """Password + 2FA, returns the client signed in with a full session."""
    import pyotp
    r = client.post("/api/login", json={"username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    r = client.post("/api/2fa/verify", json={"code": pyotp.TOTP(TOTP_SECRET).now()})
    assert r.status_code == 200, r.text
    return client
