#!/usr/bin/env bash
# Manual update (the admin console > System > Updates does the same with automatic rollback).
# Your photos, database and settings in data/ are kept; a settings backup is made first.
set -euo pipefail
cd "$(dirname "$0")"
git config core.fileMode false 2>/dev/null || true
.venv/bin/python -m app.cli backup
git pull --ff-only
.venv/bin/pip install -r requirements.txt -q
if [ -f /etc/systemd/system/photoslide.service ]; then
  # refresh the service definition in case it changed
  sed -e "s#__USER__#$(id -un)#g" -e "s#__DIR__#$(pwd)#g" photoslide.service | sudo tee /etc/systemd/system/photoslide.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl restart photoslide && echo "Restarted photoslide service."
else
  echo "Updated. Start with ./start.sh"
fi
