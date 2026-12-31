#!/usr/bin/env bash
set -euo pipefail

# Desliga de verdade o backlight da tela fisica apos X minutos de inatividade
# usando swayidle no Wayland (Sway ou wlopm no labwc).
# Uso:
#   ./scripts/setup-screen-sleep.sh 10     # desliga a tela apos 10 minutos
#   ./scripts/setup-screen-sleep.sh --off  # desativa o desligamento automatico da tela

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"
# shellcheck source=scripts/lib-paths.sh
source "${SCRIPT_DIR}/lib-paths.sh"

reims_require_non_root
reims_init_paths

CFG_DIR="${REIMS_CFG_DIR}"
SLEEP_FILE="${CFG_DIR}/screen-sleep-mins"
ARG="${1:-10}"

mkdir -p "${CFG_DIR}"

if [[ "${ARG}" == "--off" || "${ARG}" == "0" ]]; then
  rm -f "${SLEEP_FILE}"
  echo "Desligamento automatico da tela fisica desativado."
  exit 0
fi

if ! [[ "${ARG}" =~ ^[0-9]+$ ]] || [[ "${ARG}" -lt 1 ]]; then
  echo "Uso: ./scripts/setup-screen-sleep.sh <minutos> | --off"
  exit 1
fi

echo "==> Instalando swayidle (e wlopm apenas se Sway nao estiver presente)..."
reims_sudo apt-get update
if command -v sway >/dev/null 2>&1; then
  reims_sudo apt-get install -y swayidle
else
  reims_sudo apt-get install -y swayidle wlopm
fi

echo "${ARG}" > "${SLEEP_FILE}"

echo ""
echo "================================================================"
echo " Pronto! Tela fisica sera desligada apos ${ARG} min de inatividade."
echo " - Ao mexer no mouse/touchpad ou apertar qualquer tecla, ela liga."
echo " - Vale no proximo start da VM (reims-ctl stop mac && sudo reboot)."
echo " - Para desativar: ./scripts/setup-screen-sleep.sh --off"
echo " Dica: ajuste o descanso de tela do macOS para o mesmo tempo (${ARG} min)."
echo "================================================================"
