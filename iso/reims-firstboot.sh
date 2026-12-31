#!/usr/bin/env bash
set -uo pipefail

# Executado uma unica vez no primeiro boot do Debian 13 instalado via ISO ReimsBox.
# Exibe uma lista animada limpa de passos no terminal (estilo appliance),
# gravando toda a saida detalhada em /var/log/reims-box-firstboot.log.

MARKER="/var/lib/reims-box-firstboot.done"
LEGACY_MARKER="/var/lib/reims-book-firstboot.done"
FAILED_MARKER="/var/lib/reims-box-firstboot.failed"
STAGE_DIR="/var/lib/reimsbox/stages"
STATE_JSON="/var/lib/reimsbox/state.json"
LOG="/var/log/reims-box-firstboot.log"
SUDOERS_TMP="/etc/sudoers.d/99-reims-firstboot"
TARGET_USER="reims"
PROJECT_DIR="/home/${TARGET_USER}/reims-box"

for cand_dir in /home/*/reims-box /home/*/reims-book; do
  if [[ -f "${cand_dir}/install.sh" ]]; then
    PROJECT_DIR="${cand_dir}"
    TARGET_USER="$(basename "$(dirname "${cand_dir}")")"
    break
  fi
done

if [[ -f "${MARKER}" || -f "${LEGACY_MARKER}" ]]; then
  exit 0
fi

mkdir -p "${STAGE_DIR}"
touch "${LOG}"
echo "=== [ReimsBox First Boot] $(date) ===" >> "${LOG}"

cleanup() {
  rm -f "${SUDOERS_TMP}"
  printf '\033[?25h' 2>/dev/null || true
}
trap cleanup EXIT

# Cores e icones com fallback ASCII caso o console nao seja UTF-8
C_RESET='\033[0m'
C_BOLD='\033[1m'
C_MINT='\033[38;2;134;239;172m'
C_AMBER='\033[38;2;240;169;76m'
C_CORAL='\033[38;2;240;131;123m'
C_DIM='\033[2m'
C_LIME='\033[38;2;233;245;157m'

if locale charmap 2>/dev/null | grep -qi 'UTF-8'; then
  ICON_OK="✓"
  ICON_WARN="!"
  ICON_ERR="✗"
  FRAMES=("⠋" "⠙" "⠹" "⠸" "⠼" "⠴" "⠦" "⠧" "⠇" "⠏")
else
  ICON_OK="+"
  ICON_WARN="!"
  ICON_ERR="x"
  FRAMES=("-" "\\" "|" "/")
fi

VENDOR="$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)"
PRODUCT="$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)"
HOST_DESC="${VENDOR:-Host} ${PRODUCT:-}"

# Cabecalho limpo no console
clear 2>/dev/null || true
printf '\033[?25l' 2>/dev/null || true
echo ""
printf "  ${C_LIME}${C_BOLD}ReimsBox${C_RESET} ${C_DIM}— Configuração Inicial${C_RESET}\n"
printf "  ${C_DIM}Host: $(hostname) · ${HOST_DESC}${C_RESET}\n"
printf "  ${C_DIM}Log detalhado: ${LOG}${C_RESET}\n"
echo ""

STAGE_RESULTS_FILE="${STAGE_DIR}/results.jsonl"
: > "${STAGE_RESULTS_FILE}"

write_state_json() {
  local status="$1"
  local failed_stage="${2:-}"
  local phase="${3:-online}"
  python3 - "${STATE_JSON}" "${status}" "${failed_stage}" "${phase}" "${LOG}" "${STAGE_RESULTS_FILE}" <<'PY' >/dev/null 2>&1 || true
import datetime, json, sys
from pathlib import Path
path, status, failed_stage, phase, log_path, results_path = sys.argv[1:7]
stages = []
if Path(results_path).is_file():
    for line in Path(results_path).read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            stages.append(json.loads(line))
        except ValueError:
            pass
payload = {
    "status": status,
    "phase": phase,
    "failed_stage": failed_stage or None,
    "log": log_path,
    "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
    "stages": stages,
}
with open(path, "w", encoding="utf-8") as fh:
    json.dump(payload, fh, indent=2, ensure_ascii=False)
PY
}

record_stage_result() {
  local key="$1"
  local label="$2"
  local st="$3"
  local secs="$4"
  local rc="$5"
  python3 - "${STAGE_RESULTS_FILE}" "${key}" "${label}" "${st}" "${secs}" "${rc}" <<'PY' >/dev/null 2>&1 || true
import json, sys
path, key, label, st, secs, rc = sys.argv[1:7]
with open(path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "key": key,
        "label": label,
        "status": st,
        "seconds": int(secs),
        "exit_code": int(rc),
    }, ensure_ascii=False) + "\n")
PY
}

# Executa um passo com spinner animado e tempo decorrido; toda saida vai para $LOG
run_stage_ui() {
  local key="$1"
  local label="$2"
  local fatal="$3" # 1 = fatal, 0 = aviso opcional
  shift 3

  local flag="${STAGE_DIR}/${key}.done"
  if [[ -f "${flag}" ]]; then
    printf "  ${C_MINT}[${ICON_OK}]${C_RESET} %s ${C_DIM}(já concluído)${C_RESET}\n" "${label}"
    return 0
  fi

  echo "" >> "${LOG}"
  echo ">>> [Stage: ${key}] ${label} ($(date))" >> "${LOG}"
  write_state_json "running:${key}" ""

  local start_ts
  start_ts="$(date +%s)"

  ("$@") >> "${LOG}" 2>&1 &
  local pid=$!
  local i=0
  local n_frames="${#FRAMES[@]}"

  while kill -0 "${pid}" 2>/dev/null; do
    local now elapsed frame
    now="$(date +%s)"
    elapsed="$((now - start_ts))"
    frame="${FRAMES[$((i % n_frames))]}"
    printf "\r\033[2K  ${C_AMBER}[%s]${C_RESET} %s ${C_DIM}(%ss)${C_RESET}" "${frame}" "${label}" "${elapsed}"
    i=$((i + 1))
    sleep 0.15
  done

  local rc=0
  wait "${pid}" || rc=$?
  local total_s="$(( $(date +%s) - start_ts ))"

  if [[ "${rc}" -eq 0 ]]; then
    touch "${flag}"
    record_stage_result "${key}" "${label}" "ok" "${total_s}" "${rc}"
    printf "\r\033[2K  ${C_MINT}[${ICON_OK}]${C_RESET} %s ${C_DIM}(%ss)${C_RESET}\n" "${label}" "${total_s}"
    return 0
  elif [[ "${fatal}" -eq 0 ]]; then
    record_stage_result "${key}" "${label}" "warn" "${total_s}" "${rc}"
    printf "\r\033[2K  ${C_AMBER}[${ICON_WARN}]${C_RESET} %s ${C_DIM}(aviso, exit %d — veja o log)${C_RESET}\n" "${label}" "${rc}"
    return 0
  else
    record_stage_result "${key}" "${label}" "failed" "${total_s}" "${rc}"
    printf "\r\033[2K  ${C_CORAL}[${ICON_ERR}]${C_RESET} %s ${C_DIM}(falhou, exit %d)${C_RESET}\n" "${label}" "${rc}"
    write_state_json "failed" "${key}" "online-failed"
    return "${rc}"
  fi
}

wait_for_network() {
  for _ in $(seq 1 30); do
    if getent hosts deb.debian.org >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# 1. Conectividade de rede
if ! run_stage_ui "00-network" "Conectividade de rede (deb.debian.org)" 1 wait_for_network; then
  echo "no-network" > "${FAILED_MARKER}"
  echo ""
  printf "  ${C_CORAL}Sem acesso à internet no primeiro boot.${C_RESET}\n"
  printf "  Conecte via cabo/Wi-Fi e rode: ${C_BOLD}cd ${PROJECT_DIR} && ./install.sh${C_RESET}\n\n"
  exit 1
fi

# Libera sudo temporariamente apenas para rodar o setup como usuario comum
echo "${TARGET_USER} ALL=(ALL) NOPASSWD:ALL" > "${SUDOERS_TMP}"
chmod 0440 "${SUDOERS_TMP}"

OVERALL_OK=1

# 2. Se houver pacote offline reims-vgpu copiado pela ISO Live, extrai antes do install.sh
if [[ -d /var/lib/reimsbox/offline && ! -x "/home/${TARGET_USER}/reims-ctl/bin/reims-ctl" ]]; then
  OFF_TAR="$(find /var/lib/reimsbox/offline -maxdepth 1 -type f \( -name '*.tar.gz' -o -name '*.tgz' -o -name '*.tar.zst' \) | head -n1 || true)"
  if [[ -n "${OFF_TAR}" ]]; then
    run_stage_ui "00b-offline-reims" "Instalando pacote offline reims-vgpu" 0 \
      su - "${TARGET_USER}" -c "mkdir -p ~/reims-ctl && tar -xf '${OFF_TAR}' -C ~/reims-ctl --strip-components=1 || tar -xf '${OFF_TAR}' -C ~/reims-ctl" || true
  fi
fi

# 3. Instalacao principal (kernel 7.3+, GPU, audio, Sway, reims-ctl, painel)
run_stage_ui "01-install" "Sistema base, kernel 7.3+, GPU e reims-ctl" 1 \
  su - "${TARGET_USER}" -c "cd '${PROJECT_DIR}' && ./install.sh" || OVERALL_OK=0

# 3. Configuracao unificada (tuning/zram, ALSA 100%, monitor/Hz, Wi-Fi NM, rEFInd, boot-mode)
if [[ -x "${PROJECT_DIR}/scripts/setup-all.sh" ]]; then
  run_stage_ui "02-setup-all" "Áudio, monitor, Wi-Fi, zram e rEFInd" 0 \
    su - "${TARGET_USER}" -c "cd '${PROJECT_DIR}' && ./scripts/setup-all.sh" || true
fi

# Desabilita o firstboot para nunca entrar em loop em boots seguintes
systemctl disable reims-firstboot.service >/dev/null 2>&1 || true

echo ""
if [[ "${OVERALL_OK}" -eq 1 ]]; then
  rm -f "${FAILED_MARKER}"
  touch "${MARKER}"
  write_state_json "done" "" "online-done"
  printf "  ${C_MINT}${C_BOLD}Configuração concluída com sucesso!${C_RESET}\n"
  printf "  ${C_DIM}No próximo boot, o Painel Visual (reimsbox-panel) abre direto.${C_RESET}\n"
  printf "  ${C_DIM}Troque a senha padrão com:${C_RESET} ${C_BOLD}passwd${C_RESET}\n"
  printf "  ${C_DIM}Reinicie com:${C_RESET} ${C_BOLD}sudo reboot${C_RESET}\n\n"
else
  echo "stage-failed" > "${FAILED_MARKER}"
  printf "  ${C_CORAL}${C_BOLD}Finalizado com erro (serviço desabilitado para evitar loop).${C_RESET}\n"
  printf "  ${C_DIM}Consulte:${C_RESET} ${C_BOLD}${LOG}${C_RESET}\n"
  printf "  ${C_DIM}Reexecutar:${C_RESET} ${C_BOLD}sudo rm -f ${FAILED_MARKER} && sudo systemctl enable --now reims-firstboot.service${C_RESET}\n\n"
  exit 1
fi
