#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PURGE=0
if [[ "${1:-}" == "--purge" ]]; then
  PURGE=1
fi

if [[ "${EUID}" -eq 0 ]]; then
  echo "Run this as your normal user, not with sudo." >&2
  exit 1
fi

printf '\n==> Stopping and disabling services\n'
sudo systemctl disable --now pi-radio-web.service pi-radio-player.service 2>/dev/null || true

printf '\n==> Removing unit files and rules\n'
sudo rm -f /etc/systemd/system/pi-radio-web.service \
           /etc/systemd/system/pi-radio-player.service \
           /etc/polkit-1/rules.d/50-pi-radio-podcast.rules \
           /etc/pi-radio-podcast.env
sudo systemctl daemon-reload

if [[ "${PURGE}" -eq 1 ]]; then
  printf '\n==> Removing the virtualenv, MPV home and database\n'
  rm -rf "${PROJECT_DIR}/.venv" "${PROJECT_DIR}/.mpv" \
         "${HOME}/.local/share/pi-radio-podcast"
fi

printf '\nUninstalled. The project directory was left in place.\n'
