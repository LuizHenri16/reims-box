#!/usr/bin/env bash
set -euo pipefail

# Abre a VM macOS na tela principal do host (desktop ou notebook).
# Se estiver em um TTY puro (sem Wayland/X11), usa 'sway' (com fallback para 'labwc'/'cage').

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "${SCRIPT_DIR}/lib-paths.sh" ]]; then
  # shellcheck source=scripts/lib-paths.sh
  source "${SCRIPT_DIR}/lib-paths.sh"
  reims_init_paths
fi
if [[ -f "${SCRIPT_DIR}/lib-session.sh" ]]; then
  # shellcheck source=/dev/null
  source "${SCRIPT_DIR}/lib-session.sh"
  reims_setup_session_env
  reims_setup_gpu_cache_env
fi
ON_BATTERY=0
for bst in /sys/class/power_supply/BAT*/status; do
  if [[ -r "${bst}" ]] && [[ "$(cat "${bst}" 2>/dev/null || true)" == "Discharging" ]]; then
    ON_BATTERY=1
    break
  fi
done
if [[ "${ON_BATTERY}" -eq 1 ]]; then
  export PIPEWIRE_LATENCY="${PIPEWIRE_LATENCY:-512/48000}"
  export PULSE_LATENCY_MSEC="${PULSE_LATENCY_MSEC:-40}"
else
  export PIPEWIRE_LATENCY="${PIPEWIRE_LATENCY:-256/48000}"
  export PULSE_LATENCY_MSEC="${PULSE_LATENCY_MSEC:-20}"
fi
VM_NAME="${1:-mac}"
VK_ICD_FILE="$(reims_cfg_file vulkan-icd 2>/dev/null || echo "${HOME}/.config/reims-box/vulkan-icd")"

# Se o usuario escolheu uma GPU Vulkan especifica (ex.: RTX 4060 em PC multi-GPU)
if [[ -f "${VK_ICD_FILE}" ]]; then
  VK_ICD_VAL="$(tr -d '\r\n' < "${VK_ICD_FILE}" 2>/dev/null || true)"
  if [[ -n "${VK_ICD_VAL}" && "${VK_ICD_VAL}" != "auto" && -f "${VK_ICD_VAL}" ]]; then
    export VK_ICD_FILENAMES="${VK_ICD_VAL}"
    export VK_DRIVER_FILES="${VK_ICD_VAL}"
    echo "==> GPU Vulkan forcada: ${VK_ICD_VAL}"
  fi
fi

if ! command -v reims-ctl >/dev/null 2>&1; then
  echo "Erro: reims-ctl nao encontrado no PATH."
  exit 1
fi

if [[ -n "${WAYLAND_DISPLAY:-}" || -n "${DISPLAY:-}" ]]; then
  if declare -F reims_maybe_prefer_wayland_sdl >/dev/null 2>&1; then
    reims_maybe_prefer_wayland_sdl
  fi
  echo "==> Sessao grafica detectada. Iniciando VM '${VM_NAME}'..."
  exec reims-ctl start "${VM_NAME}"
fi

if command -v sway >/dev/null 2>&1; then
  if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
    "${SCRIPT_DIR}/configure-display.sh" --write-rc --sync-vm "${VM_NAME}" || true
  fi
  SWAY_SESSION_CFG="$(mktemp)"
  trap 'rm -f "${SWAY_SESSION_CFG}"' EXIT
  cat > "${SWAY_SESSION_CFG}" <<EOF
include "${HOME}/.config/sway/config"
exec sh -c "bash '${SCRIPT_DIR}/run-vm-session.sh' '${VM_NAME}'; swaymsg exit"
EOF
  SWAY_ARGS=(-c "${SWAY_SESSION_CFG}")
  if (declare -F reims_has_nvidia >/dev/null 2>&1 && reims_has_nvidia) || [[ -d /proc/driver/nvidia ]]; then
    SWAY_ARGS=(--unsupported-gpu "${SWAY_ARGS[@]}")
  fi
  echo "==> TTY puro detectado. Abrindo VM '${VM_NAME}' via Sway..."
  sway "${SWAY_ARGS[@]}"
  exit $?
fi

if command -v labwc >/dev/null 2>&1; then
  if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
    "${SCRIPT_DIR}/configure-display.sh" --write-rc --sync-vm "${VM_NAME}" || true
  fi
  echo "==> TTY puro detectado. Abrindo VM '${VM_NAME}' via labwc (fallback)..."
  exec labwc -S "bash ${SCRIPT_DIR}/run-vm-session.sh ${VM_NAME}"
fi

if command -v cage >/dev/null 2>&1; then
  if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
    UID_NUM="$(id -u)"
    if [[ -d "/run/user/${UID_NUM}" ]]; then
      export XDG_RUNTIME_DIR="/run/user/${UID_NUM}"
    else
      export XDG_RUNTIME_DIR="/tmp/reims-xdg-${UID_NUM}"
      mkdir -p -m 700 "${XDG_RUNTIME_DIR}"
    fi
  fi
  echo "==> TTY puro detectado. Abrindo VM '${VM_NAME}' via cage (Wayland kiosk)..."
  exec cage -- reims-ctl start "${VM_NAME}"
fi

echo "Erro: nenhum servidor grafico (Wayland/X11) nem 'cage' disponivel."
echo "Instale 'cage' ou inicie de uma sessao grafica."
exit 1
