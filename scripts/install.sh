#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"

say() { printf '\n\033[1;33m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;31mWARNING:\033[0m %s\n' "$*" >&2; }

if [[ "${EUID}" -eq 0 ]]; then
  echo "Run this installer as your normal user (for example: bash scripts/install.sh), not with sudo." >&2
  exit 1
fi

if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemd is required." >&2
  exit 1
fi

arch="$(uname -m)"
if [[ "${arch}" != "aarch64" && "${arch}" != "armv7l" && "${arch}" != "armv6l" ]]; then
  warn "This does not look like a Raspberry Pi (architecture: ${arch})."
  if [[ -t 0 ]]; then
    read -r -p "Continue anyway? [y/N] " reply
    [[ "${reply}" =~ ^[Yy]$ ]] || exit 1
  else
    echo "Refusing to install on non-ARM hardware without confirmation." >&2
    exit 1
  fi
fi

if [[ "${arch}" == "armv7l" || "${arch}" == "armv6l" ]]; then
  warn "32-bit OS detected. Some Python packages may need a Rust toolchain."
  warn "Use Raspberry Pi OS Lite 64-bit for the smoothest install (Pi 3B+ supports it)."
fi

say "Installing system packages"
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y mpv alsa-utils python3-venv python3-pip git curl
else
  for cmd in mpv amixer python3 git curl; do
    command -v "${cmd}" >/dev/null 2>&1 || {
      echo "Missing ${cmd}; install it first." >&2
      exit 1
    }
  done
  python3 -m venv --help >/dev/null 2>&1 || {
    echo "python3-venv is required." >&2
    exit 1
  }
fi

say "Creating the Python environment"
python3 -m venv "${PROJECT_DIR}/.venv"
"${PROJECT_DIR}/.venv/bin/python" -m pip install --upgrade pip wheel
"${PROJECT_DIR}/.venv/bin/pip" install -r "${PROJECT_DIR}/requirements.txt"

mkdir -p "${PROJECT_DIR}/.mpv" "${HOME}/.local/share/pi-radio-podcast"

say "Installing systemd units"
tmp="$(mktemp -d)"
trap 'rm -rf "${tmp}"' EXIT
for unit in pi-radio-player pi-radio-web; do
  sed -e "s|@USER@|${USER_NAME}|g" \
      -e "s|@PROJECT_DIR@|${PROJECT_DIR}|g" \
      "${PROJECT_DIR}/systemd/${unit}.service" > "${tmp}/${unit}.service"
  sudo install -m 0644 "${tmp}/${unit}.service" "/etc/systemd/system/${unit}.service"
done

if [[ ! -f /etc/pi-radio-podcast.env ]]; then
  sudo install -m 0644 \
    "${PROJECT_DIR}/systemd/pi-radio-podcast.env.example" \
    /etc/pi-radio-podcast.env
fi

say "Allowing ${USER_NAME} to power off / reboot the Pi"
if [[ -d /etc/polkit-1/rules.d ]]; then
  cat > "${tmp}/power.rules" <<EOF
polkit.addRule(function(action, subject) {
    if ((action.id == "org.freedesktop.login1.power-off" ||
         action.id == "org.freedesktop.login1.power-off-multiple-sessions" ||
         action.id == "org.freedesktop.login1.reboot" ||
         action.id == "org.freedesktop.login1.reboot-multiple-sessions") &&
        subject.user == "${USER_NAME}") {
        return polkit.Result.YES;
    }
});
EOF
  sudo install -m 0644 "${tmp}/power.rules" \
    /etc/polkit-1/rules.d/50-pi-radio-podcast.rules
else
  warn "polkit rules directory not found; shutdown/reboot buttons will not work."
fi

say "Enabling and starting services"
sudo systemctl daemon-reload
sudo systemctl enable --now pi-radio-player.service
sudo systemctl enable --now pi-radio-web.service

for _ in $(seq 1 10); do
  if curl -fsS "http://127.0.0.1:8080/api/health" >/dev/null 2>&1; then
    echo "Web UI is responding."
    break
  fi
  sleep 1
done
if ! curl -fsS "http://127.0.0.1:8080/api/health" >/dev/null 2>&1; then
  warn "Web UI did not respond yet. Check: journalctl -u pi-radio-web -e"
fi

say "Checking the DAC"
if aplay -l 2>/dev/null | grep -qiE 'dac|hifiberry'; then
  echo "DAC detected."
else
  warn "No DAC card found. Add 'dtoverlay=rpi-dacpro' to /boot/firmware/config.txt,"
  warn "set 'dtparam=audio=off', and reboot. See the README section 'Enable the DAC Pro'."
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
cat <<EOF

Pi Radio + Podcasts is installed.

  Open:       http://${IP:-radio.local}:8080/
  Player log: journalctl -u pi-radio-player -e
  Web log:    journalctl -u pi-radio-web -e
  Config:     /etc/pi-radio-podcast.env

On the tablet, use the browser menu's "Add to Home screen" for a full-screen shortcut.
EOF
