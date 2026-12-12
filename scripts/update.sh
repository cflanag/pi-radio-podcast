#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ "${EUID}" -eq 0 ]]; then
  echo "Run this as your normal user, not with sudo." >&2
  exit 1
fi

cd "${PROJECT_DIR}"

if [[ -d .git ]]; then
  printf '\n==> Updating from git\n'
  git pull --ff-only
fi

printf '\n==> Updating Python packages\n'
"${PROJECT_DIR}/.venv/bin/pip" install -r "${PROJECT_DIR}/requirements.txt"

printf '\n==> Restarting services\n'
sudo systemctl restart pi-radio-player.service pi-radio-web.service

printf '\nUpdated. Open the web UI and check: journalctl -u pi-radio-web -e\n'
