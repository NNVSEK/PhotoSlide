"""The two web consoles: request guards, sign-in with 2FA, firewall and lock-out protection."""
import pyotp

from app import db
from conftest import LAN_IP, PASSWORD, TOTP_SECRET, sign_in


def test_security_headers(admin_client):
    r = admin_client.get("/api/time")
    assert r.status_code == 200
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_api_post_needs_request_header(admin_client):
    r = admin_client.post("/api/login", json={}, headers={"X-PhotoSlide": ""})
    assert r.status_code == 403


def test_cross_origin_post_refused(admin_client):
    r = admin_client.post("/api/login", json={}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_fresh_install_shows_setup(admin_client):
    assert admin_client.get("/api/me").json()["stage"] == "setup"


def test_setup_wizard_needs_the_setup_code(admin_client):
    from app import security
    admin_client.get("/api/me")  # creates the code
    r = admin_client.post("/api/setup", json={"code": "WRONG", "username": "admin", "password": PASSWORD})
    assert r.status_code == 401
    r = admin_client.post("/api/setup", json={"code": security.setup_code(), "username": "admin", "password": "weak"})
    assert r.status_code == 400
    r = admin_client.post("/api/setup", json={"code": security.setup_code(), "username": "admin", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["next"] == "enroll"
    r = admin_client.post("/api/setup", json={"code": "x", "username": "other", "password": PASSWORD})
    assert r.status_code == 409, "setup can only run once"


def test_sign_in_needs_password_and_2fa(admin_client, admin_user):
    assert admin_client.post("/api/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    r = admin_client.post("/api/login", json={"username": "admin", "password": PASSWORD})
    assert r.json()["next"] == "password"
    assert admin_client.get("/api/rules").status_code == 401, "no access before the 2FA code"
    assert admin_client.post("/api/2fa/verify", json={"code": "000000"}).status_code == 401
    assert admin_client.post("/api/2fa/verify", json={"code": pyotp.TOTP(TOTP_SECRET).now()}).status_code == 200
    assert admin_client.get("/api/rules").status_code == 200
    assert admin_client.get("/api/me").json()["stage"] == "full"


def test_session_cookie_is_locked_down(admin_client, admin_user):
    r = admin_client.post("/api/login", json={"username": "admin", "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "secure" in cookie


def test_repeated_wrong_passwords_lock_out(admin_client, admin_user):
    for _ in range(5):
        admin_client.post("/api/login", json={"username": "admin", "password": "wrong"})
    r = admin_client.post("/api/login", json={"username": "admin", "password": PASSWORD})
    assert r.status_code == 429, "even the right password waits during a lockout"


def test_slideshow_firewall(slideshow_client):
    assert slideshow_client.get("/").status_code == 200, "firewall off = open"
    db.set_setting("allowlist_enforced", "1")
    r = slideshow_client.get("/")
    assert r.status_code == 403 and LAN_IP in r.text, "blocked page shows the device's IP"
    assert slideshow_client.get("/api/music").status_code == 403
    with db.tx() as c:
        c.execute("INSERT INTO ip_rules(cidr, action, scope, label, enabled, created_at) "
                  "VALUES ('192.168.1.0/24','allow','slideshow','LAN',1,0)")
    assert slideshow_client.get("/").status_code == 200


def test_admin_cannot_lock_themselves_out(admin_client, admin_user):
    sign_in(admin_client)
    # Turning on the admin allowlist while this device isn't on it would lock the admin out: refused.
    r = admin_client.post("/api/firewall", json={"portal": "admin", "enforced": True})
    assert r.status_code >= 400
    assert db.get_setting("admin_allowlist_enforced") != "1"
    # Allow this device first, then it works.
    assert admin_client.post("/api/rules", json={"cidr": LAN_IP, "action": "allow", "scope": "admin"}).status_code == 200
    assert admin_client.post("/api/firewall", json={"portal": "admin", "enforced": True}).status_code == 200
    # Denying itself is refused too.
    r = admin_client.post("/api/rules", json={"cidr": "192.168.1.0/24", "action": "deny", "scope": "admin"})
    assert r.status_code >= 400


def test_rule_input_validation(admin_client, admin_user):
    sign_in(admin_client)
    assert admin_client.post("/api/rules", json={"cidr": "nonsense"}).status_code == 400
    assert admin_client.post("/api/rules", json={"cidr": "10.0.0.1", "scope": "everything"}).status_code == 400
