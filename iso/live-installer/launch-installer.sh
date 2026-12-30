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
export WLR_NO_HARDWARE_CURSORS=1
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

# Garante dbus, seatd e udev prontos (e aguarda /dev/dri/card*)
systemctl start dbus >/dev/null 2>&1 || true
systemctl start seatd >/dev/null 2>&1 || true
udevadm trigger --subsystem-match=drm >/dev/null 2>&1 || true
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

  SWAY_LOG="/tmp/reims-sway.log"
  OK=0
  if sway --unsupported-gpu -c "${TMP_CFG}" 2>&1 | tee "${SWAY_LOG}"; then
    OK=1
  elif LIBSEAT_BACKEND=builtin WLR_RENDERER=pixman sway --unsupported-gpu -c "${TMP_CFG}" 2>&1 | tee -a "${SWAY_LOG}"; then
    OK=1
  elif LIBSEAT_BACKEND=seatd WLR_RENDERER=pixman sway --unsupported-gpu -c "${TMP_CFG}" 2>&1 | tee -a "${SWAY_LOG}"; then
    OK=1
  fi
  rm -f "${TMP_CFG}"

  if [[ "${OK}" -ne 1 ]]; then
    echo ""
    echo "================================================================"
    echo " AVISO: Nao foi possivel iniciar o Sway automaticamente."
    echo " Voce esta em um terminal root funcional."
    echo " Diagnostico rapido:"
    ls -la /dev/dri 2>&1 || true
    lspci -nnk | grep -A2 -E 'VGA|3D|Display' 2>&1 || true
    echo " Log completo do Sway: ${SWAY_LOG}"
    echo " Para tentar novamente: bash /opt/reimsbox/iso/live-installer/launch-installer.sh"
    echo "================================================================"
    exit 1
  fi
else
  REIMS_PANEL_URL="${KIOSK_URL}" python3 "${KIOSK_SCRIPT}"
fi
