# Photo Slide

A free, self-hosted photo slideshow for the TV, iPad or any browser on your home network, with background music, albums, two clocks and a secure admin console. It runs on **Windows or Linux** as one Python process with two ports:

| Port (default) | What | Who can reach it |
|---|---|---|
| **8080** (HTTP) | Fullscreen slideshow: clock top-right, ⚙ top-left (PIN → settings pop-up) | IPs on the **slideshow** allowlist |
| **8443** (HTTPS, self-signed) | Admin console | Any IP by default (password + TOTP 2FA), or only the **admin** allowlist |

See **CHANGELOG.md** for what changed in each version. Licensed under the **MIT License** (see LICENSE). Security: see **SECURITY.md**.

> **For home and office networks only.** Don't port-forward Photo Slide to the internet; use a VPN for remote access.

## Features
- **Layouts:** one photo at a time (fade / slide / Ken Burns), **Tiles** (grid, one tile changes at a time) or **Multi-mix** collage. **Fit:** Center, Fill or Stretch.
- **Auto clock colour:** white or black depending on the photo behind it; optional backdrop; 12/24 h; date.
- **Photos in three ways:** upload (iPad Photos and HEIC supported), **Import** from a share (copied into the library), or **Live** from a share (played in place). Shares can be **SMB with a username** (same on Windows and Linux) or a local/UNC path.
- **Firewall for both consoles:** IP/CIDR rules scoped to Slideshow, Admin or Both, with deny rules and lock-out protection. Blocked devices are listed with one-click Allow.
- **Admin security:** web setup wizard protected by a one-time setup code; scrypt passwords; TOTP 2FA plus 10 one-time recovery codes; lockouts after repeated failures; HTTPS-only Strict cookies; CSRF check; CSP; access log. Share passwords are encrypted at rest and never sent back to the browser.
- **System page:** clock and NTP status with a drift warning (2FA needs the right time), Windows Firewall rule check and repair, and network profile.
- **Appearance:** custom sign-in wallpaper with a darkening slider.
- **Media:** camera RAW, animated GIFs, background music with playlists and crossfades, albums, two clocks, swipe and edge gestures, and support for old tablets (down to iOS 9).

**Needs:** Python 3.10 or newer and git. Install with `git clone` (not a ZIP download) so the console can update itself.

## Install: Linux (Ubuntu, Debian)
```bash
git clone https://github.com/NNVSEK/PhotoSlide.git ~/PhotoSlide
cd ~/PhotoSlide && bash install.sh
```
The installer sets up packages, ports, ufw, NTP and the time zone, locks the data folder and installs the systemd service. It then prints the URLs and the **setup code**.
Logs: `journalctl -u photoslide -f` · update: `./update.sh`

## Install: Windows
In **PowerShell as Administrator**:
```powershell
git clone https://github.com/NNVSEK/PhotoSlide.git C:\PhotoSlide
cd C:\PhotoSlide
Set-ExecutionPolicy -Scope Process Bypass
.\install.ps1
```
The installer sets up Python packages, ports, Windows Firewall rules (all profiles), time sync and the time zone, locks the folder to SYSTEM and Administrators, and creates the startup task **PhotoSlide** (runs as SYSTEM). It then prints the URLs and the **setup code**.
Update with `.\update.ps1` from an admin PowerShell. Running as SYSTEM, add NAS folders as the **SMB share** type (with a username).

## First use (setup wizard)
1. Open `https://<server-ip>:8443/` and accept the certificate warning once.
2. Enter the **setup code**, then choose an admin username and password.
3. Scan the QR code with an authenticator app and enter a code.
4. **Save the 10 recovery codes** (Copy or Download).
5. Set the slideshow **PIN**.
6. Allow your network (suggested from your IP, e.g. `192.168.1.0/24`). Done.
7. On the TV or iPad open `http://<server-ip>:8080/`. A blocked device shows its IP and appears on the Dashboard with an **Allow** button.
8. iPad: Safari → Share → **Add to Home Screen** for true fullscreen.

## Command-line helpers
From the PhotoSlide folder, using the venv's Python: `.venv/bin/python` (Linux) or `.venv\Scripts\python.exe` (Windows).
```
python -m app.cli setup-code                       # show the first-run setup code
python -m app.cli create-admin                     # alternative to the web wizard
python -m app.cli reset-password
python -m app.cli reset-2fa                        # lost phone + codes: re-enrol at next sign-in
python -m app.cli allow-ip 192.168.1.0/24 both "Home LAN"
python -m app.cli list-rules
python -m app.cli firewall slideshow on|off
python -m app.cli firewall admin on|off            # rescue if you locked yourself out
python -m app.cli set-pin 1234
python -m app.cli urls
```

## Configuration
`data/config.json` (created by the installer) or environment variables `PHOTOSLIDE_<KEY>`:

| key | default | |
|---|---|---|
| `slideshow_port` | 8080 | |
| `admin_port` | 8443 | |
| `bind_host` | `0.0.0.0` | |
| `admin_https` | true | self-signed cert in `data/certs/` (replace `admin.crt`/`admin.key` with your own if you like) |
| `max_upload_mb` | 60 | per file |
| `display_max_px` | 2560 | long edge of cached display images (3840 for 4K TVs) |
| `session_hours` | 12 | admin session length |
| `trust_proxy_headers` | false | only true behind your own reverse proxy |

Data folder elsewhere: set the environment variable `PHOTOSLIDE_DATA_DIR` (on Windows at Machine level, before installing).

## Time and 2FA
2FA codes use UTC, so the server and your phone can be in different time zones. The **clock itself** must be right (within about 25 s).
- Windows on Proxmox: set the VM option **Use local time for RTC = Yes**, keep Windows Time on, and install the QEMU guest agent.
- If codes fail, the sign-in page shows how far off the server clock is. Use a recovery code, then fix the clock on the System page.

## Updating (no data loss)
**From the admin console:** System → Updates → Check now → **Install update** (enter a 2FA code). It backs up settings first, installs, restarts within about a minute, and **rolls back automatically** if the new version fails its self-test or doesn't start.
No GitHub account or token is needed. (A token is only for servers that update from a private copy of the repository.)

**By hand:** `./update.sh` (Linux) or `.\update.ps1` (Windows, admin PowerShell). Both back up first.

**Why data is safe:** everything you create lives in `data/`, which git ignores. Updates replace code only, and database changes are add-only (new columns or settings, never removing old ones). Before each update the database, config.json, secret.key, certificate and wallpaper are zipped into `data/backups/`.

**Restore a backup:** stop Photo Slide (Windows: `Stop-ScheduledTask PhotoSlide` and end its python.exe; Linux: `sudo systemctl stop photoslide`), then run `python -m app.cli restore <name>.zip`, then start it again.

**Keep a copy of the photos too:** back up the whole `data` folder (for example to the NAS) on a schedule.

### Update channels: Stable and Testing
Each server picks a channel in **System → Updates → Update channel**:
- **Stable** (default): only tested releases. Use this.
- **Testing:** every new build, including unfinished ones. For trying new features early.

A server on Stable that runs a newer testing build shows **Go back to stable vX**: one click (with a 2FA code) switches it back, with a backup first and automatic rollback if anything fails. Photos, music and settings stay.

## Browser support
- **Slideshow screens:** any current browser, plus older ones down to **Safari 9 / iOS 9** (e.g. iPad mini 1st generation, iOS 9.3.5). Browsers without CSS grid show tile/mix layouts as one photo at a time.
- **Admin console:** a current browser (Chrome, Edge, Firefox, Safari 15+).

## Where things live
```
app/            backend (FastAPI + SQLite)
static/         slideshow and admin pages; static/brand/ = logo, icons, favicon
data/           NOT in git: photoslide.db, library/ (originals), cache/, branding/ (wallpaper),
                secret.key (encrypts share passwords), certs/, config.json, SETUP-CODE.txt (first run only)
CHANGELOG.md    what changed per version
```
**Back up `data/`** to keep photos and settings. `secret.key` is needed to decrypt the saved share passwords.

## License
MIT. Free to use, change and share. See LICENSE.
