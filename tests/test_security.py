"""Passwords, 2FA codes, throttling, IP rules, recovery codes, encryption."""
import json

import pyotp
import pytest

from app import db, security
from conftest import TOTP_SECRET


def test_password_hash_and_verify():
    h = security.hash_password("Correct-Horse-9")
    assert h.startswith("scrypt$")
    assert security.verify_password("Correct-Horse-9", h)
    assert not security.verify_password("correct-horse-9", h)
    assert not security.verify_password("anything", "not-a-hash")


def test_password_rules():
    assert security.password_problems("Good-Password-1") == []
    assert "at least 12 characters" in security.password_problems("Sh0rt-a")
    assert "a number" in security.password_problems("NoNumbersHere-x")
    assert "upper and lower case letters" in security.password_problems("all-lower-case-1")


def test_totp_accepts_current_code_once():
    code = pyotp.TOTP(TOTP_SECRET).now()
    assert security.verify_totp(TOTP_SECRET, code, 1)
    assert not security.verify_totp(TOTP_SECRET, code, 1), "the same code must not work twice (replay)"


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", None])
def test_totp_rejects_malformed(bad):
    assert not security.verify_totp(TOTP_SECRET, bad, 1)


def test_throttle_locks_after_limit():
    t = security.Throttle(limit=3, window=60, lockout=60)
    for _ in range(2):
        t.fail("k")
    assert t.locked_for("k") == 0
    t.fail("k")
    assert t.locked_for("k") > 0
    t.ok("k")
    assert t.locked_for("k") == 0


def test_normalise_cidr():
    assert security.normalise_cidr("192.168.1.20") == "192.168.1.20/32"
    assert security.normalise_cidr("192.168.1.7/24") == "192.168.1.0/24"
    with pytest.raises(ValueError):
        security.normalise_cidr("not an ip")


def test_server_itself_always_allowed():
    for portal in ("slideshow", "admin"):
        assert security.ip_allowed("127.0.0.1", portal, rules=[], enforced=True)
        assert security.ip_allowed("::1", portal, rules=[], enforced=True)


def test_firewall_off_allows_everyone():
    assert security.ip_allowed("203.0.113.9", "slideshow", rules=[], enforced=False)


def test_firewall_rules():
    rules = [
        {"cidr": "192.168.1.0/24", "action": "allow", "scope": "both"},
        {"cidr": "192.168.1.66/32", "action": "deny", "scope": "slideshow"},
        {"cidr": "10.0.0.0/8", "action": "allow", "scope": "admin"},
    ]
    allowed = lambda ip, portal: security.ip_allowed(ip, portal, rules=rules, enforced=True)  # noqa: E731
    assert allowed("192.168.1.50", "slideshow")
    assert allowed("192.168.1.50", "admin")
    assert not allowed("192.168.1.66", "slideshow"), "deny wins over allow"
    assert allowed("192.168.1.66", "admin"), "the deny rule only applies to the slideshow"
    assert allowed("10.1.2.3", "admin")
    assert not allowed("10.1.2.3", "slideshow"), "admin-only rule must not open the slideshow"
    assert not allowed("172.16.0.1", "slideshow"), "unlisted IPs are blocked"
    assert allowed("::ffff:192.168.1.50", "slideshow"), "IPv4-mapped IPv6 is matched as IPv4"
    assert not allowed("garbage", "slideshow")


def test_recovery_codes_work_once(admin_user):
    plain, hashed = security.new_recovery_codes()
    assert len(plain) == 10 and len(set(plain)) == 10
    with db.tx() as c:
        c.execute("UPDATE admins SET recovery_json=? WHERE id=?", (hashed, admin_user))
    a = db.query_one("SELECT * FROM admins WHERE id=?", (admin_user,))
    assert security.use_recovery_code(a, plain[0].lower().replace("-", ""))
    a = db.query_one("SELECT * FROM admins WHERE id=?", (admin_user,))
    assert security.recovery_left(a) == 9
    assert not security.use_recovery_code(a, plain[0]), "a used code must not work again"
    assert len(json.loads(a["recovery_json"])) == 9


def test_encrypt_round_trip():
    token = security.encrypt("share-password")
    assert token != "share-password"
    assert security.decrypt(token) == "share-password"


def test_setup_code():
    security.clear_setup_code()
    code = security.setup_code()
    assert security.check_setup_code(code)
    assert security.check_setup_code(code.lower())
    assert not security.check_setup_code("0000-0000-0000")
    security.clear_setup_code()
    assert not security.check_setup_code(code), "no setup code once it is cleared"
