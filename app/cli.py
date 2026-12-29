"""Command-line helpers, run from the PhotoSlide folder:

  python -m app.cli setup-code              show the first-run setup code for the web wizard
  python -m app.cli create-admin            create the admin here instead of in the web wizard
  python -m app.cli reset-password          set a new admin password
  python -m app.cli reset-2fa               clear 2FA + recovery codes; enrol again at next login
  python -m app.cli allow-ip 192.168.1.0/24 [slideshow|admin|both] [label]
  python -m app.cli list-rules
  python -m app.cli firewall slideshow on|off   enforce the slideshow allowlist or not
  python -m app.cli firewall admin on|off       enforce the admin allowlist (off = locked-out rescue)
  python -m app.cli set-pin 1234            PIN for the slideshow gear menu
  python -m app.cli urls                    print the addresses to open
  python -m app.cli backup                  back up database + settings to data/backups
  python -m app.cli backups                 list backups
  python -m app.cli restore <file.zip>      restore a backup (stop Photo Slide first!)
  python -m app.cli update-check            check GitHub for a newer version
"""
import getpass
import os
import sys
import time

from . import db, security
from .config import CONFIG


def _ask_password():
    while True:
        pw = getpass.getpass("Password: ")
        probs = security.password_problems(pw)
        if probs:
            print("  Password needs " + ", ".join(probs))
            continue
        if getpass.getpass("Repeat password: ") != pw:
            print("  Passwords do not match")
            continue
        return pw


def _one_admin():
    a = db.query_one("SELECT * FROM admins ORDER BY id LIMIT 1")
    if not a:
        sys.exit("No admin exists. Run: python -m app.cli create-admin")
    return a


def main(argv):
    db.init()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd, args = argv[0], argv[1:]

    if cmd == "setup-code":
        if db.query_one("SELECT 1 AS x FROM admins"):
            print("Setup is already done (an admin exists).")
        else:
            print(f"Setup code: {security.setup_code()}")

    elif cmd == "create-admin":
        if db.query_one("SELECT 1 AS x FROM admins"):
            sys.exit("An admin already exists. Use reset-password / reset-2fa instead.")
        username = (args[0] if args else input("Admin username: ")).strip()
        if not username:
            sys.exit("username required")
        pw = _ask_password()
        with db.tx() as c:
            c.execute("INSERT INTO admins(username, password_hash, created_at) VALUES (?,?,?)",
                      (username, security.hash_password(pw), time.time()))
        security.clear_setup_code()
        print(f"Admin '{username}' created. 2FA is set up on the first sign-in to the admin console.")

    elif cmd == "reset-password":
        a = _one_admin()
        print(f"New password for '{a['username']}'")
        pw = _ask_password()
        with db.tx() as c:
            c.execute("UPDATE admins SET password_hash=? WHERE id=?", (security.hash_password(pw), a["id"]))
        security.delete_all_sessions(a["id"])
        print("Password changed; all sessions signed out.")

    elif cmd == "reset-2fa":
        a = _one_admin()
        with db.tx() as c:
            c.execute("UPDATE admins SET totp_secret=NULL, recovery_json=NULL WHERE id=?", (a["id"],))
        security.delete_all_sessions(a["id"])
        print("2FA cleared. Scan a new QR code at the next admin sign-in.")

    elif cmd == "allow-ip":
        if not args:
            sys.exit("usage: allow-ip <ip-or-cidr> [slideshow|admin|both] [label]")
        cidr = security.normalise_cidr(args[0])
        rest = args[1:]
        scope = rest.pop(0) if rest and rest[0] in ("slideshow", "admin", "both") else "slideshow"
        with db.tx() as c:
            c.execute("INSERT INTO ip_rules(cidr, action, scope, label, enabled, created_at) VALUES (?,?,?,?,1,?)",
                      (cidr, "allow", scope, " ".join(rest) or "added from CLI", time.time()))
        print(f"Allowed {cidr} for {scope}")

    elif cmd == "list-rules":
        print(f"Slideshow allowlist enforced: {db.get_setting('allowlist_enforced') == '1'}")
        print(f"Admin allowlist enforced:     {db.get_setting('admin_allowlist_enforced') == '1'}")
        for r in db.query("SELECT * FROM ip_rules ORDER BY id"):
            print(f"  #{r['id']:<3} {r['action']:<5} {r['scope']:<9} {r['cidr']:<20} {'on ' if r['enabled'] else 'off'} {r['label'] or ''}")

    elif cmd == "firewall":
        portal = "slideshow"
        if args and args[0] in ("slideshow", "admin"):
            portal = args.pop(0)
        on = (args[0].lower() if args else "on") in ("on", "1", "true", "yes")
        db.set_setting(security.ENFORCE_KEY[portal], "1" if on else "0")
        print(f"{portal.capitalize()} allowlist " + ("ENFORCED" if on else "OFF (any IP can connect)"))

    elif cmd == "set-pin":
        pin = args[0] if args else getpass.getpass("PIN (4-12 digits): ")
        if not (pin.isdigit() and 4 <= len(pin) <= 12):
            sys.exit("PIN must be 4-12 digits")
        db.set_setting("slideshow_pin_hash", security.hash_password(pin))
        print("Slideshow PIN set.")

    elif cmd == "backup":
        from . import backup
        print(f"Backup saved: {backup.create_backup('manual')}")

    elif cmd == "backups":
        from . import backup
        for b in backup.list_backups():
            print(f"  {b['name']:<55} {b['size_kb']:>6} KB  v{b.get('version', '?')}")

    elif cmd == "restore":
        from . import backup
        if not args:
            sys.exit("usage: restore <backup.zip>  (a name from 'backups' or a path)")
        path = backup.BACKUP_DIR / args[0] if not os.path.exists(args[0]) else args[0]
        ans = input("Stop Photo Slide before restoring (service/scheduled task). Restore now? [y/N] ")
        if ans.lower() != "y":
            sys.exit("cancelled")
        db.close()
        backup.restore_backup(path)
        print("Restored. Start Photo Slide again.")

    elif cmd == "update-check":
        from . import updater
        info = updater.check()
        if info["available"]:
            print(f"Update available: v{info['remote_version']} ({info['behind']} new commits)")
            for c in info["commits"]:
                print("   " + c)
        else:
            print("Up to date.")

    elif cmd == "urls":
        scheme = "https" if CONFIG["admin_https"] else "http"
        for ip in security.local_ips():
            if ":" not in ip:
                print(f"Slideshow http://{ip}:{CONFIG['slideshow_port']}/   Admin {scheme}://{ip}:{CONFIG['admin_port']}/")
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
