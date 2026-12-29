#!/usr/bin/env bash
set -euo pipefail

# Inicia a VM via reims-ctl e MANTEM a sessao Wayland (labwc -S) viva enquanto
# o processo da VM estiver rodando. Quando o macOS desliga, o script termina e
# o labwc -S fecha junto de forma limpa.

export PATH="${HOME}/.cargo/bin:${PATH}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
  bash "${SCRIPT_DIR}/configure-display.sh" --apply-hz || true
fi
# Exporta REIMS_VGPU_WINDOW_REFRESH_RATE para que o reims-vgpu ofereca os Hz escolhidos ao macOS
DISP_CFG="${HOME}/.config/reims-book/display.json"
if [[ -f "${DISP_CFG}" ]] && command -v python3 >/dev/null 2>&1; then
  SAVED_HZ="$(python3 -c 'import json,sys; d=json.loads(open(sys.argv[1]).read()); v=d.get("refresh_hz"); print(v if v else "")' "${DISP_CFG}" 2>/dev/null || true)"
  if [[ -n "${SAVED_HZ}" && "${SAVED_HZ}" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
    export REIMS_VGPU_WINDOW_REFRESH_RATE="${SAVED_HZ}"
    echo "==> REIMS_VGPU_WINDOW_REFRESH_RATE=${REIMS_VGPU_WINDOW_REFRESH_RATE}"
  fi
fi
VM_NAME="${1:-mac}"
STATE_DIR="${HOME}/.local/state/reims-book"
mkdir -p "${STATE_DIR}"
SESSION_LOG="${STATE_DIR}/last-session.log"
PID_LOG="$(mktemp)"
IDLE_PID=""
HZ_GUARD_PID=""
ORIG_GOVS=""
# Registra inicio da sessao em log persistente para diagnostico rapido
echo "=== [ReimsBox Session] $(date) | VM=${VM_NAME} | Hz=${REIMS_VGPU_WINDOW_REFRESH_RATE:-auto} ===" > "${SESSION_LOG}"

# Tenta elevar governor de CPU para 'performance' enquanto a VM roda (restaura ao sair)
set_cpu_gov() {
  local target="$1"
  for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    [[ -w "${g}" ]] || continue
    echo "${target}" > "${g}" 2>/dev/null || true
  done
}
if ls /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor >/dev/null 2>&1; then
  ORIG_GOVS="$(awk 'FNR==1{print; exit}' /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>/dev/null || true)"
  set_cpu_gov "performance"
fi

cleanup() {
  if [[ -n "${IDLE_PID}" ]]; then
    kill "${IDLE_PID}" 2>/dev/null || true
  fi
  if [[ -n "${HZ_GUARD_PID}" ]]; then
    kill "${HZ_GUARD_PID}" 2>/dev/null || true
  fi
  if [[ -n "${ORIG_GOVS}" ]]; then
    set_cpu_gov "${ORIG_GOVS}"
  fi
  rm -f "${PID_LOG}"
}
trap cleanup EXIT

# Opcional: desliga o backlight real da tela via swayidle + wlopm quando ocioso
# e reaplica os Hz configurados automaticamente ao acordar a tela.
SLEEP_FILE="${HOME}/.config/reims-book/screen-sleep-mins"
if [[ -f "${SLEEP_FILE}" ]] && command -v swayidle >/dev/null 2>&1 && command -v wlopm >/dev/null 2>&1; then
  MINS="$(tr -d ' \r\n' < "${SLEEP_FILE}" 2>/dev/null || true)"
  if [[ "${MINS}" =~ ^[0-9]+$ ]] && [[ "${MINS}" -ge 1 ]]; then
    SECS="$((MINS * 60))"
    swayidle -w \
      timeout "${SECS}" 'wlopm --off \*' \
      resume "wlopm --on \* && sleep 1 && bash ${SCRIPT_DIR}/configure-display.sh --apply-hz" >/dev/null 2>&1 &
    IDLE_PID="$!"
  fi
fi

# Guardiao leve de Hz: reaplica automaticamente se o boot/modeset/sleep derrubar para 60 Hz
if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
  (
    sleep 3
    bash "${SCRIPT_DIR}/configure-display.sh" --ensure-hz >/dev/null 2>&1 || true
    while true; do
      sleep 10
      bash "${SCRIPT_DIR}/configure-display.sh" --ensure-hz >/dev/null 2>&1 || true
    done
  ) &
  HZ_GUARD_PID="$!"
fi

set +e
reims-ctl start "${VM_NAME}" 2>&1 | tee "${PID_LOG}" | tee -a "${SESSION_LOG}"
RC="${PIPESTATUS[0]}"
set -e

if [[ "${RC}" -ne 0 ]]; then
  exit "${RC}"
fi

# Captura o PID informado pelo reims-ctl (ex.: "mac: running, pid 1053")
VM_PID="$(sed -nE 's/.*running, pid ([0-9]+).*/\1/p' "${PID_LOG}" | tail -n 1 || true)"

if [[ -n "${VM_PID}" ]]; then
  # Prioriza CPU e I/O do processo da VM (se permitido pelo sistema) para menor latencia
  if command -v ionice >/dev/null 2>&1; then
    ionice -c 2 -n 0 -p "${VM_PID}" >/dev/null 2>&1 || true
  fi
  if command -v renice >/dev/null 2>&1; then
    renice -n -5 -p "${VM_PID}" >/dev/null 2>&1 || true
  fi
  while kill -0 "${VM_PID}" 2>/dev/null; do
    sleep 2
  done
else
  # Fallback caso o formato de saida do reims-ctl mude
  while reims-ctl list 2>/dev/null | grep -iE "(^|[[:space:]])${VM_NAME}([[:space:]]|$)" | grep -qiE "running|active"; do
    sleep 2
  done
fi
