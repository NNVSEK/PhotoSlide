<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/images/logo-light.png">
    <img src="docs/images/logo-light.png" alt="Photo Slide" width="400">
  </picture>
</p>

<p align="center">
  <b>A self-hosted photo frame for any screen.</b><br>
  Your photos, your network, no cloud and no account.
</p>

<p align="center">
  <a href="https://github.com/NNVSEK/PhotoSlide/actions/workflows/ci.yml"><img src="https://github.com/NNVSEK/PhotoSlide/actions/workflows/ci.yml/badge.svg" alt="Checks"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-orange" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/runs%20on-Windows%20%7C%20Linux-555" alt="Windows | Linux">
  <img src="https://img.shields.io/badge/screens-TV%20%C2%B7%20iPad%20%C2%B7%20any%20browser-555" alt="TV, iPad, any browser">
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#updating">Updating</a> ·
  <a href="#security">Security</a> ·
  <a href="#faq">FAQ</a>
</p>

<p align="center">
  <img src="docs/images/slideshow.jpg" alt="Photo Slide showing a full-screen photo with two clocks" width="900">
</p>

---

## Why Photo Slide?

- **Private by design.** Photos stay on your own PC or NAS. No cloud, no sign-up, no tracking.
- **Uses screens you already have.** A smart TV browser, an old iPad (down to iOS 9), a spare laptop or a wall tablet becomes a photo frame.
- **Runs on a spare PC.** One Python app on Windows or Linux, with a one-command installer.
- **Secure admin.** A separate HTTPS console with 2FA and an IP firewall, so only your devices can watch or manage it.

## Features

**Slideshow**

- Full-screen photos with a fade, slide or Ken Burns transition
- **Tiles** (a grid where one tile changes at a time) and **Multi-mix** collage layouts
- A clock that turns white or black to suit each photo, with an optional second clock for another time zone
- **Albums** and a pop-up menu to choose what plays
- Swipe gestures, a PIN-protected ⚙ settings pop-up, and fullscreen "Add to Home Screen" on iPad

**Music**

- Background music with playlists, shuffle and crossfades
- Edge swipes: up/down on the right edge for volume, on the left edge for the next or previous song

**Photos**

- Upload from a phone or computer, including iPhone HEIC, camera RAW and animated GIFs
- Add a folder or NAS share (SMB): **Import** copies the photos in, **Live** plays them where they are
- Rescans automatically on a schedule

**Admin and security**

- HTTPS admin console with a password, authenticator-app 2FA and 10 recovery codes
- IP firewall for each console (allow/deny rules, IP ranges), with lock-out protection
- Blocked devices appear on the dashboard with a one-click **Allow**
- Access log, sign-in throttling, encrypted share passwords

**Updates**

- One-click updates from the console, confirmed with 2FA
- A settings backup before every update, and an automatic rollback if the new version doesn't start
- **Stable** and **Testing** channels

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/layout-tiles.jpg" alt="Tiles layout"><br><sub><b>Tiles layout</b>: one tile changes at a time</sub></td>
    <td width="50%"><img src="docs/images/layout-mix.jpg" alt="Multi-mix layout"><br><sub><b>Multi-mix</b> collage</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/slideshow-settings.jpg" alt="Settings pop-up on the slideshow"><br><sub><b>Settings pop-up</b> on the screen itself (PIN-protected)</sub></td>
    <td><img src="docs/images/admin-dashboard.jpg" alt="Admin dashboard"><br><sub><b>Admin dashboard</b></sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/admin-firewall.jpg" alt="Firewall page"><br><sub><b>Firewall</b>: choose which devices can watch or manage</sub></td>
    <td><img src="docs/images/admin-photos.jpg" alt="Photo library"><br><sub><b>Photo library</b></sub></td>
  </tr>
</table>

<sub>Screenshots use generated sample images.</sub>

## How it works

Photo Slide is one app with two ports:

| Port | What | Who can open it |
|---|---|---|
| **8080** (HTTP) | The slideshow for your TV, iPad or browser | Only devices on the slideshow allowlist |
| **8443** (HTTPS) | The admin console | Password + 2FA, optionally limited to listed IPs |

## Quick start

You need **Python 3.10 or newer** and **git**. Install with `git clone` (not a ZIP download) so the console can update itself later.

### Windows

In **PowerShell as Administrator**:
```powershell
git clone https://github.com/NNVSEK/PhotoSlide.git C:\PhotoSlide
cd C:\PhotoSlide
Set-ExecutionPolicy -Scope Process Bypass
.\install.ps1
```

### Linux (Ubuntu, Debian)
```bash
git clone https://github.com/NNVSEK/PhotoSlide.git ~/PhotoSlide
cd ~/PhotoSlide && bash install.sh
```

The installer sets up Python packages, the firewall ports, time sync and a startup service. At the end it prints the two addresses and a **setup code**.

### First-time setup

1. Open `https://<server-ip>:8443/` and accept the certificate warning once (the certificate is self-signed).
2. Enter the **setup code**, then choose an admin username and password.
3. Scan the QR code with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…).
4. **Save your 10 recovery codes.**
5. Choose a slideshow **PIN** and allow your home network (for example `192.168.1.0/24`).
6. On the TV or iPad, open `http://<server-ip>:8080/`.

> **Tip:** on an iPad, open the slideshow in Safari, then tap **Share → Add to Home Screen** for true fullscreen.

## Updating

In the admin console: **System → Updates → Check now → Install update**, then enter a 2FA code.
Photo Slide backs up your settings, installs, restarts in about a minute, and **rolls back by itself** if anything fails. Your photos and music are never touched.

Each server picks an **update channel**:
- **Stable** (default): tested releases only.
- **Testing:** every new build, for trying features early.

You can also update by hand with `./update.sh` (Linux) or `.\update.ps1` (Windows, Administrator).

## Security

- **Keep it on your home or office network.** Don't port-forward it to the internet. For access from outside, use a VPN (for example WireGuard or Tailscale).
- The admin console uses HTTPS, scrypt-hashed passwords, TOTP 2FA, lockouts after repeated failures, strict cookies, a CSRF check and a content security policy.
- Saved share passwords are encrypted and never sent back to the browser.
- The server's own addresses are always allowed, so you can't lock yourself out.

Found a security issue? Please report it privately; see [SECURITY.md](SECURITY.md).

## FAQ

<details>
<summary><b>The TV or iPad says it's blocked.</b></summary>

That's the firewall working. The blocked screen shows the device's IP address, and the device appears on the admin **Dashboard** with an **Allow** button. Or add your whole network on the **Firewall** page, for example `192.168.1.0/24`.
</details>

<details>
<summary><b>My 2FA codes don't work.</b></summary>

2FA codes depend on the server's clock being right (within about 25 seconds). Sign in with a recovery code, then check the clock on the **System** page. On a virtual machine, make sure time sync is turned on.
</details>

<details>
<summary><b>I lost my phone and my recovery codes.</b></summary>

On the server, from the Photo Slide folder, run `python -m app.cli reset-2fa` (using the Python in `.venv`). You'll set up 2FA again at the next sign-in.
</details>

<details>
<summary><b>I locked myself out of the admin console.</b></summary>

On the server, run `python -m app.cli firewall admin off`.
</details>

<details>
<summary><b>Does it work on old iPads?</b></summary>

Yes, down to Safari 9 / iOS 9 (for example the first iPad mini). Older devices automatically get a low-memory mode. Tiles and Multi-mix fall back to one photo at a time on browsers without CSS grid.
</details>

<details>
<summary><b>Can I use different ports?</b></summary>

Yes. Set `slideshow_port` and `admin_port` in `data/config.json`, or the environment variables `PHOTOSLIDE_SLIDESHOW_PORT` and `PHOTOSLIDE_ADMIN_PORT`, then restart.
</details>

<details>
<summary><b>How do I back up my photos?</b></summary>

Everything you add lives in the `data/` folder. Back up that whole folder, for example to a NAS on a schedule. Updates already save a settings backup in `data/backups/`.
</details>

## Advanced

<details>
<summary><b>Command-line helpers</b></summary>

From the Photo Slide folder, using the venv's Python: `.venv/bin/python` (Linux) or `.venv\Scripts\python.exe` (Windows).
```
python -m app.cli setup-code                       # show the first-run setup code
python -m app.cli create-admin                     # alternative to the web wizard
python -m app.cli reset-password
python -m app.cli reset-2fa                        # lost phone and codes: set up 2FA again at next sign-in
python -m app.cli allow-ip 192.168.1.0/24 both "Home LAN"
python -m app.cli list-rules
python -m app.cli firewall slideshow on|off
python -m app.cli firewall admin on|off            # rescue if you locked yourself out
python -m app.cli set-pin 1234
python -m app.cli backup | backups | restore <file>
python -m app.cli urls
```
</details>

<details>
<summary><b>Configuration</b></summary>

`data/config.json` (created by the installer) or environment variables `PHOTOSLIDE_<KEY>`:

| Key | Default | Notes |
|---|---|---|
| `slideshow_port` | 8080 | |
| `admin_port` | 8443 | |
| `bind_host` | `0.0.0.0` | |
| `admin_https` | true | self-signed certificate in `data/certs/`; replace `admin.crt`/`admin.key` with your own if you like |
| `max_upload_mb` | 60 | per file |
| `display_max_px` | 2560 | long edge of cached display images (3840 for 4K TVs) |
| `session_hours` | 12 | admin session length |
| `trust_proxy_headers` | false | only `true` behind your own reverse proxy |

To keep the data folder elsewhere, set `PHOTOSLIDE_DATA_DIR` before installing (on Windows, at Machine level).
</details>

<details>
<summary><b>Restoring a backup</b></summary>

Stop Photo Slide (Windows: `Stop-ScheduledTask PhotoSlide`; Linux: `sudo systemctl stop photoslide`), run `python -m app.cli restore <name>.zip`, then start it again.
</details>

<details>
<summary><b>Windows notes</b></summary>

The installer creates a startup task **PhotoSlide** that runs as SYSTEM, opens the Windows Firewall ports for all network profiles and locks the folder to SYSTEM and Administrators. Because it runs as SYSTEM, add NAS folders as the **SMB share** type with a username, not as a mapped drive.
</details>

<details>
<summary><b>Project layout</b></summary>

```
app/            backend (FastAPI + SQLite)
static/         slideshow and admin pages; static/brand/ = logo and icons
docs/images/    README images
data/           not in git: database, photo library, cache, certificates, config, backups
```
`data/secret.key` encrypts saved share passwords, so keep it with your backups.
</details>

## Contributing

Bug reports and ideas are welcome: please open an [issue](https://github.com/NNVSEK/PhotoSlide/issues). For security problems, use [private reporting](SECURITY.md) instead of a public issue.

Every push and pull request runs automatic checks on Linux and Windows: tests, a start-up test and a security scan. To run the tests yourself:
```bash
pip install -r requirements.txt pytest httpx
python -m pytest tests        # unit, API and updater tests
python tests/smoke.py         # starts the app and checks both consoles
```

See [CHANGELOG.md](CHANGELOG.md) for what changed in each version.

## License

[MIT](LICENSE) © 2026 NNVSEK. Free to use, change and share.
