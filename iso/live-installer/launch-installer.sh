#!/usr/bin/env bash
set -euo pipefail

# Inicia o Instalador Visual ReimsBox em fullscreen (Sway + WebKitGTK kiosk)
# na ISO Live Debian 13.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export REIMS_INSTALLER_PORT="${REIMS_INSTALLER_PORT:-8099}"
export REIMS_INSTALLER_BIND="127.0.0.1"
export XKB_DEFAULT_LAYOUT="${XKB_DEFAULT_LAYOUT:-br}"
export XKB_DEFAULT_MODEL="${XKB_DEFAULT_MODEL:-abnt2}"
export WLR_RENDERER_ALLOW_SOFTWARE=1
export KIOSK_URL="http://127.0.0.1:${REIMS_INSTALLER_PORT}"
export KIOSK_SCRIPT="$(cd "${SCRIPT_DIR}/../.." && pwd)/scripts/panel-kiosk.py"

if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
  UID_NUM="$(id -u)"
  if [[ -d "/run/user/${UID_NUM}" ]]; then
    export XDG_RUNTIME_DIR="/run/user/${UID_NUM}"
  else
    export XDG_RUNTIME_DIR="/tmp/reims-xdg-${UID_NUM}"
    mkdir -p -m 700 "${XDG_RUNTIME_DIR}"
  fi
fi

# Garante seatd/udev prontos e aguarda um dispositivo DRM (/dev/dri/card*) aparecer
systemctl start seatd >/dev/null 2>&1 || true
udevadm settle --timeout=5 >/dev/null 2>&1 || true
for _ in $(seq 1 25); do
  if compgen -G "/dev/dri/card*" >/dev/null; then
    break
  fi
  sleep 0.2
done

python3 "${SCRIPT_DIR}/server.py" >/tmp/reims-installer.log 2>&1 &
SRV_PID=$!
cleanup() { kill "${SRV_PID}" 2>/dev/null || true; }
trap cleanup EXIT

for _ in $(seq 1 30); do
  if python3 -c "import urllib.request; urllib.request.urlopen('${KIOSK_URL}/api/system', timeout=1)" >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done

if command -v sway >/dev/null 2>&1 && [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
  TMP_CFG="$(mktemp)"
  cat > "${TMP_CFG}" <<EOF
default_border none
default_floating_border none
input type:keyboard {
  xkb_layout ${XKB_DEFAULT_LAYOUT}
  xkb_model ${XKB_DEFAULT_MODEL}
}
input type:touchpad {
  tap enabled
  natural_scroll enabled
}
exec sh -c 'REIMS_PANEL_URL="${KIOSK_URL}" python3 "${KIOSK_SCRIPT}"; swaymsg exit'
EOF
  sway --unsupported-gpu -c "${TMP_CFG}" \
    || WLR_RENDERER=pixman sway --unsupported-gpu -c "${TMP_CFG}" \
    || WLR_RENDERER=pixman sway -c "${TMP_CFG}"
  rm -f "${TMP_CFG}"
else
  REIMS_PANEL_URL="${KIOSK_URL}" python3 "${KIOSK_SCRIPT}"
fi
