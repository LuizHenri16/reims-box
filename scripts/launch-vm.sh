#!/usr/bin/env bash
set -euo pipefail

# Abre a VM macOS na tela principal do host (desktop ou notebook).
# Se estiver em um TTY puro (sem Wayland/X11), usa o compositor leve 'labwc' (ou 'cage').

export PATH="${HOME}/.cargo/bin:${PATH}"
export PIPEWIRE_LATENCY="${PIPEWIRE_LATENCY:-256/48000}"
export PULSE_LATENCY_MSEC="${PULSE_LATENCY_MSEC:-20}"
export XCURSOR_SIZE="${XCURSOR_SIZE:-24}"
export XCURSOR_THEME="${XCURSOR_THEME:-default}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VM_NAME="${1:-mac}"
VK_ICD_FILE="${HOME}/.config/reims-book/vulkan-icd"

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
  echo "==> Sessao grafica detectada. Iniciando VM '${VM_NAME}'..."
  exec reims-ctl start "${VM_NAME}"
fi

if command -v labwc >/dev/null 2>&1; then
  if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
    UID_NUM="$(id -u)"
    if [[ -d "/run/user/${UID_NUM}" ]]; then
      export XDG_RUNTIME_DIR="/run/user/${UID_NUM}"
    else
      export XDG_RUNTIME_DIR="/tmp/reims-xdg-${UID_NUM}"
      mkdir -p -m 700 "${XDG_RUNTIME_DIR}"
    fi
  fi
  if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
    "${SCRIPT_DIR}/configure-display.sh" --write-rc || true
  fi
  echo "==> TTY puro detectado. Abrindo VM '${VM_NAME}' via labwc (com tap-to-click)..."
  exec labwc -S "bash ${SCRIPT_DIR}/configure-display.sh --apply-hz; exec bash ${SCRIPT_DIR}/run-vm-session.sh ${VM_NAME}"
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
