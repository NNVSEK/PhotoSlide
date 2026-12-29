# Security policy

## Supported versions
Only the latest **Stable** release gets security fixes. Update from the admin console (System → Updates).

## Reporting a vulnerability
Please **do not open a public issue** for a security problem.
Use GitHub's private reporting instead: the repository's **Security** tab → **Report a vulnerability**.
Include the version (shown at the bottom of the admin console), your OS, and steps to reproduce.
You'll get a reply as soon as possible; fixes are released as a new Stable version.

## How Photo Slide is meant to be run
Photo Slide is built for a **home or office network**. It is **not** designed to be exposed to the internet:
- Do **not** port-forward 8080 or 8443 on your router. For remote access use a VPN (WireGuard, Tailscale, etc.).
- The slideshow (8080) is plain HTTP so that TVs and old tablets can show it. Keep it on a trusted network and
  turn on the slideshow IP allowlist (Firewall page).
- The admin console (8443) uses HTTPS with a self-signed certificate, a password, two-factor authentication
  and an optional admin IP allowlist. You can replace the certificate with your own (`data/certs/`).

## What protects your data
- Everything you create (photos, music, database, keys, certificate) lives in `data/`, which is never part of the code.
- Passwords are hashed with scrypt; share passwords are encrypted at rest and never sent back to the browser.
- Installing an update requires a 2FA code, makes a backup first and rolls back automatically if the new version fails.
