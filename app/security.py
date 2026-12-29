"""Passwords, TOTP, sessions, IP rules, rate limiting, secret encryption, TLS cert."""
import base64
import datetime
import hashlib
import hmac
import ipaddress
import secrets
import socket
import threading
import time

import pyotp
from cryptography.fernet import Fernet

from . import db
from .config import CERT_DIR, CONFIG, KEY_PATH

# ---------------------------------------------------------------- passwords
_SCRYPT = dict(n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$%s$%s" % (base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), **_SCRYPT)
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except Exception:
        return False


def password_problems(pw: str):
    probs = []
    if len(pw) < 12:
        probs.append("at least 12 characters")
    if pw.lower() == pw or pw.upper() == pw:
        probs.append("upper and lower case letters")
    if not any(ch.isdigit() for ch in pw):
        probs.append("a number")
    return probs


# ---------------------------------------------------------------- TOTP
def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="PhotoSlide")


_used_codes = {}  # (admin_id, code) -> expiry ; blocks replay of a code inside its window


def verify_totp(secret: str, code: str, admin_id: int) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return False
    if not pyotp.TOTP(secret).verify(code, valid_window=1):
        return False
    now = time.time()
    for k in [k for k, exp in _used_codes.items() if exp < now]:
        _used_codes.pop(k, None)
    if (admin_id, code) in _used_codes:
        return False
    _used_codes[(admin_id, code)] = now + 120
    return True


# ---------------------------------------------------------------- sessions
def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(admin_id: int, stage: str, ip: str, minutes: int = None) -> str:
    token = secrets.token_urlsafe(32)
    life = (minutes * 60) if minutes else CONFIG["session_hours"] * 3600
    now = time.time()
    with db.tx() as c:
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        c.execute(
            "INSERT INTO sessions(token_hash, admin_id, stage, ip, created_at, expires_at) VALUES (?,?,?,?,?,?)",
            (_h(token), admin_id, stage, ip, now, now + life),
        )
    return token


def get_session(token: str):
    if not token:
        return None
    row = db.query_one("SELECT * FROM sessions WHERE token_hash=?", (_h(token),))
    if not row or row["expires_at"] < time.time():
        return None
    return row


def delete_session(token: str):
    if token:
        with db.tx() as c:
            c.execute("DELETE FROM sessions WHERE token_hash=?", (_h(token),))


def delete_all_sessions(admin_id: int):
    with db.tx() as c:
        c.execute("DELETE FROM sessions WHERE admin_id=?", (admin_id,))


# ---------------------------------------------------------------- rate limiting
class Throttle:
    """Lock a key out after `limit` failures inside `window` seconds, for `lockout` seconds."""

    def __init__(self, limit=5, window=900, lockout=900):
        self.limit, self.window, self.lockout = limit, window, lockout
        self.fails = {}
        self.locked = {}
        self.lock = threading.Lock()

    def locked_for(self, key) -> int:
        with self.lock:
            until = self.locked.get(key, 0)
            return max(0, int(until - time.time()))

    def fail(self, key):
        now = time.time()
        with self.lock:
            lst = [t for t in self.fails.get(key, []) if t > now - self.window]
            lst.append(now)
            self.fails[key] = lst
            if len(lst) >= self.limit:
                self.locked[key] = now + self.lockout
                self.fails[key] = []

    def ok(self, key):
        with self.lock:
            self.fails.pop(key, None)
            self.locked.pop(key, None)


login_throttle = Throttle(limit=5, window=900, lockout=900)
ip_login_throttle = Throttle(limit=20, window=900, lockout=900)  # any username, per IP
pin_throttle = Throttle(limit=5, window=600, lockout=600)


# ---------------------------------------------------------------- IP rules
def normalise_cidr(text: str) -> str:
    """Accepts '192.168.1.20', '192.168.1.0/24', '10.0.0.0/8', '::1'. Raises ValueError."""
    text = text.strip()
    net = ipaddress.ip_network(text, strict=False)
    return str(net)


def _ip(addr: str):
    ip = ipaddress.ip_address(addr)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip


ENFORCE_KEY = {"slideshow": "allowlist_enforced", "admin": "admin_allowlist_enforced"}


def ip_allowed(addr: str, portal: str = "slideshow", rules=None, enforced=None) -> bool:
    """Allowlist check for one console. Loopback (the server itself) is always allowed.

    A rule applies to a console when its scope is that console or 'both'. Deny rules win.
    `rules` / `enforced` let callers test a change before saving it (lock-out protection).
    """
    try:
        ip = _ip(addr)
    except ValueError:
        return False
    if ip.is_loopback or str(ip) in host_ips():
        return True  # the server itself is always allowed (both consoles), so it can never be locked out
    if enforced is None:
        enforced = db.get_setting(ENFORCE_KEY[portal]) == "1"
    if not enforced:
        return True
    if rules is None:
        rules = db.query("SELECT cidr, action, scope FROM ip_rules WHERE enabled=1")
    allowed = False
    for r in rules:
        if r.get("scope", "slideshow") not in (portal, "both"):
            continue
        try:
            net = ipaddress.ip_network(r["cidr"], strict=False)
        except ValueError:
            continue
        if ip.version == net.version and ip in net:
            if r["action"] == "deny":
                return False
            allowed = True
    return allowed


def client_ip(request) -> str:
    if CONFIG.get("trust_proxy_headers"):
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "0.0.0.0"


# ---------------------------------------------------------------- recovery codes
def new_recovery_codes(n=10):
    """Returns (plain_codes, json_of_hashes). Codes look like 7KQ2-M9XD."""
    import json

    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    plain = ["".join(secrets.choice(alphabet) for _ in range(4)) + "-" +
             "".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(n)]
    return plain, json.dumps([hash_password(c) for c in plain])


def use_recovery_code(admin: dict, code: str) -> bool:
    """Consumes a matching recovery code. Returns True on success."""
    import json

    code = (code or "").strip().upper().replace(" ", "")
    if len(code) == 8:
        code = code[:4] + "-" + code[4:]
    if len(code) != 9 or not admin.get("recovery_json"):
        return False
    hashes = json.loads(admin["recovery_json"])
    for h in hashes:
        if verify_password(code, h):
            hashes.remove(h)
            with db.tx() as c:
                c.execute("UPDATE admins SET recovery_json=? WHERE id=?", (json.dumps(hashes), admin["id"]))
            return True
    return False


def recovery_left(admin: dict) -> int:
    import json

    return len(json.loads(admin["recovery_json"])) if admin.get("recovery_json") else 0


# ---------------------------------------------------------------- first-run setup code
def setup_code(create=True):
    """One-time code that protects the web setup wizard until the first admin exists."""
    from .config import SETUP_CODE_PATH

    if SETUP_CODE_PATH.exists():
        return SETUP_CODE_PATH.read_text(encoding="utf-8").strip()
    if not create:
        return None
    code = "-".join(secrets.token_hex(2).upper() for _ in range(3))  # e.g. 3F9A-11C2-B7E0
    SETUP_CODE_PATH.write_text(code + "\n", encoding="utf-8")
    try:
        SETUP_CODE_PATH.chmod(0o600)
    except Exception:
        pass
    return code


def check_setup_code(code: str) -> bool:
    real = setup_code(create=False)
    given = (code or "").strip().upper()
    return bool(real) and hmac.compare_digest(real.encode(), given.encode())


def clear_setup_code():
    from .config import SETUP_CODE_PATH

    try:
        SETUP_CODE_PATH.unlink()
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- secret encryption
def _fernet() -> Fernet:
    if not KEY_PATH.exists():
        KEY_PATH.write_bytes(Fernet.generate_key())
        try:
            KEY_PATH.chmod(0o600)
        except Exception:
            pass
    return Fernet(KEY_PATH.read_bytes().strip())


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode() if text else ""


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode() if token else ""


# ---------------------------------------------------------------- self-signed TLS
def local_ips():
    ips = {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            ips.add(info[4][0])
    except Exception:
        pass
    try:  # the address used for the default route
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return sorted(i for i in ips if "%" not in i)


_host_cache = {"t": 0.0, "ips": set()}


def host_ips():
    """This server's own IPv4/IPv6 addresses (re-detected every 60 s, so DHCP changes are picked up)."""
    import time as _t
    if _t.time() - _host_cache["t"] > 60:
        ips = set(local_ips())
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
                ips.add(info[4][0].split("%")[0])
        except Exception:
            pass
        _host_cache.update(t=_t.time(), ips=ips)
    return _host_cache["ips"]


def ensure_cert():
    """Create data/certs/admin.crt + admin.key once (valid 5 years). Replace them with your own if you like."""
    crt, key = CERT_DIR / "admin.crt", CERT_DIR / "admin.key"
    if crt.exists() and key.exists():
        return str(crt), str(key)
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    pkey = ec.generate_private_key(ec.SECP256R1())
    host = socket.gethostname()
    names = [x509.DNSName(host), x509.DNSName("localhost")]
    for ip in local_ips():
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"PhotoSlide Admin ({host})")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(pkey.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=5 * 365))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(pkey, hashes.SHA256())
    )
    key.write_bytes(
        pkey.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    try:
        key.chmod(0o600)
    except Exception:
        pass
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print(f"[tls] generated self-signed certificate {crt}")
    return str(crt), str(key)
