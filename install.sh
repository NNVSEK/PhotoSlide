#!/usr/bin/env bash
# PhotoSlide installer for Ubuntu/Debian.  Run from the repo folder:  ./install.sh
# Installs the app, opens ports (ufw), checks the clock, locks the data folder and starts the service.
# The admin account, 2FA, PIN and allowed IPs are set up in the admin console (web setup wizard)
# with the setup code printed at the end.
set -euo pipefail
cd "$(dirname "$0")"
APP_DIR="$(pwd)"
py() { .venv/bin/python -c "$1" 2>/dev/null | tail -n 1; }

echo "== PhotoSlide install ($APP_DIR) =="
# executable bits set by chmod must not count as local code changes (git pull / built-in updater)
git config core.fileMode false 2>/dev/null || true
chmod +x ./*.sh 2>/dev/null || true

if ! command -v python3 >/dev/null; then
  echo "Installing python3..."; sudo apt-get update && sudo apt-get install -y python3
fi
PYV=$(python3 -c 'import sys;print("%d%02d"%sys.version_info[:2])')
if [ "$PYV" -lt 310 ]; then echo "Python 3.10+ required (found $(python3 --version))"; exit 1; fi
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
  sudo apt-get update && sudo apt-get install -y python3-venv
fi

[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q
echo "Python packages installed."

# ports -> data/config.json (written by Python so it is always valid JSON)
mkdir -p data
if ! python3 -c 'import json;json.load(open("data/config.json"))' 2>/dev/null; then
  read -rp "Slideshow port [8080]: " SP; [[ "$SP" =~ ^[0-9]+$ ]] || SP=8080
  read -rp "Admin console port [8443]: " AP; [[ "$AP" =~ ^[0-9]+$ ]] || AP=8443
  python3 -c "import json;json.dump({'slideshow_port':$SP,'admin_port':$AP},open('data/config.json','w'),indent=2)"
fi
SP=$(py 'from app.config import CONFIG;print(CONFIG["slideshow_port"])')
AP=$(py 'from app.config import CONFIG;print(CONFIG["admin_port"])')
echo "Ports: slideshow $SP, admin $AP"

# host firewall: just open the ports - PhotoSlide's own allowlist decides who gets in
if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
  sudo ufw allow "$SP"/tcp >/dev/null && sudo ufw allow "$AP"/tcp >/dev/null && echo "ufw: ports $SP and $AP open."
fi

# clock: 2FA codes need the real time to be right (time zone doesn't matter)
if command -v timedatectl >/dev/null; then
  sudo timedatectl set-ntp true || true
  TZ_NOW=$(timedatectl show -p Timezone --value 2>/dev/null || echo UTC)
  echo "Time zone: $TZ_NOW (from this computer)   Local time: $(date '+%Y-%m-%d %H:%M:%S')   NTP synced: $(timedatectl show -p NTPSynchronized --value)"
  if [ "$TZ_NOW" = "UTC" ] || [ "$TZ_NOW" = "Etc/UTC" ]; then
    echo "This computer is on UTC. The admin console > System will suggest its real time zone."
    echo "  (to set it now:  sudo timedatectl set-timezone America/Toronto)"
  fi
fi

# lean server checkout: keep only the files a Linux server needs (dev tools, Windows files and docs removed).
# Your development PC keeps the full repository. The updater keeps this list current.
echo "Server files: $(.venv/bin/python -c 'from app import checkout; print(checkout.apply(force=True))' 2>/dev/null || echo skipped)"

# lock down the data folder (database, photos, share-password key)
chmod 700 data
[ -f data/secret.key ] && chmod 600 data/secret.key

SETUP_CODE=$(py "from app import db, security; db.init(); print('' if db.query_one('SELECT 1 AS x FROM admins') else security.setup_code())")

read -rp "Install as a systemd service that starts at boot? [Y/n] " A
if [[ ! "$A" =~ ^[Nn] ]]; then
  sed -e "s#__USER__#$(id -un)#g" -e "s#__DIR__#$APP_DIR#g" photoslide.service | sudo tee /etc/systemd/system/photoslide.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable photoslide >/dev/null 2>&1
  sudo systemctl restart photoslide
  sleep 3
  if systemctl is-active --quiet photoslide; then echo "PhotoSlide service is running."; else
    echo "Service failed to start - see: journalctl -u photoslide -n 50"; fi
else
  echo "Start manually with: ./start.sh"
fi

echo
echo "=================================================================="
for ip in $(hostname -I); do
  [[ "$ip" == *:* ]] && continue
  echo "  Admin console : https://$ip:$AP/"
  echo "  Slideshow     : http://$ip:$SP/"
done
if [ -n "$SETUP_CODE" ]; then
  echo
  echo "  SETUP CODE    : $SETUP_CODE"
  echo "  Open the admin console, enter this code, then create your admin, 2FA, PIN and allowed IPs."
  echo "  (also in data/SETUP-CODE.txt - deleted automatically once setup is done)"
fi
echo "  The admin console uses a self-signed certificate - accept the browser warning once."
echo "=================================================================="
