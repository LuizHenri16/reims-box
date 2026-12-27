#!/usr/bin/env bash
set -euo pipefail

# Inicia a VM via reims-ctl e MANTEM a sessao Wayland (labwc -S) viva enquanto
# o processo da VM estiver rodando. Quando o macOS desliga, o script termina e
# o labwc -S fecha junto de forma limpa.

export PATH="${HOME}/.cargo/bin:${PATH}"
VM_NAME="${1:-mac}"
PID_LOG="$(mktemp)"
trap 'rm -f "${PID_LOG}"' EXIT

set +e
reims-ctl start "${VM_NAME}" 2>&1 | tee "${PID_LOG}"
RC="${PIPESTATUS[0]}"
set -e

if [[ "${RC}" -ne 0 ]]; then
  exit "${RC}"
fi

# Captura o PID informado pelo reims-ctl (ex.: "mac: running, pid 1053")
VM_PID="$(sed -nE 's/.*running, pid ([0-9]+).*/\1/p' "${PID_LOG}" | tail -n 1 || true)"

if [[ -n "${VM_PID}" ]]; then
  while kill -0 "${VM_PID}" 2>/dev/null; do
    sleep 2
  done
else
  # Fallback caso o formato de saida do reims-ctl mude
  while reims-ctl list 2>/dev/null | grep -iE "(^|[[:space:]])${VM_NAME}([[:space:]]|$)" | grep -qiE "running|active"; do
    sleep 2
  done
fi
