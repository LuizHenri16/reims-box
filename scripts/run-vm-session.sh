#!/usr/bin/env bash
set -euo pipefail

# Inicia a VM via reims-ctl e MANTEM a sessao Wayland (labwc -S) viva enquanto
# o processo da VM estiver rodando. Quando o macOS desliga, o script termina e
# o labwc -S fecha junto de forma limpa.

export PATH="${HOME}/reims-ctl/bin:${HOME}/.cargo/bin:${PATH}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "${SCRIPT_DIR}/lib-paths.sh" ]]; then
  # shellcheck source=scripts/lib-paths.sh
  source "${SCRIPT_DIR}/lib-paths.sh"
  reims_init_paths
fi
if [[ -f "${SCRIPT_DIR}/lib-session.sh" ]]; then
  # shellcheck source=/dev/null
  source "${SCRIPT_DIR}/lib-session.sh"
  reims_maybe_prefer_wayland_sdl
fi
if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
  bash "${SCRIPT_DIR}/configure-display.sh" --apply-hz || true
fi
# Exporta REIMS_VGPU_WINDOW_REFRESH_RATE somente quando ha 1 tela ativa ou todas usam o mesmo Hz
# (evita limitar monitor externo de 120Hz ao Hz de um eDP-1 de 60Hz).
DISP_CFG="$(reims_cfg_file display.json 2>/dev/null || echo "${HOME}/.config/reims-box/display.json")"
if [[ -f "${DISP_CFG}" ]] && command -v python3 >/dev/null 2>&1; then
  SAVED_HZ="$(python3 - "${DISP_CFG}" <<'PY' 2>/dev/null || true
import json, re, sys
from pathlib import Path

d = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
mode = str(d.get("mode") or "extend").lower()
outs = d.get("outputs") if isinstance(d.get("outputs"), dict) else {}
conns = []
drm = Path("/sys/class/drm")
if drm.is_dir():
    for sf in sorted(drm.glob("card*-*/status")):
        try:
            if sf.read_text(encoding="utf-8", errors="ignore").strip() == "connected":
                conns.append(re.sub(r"^card\d+-", "", sf.parent.name))
        except OSError:
            pass
if mode == "internal":
    active = [c for c in conns if c.startswith("eDP-")] or conns
elif mode == "external":
    active = [c for c in conns if not c.startswith("eDP-")] or conns
else:
    active = conns

if len(active) <= 1:
    name = active[0] if active else str(d.get("primary") or "")
    oc = outs.get(name) if isinstance(outs.get(name), dict) else {}
    v = oc.get("refresh_hz") if oc.get("refresh_hz") not in (None, "") else d.get("refresh_hz")
    if v not in (None, ""):
        print(v)
else:
    hzs = []
    for name in active:
        oc = outs.get(name) if isinstance(outs.get(name), dict) else {}
        v = oc.get("refresh_hz") if oc.get("refresh_hz") not in (None, "") else (d.get("refresh_hz") if name == d.get("primary") else None)
        if v in (None, ""):
            hzs = []
            break
        hzs.append(round(float(v), 1))
    if hzs and len(set(hzs)) == 1:
        print(hzs[0])
PY
)"
  if [[ -n "${SAVED_HZ}" && "${SAVED_HZ}" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
    export REIMS_VGPU_WINDOW_REFRESH_RATE="${SAVED_HZ}"
    echo "==> REIMS_VGPU_WINDOW_REFRESH_RATE=${REIMS_VGPU_WINDOW_REFRESH_RATE}"
  fi
fi
VM_NAME="${1:-mac}"
STATE_DIR="${REIMS_STATE_DIR:-${HOME}/.local/state/reims-box}"
mkdir -p "${STATE_DIR}"
SESSION_LOG="${STATE_DIR}/last-session.log"
PID_LOG="$(mktemp)"
IDLE_PID=""
HZ_GUARD_PID=""
ORIG_GOVS=""
ORIG_EPP=""
# Registra inicio da sessao em log persistente para diagnostico rapido
echo "=== [ReimsBox Session] $(date) | VM=${VM_NAME} | Hz=${REIMS_VGPU_WINDOW_REFRESH_RATE:-auto} ===" > "${SESSION_LOG}"

is_on_battery() {
  local bst
  for bst in /sys/class/power_supply/BAT*/status; do
    if [[ -r "${bst}" ]] && [[ "$(cat "${bst}" 2>/dev/null || true)" == "Discharging" ]]; then
      return 0
    fi
  done
  return 1
}

set_cpu_gov() {
  local target="$1"
  for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    [[ -w "${g}" ]] || continue
    echo "${target}" > "${g}" 2>/dev/null || true
  done
}

set_cpu_epp() {
  local target="$1"
  for e in /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference; do
    [[ -w "${e}" ]] || continue
    echo "${target}" > "${e}" 2>/dev/null || true
  done
}

if ls /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor >/dev/null 2>&1; then
  ORIG_GOVS="$(awk 'FNR==1{print; exit}' /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>/dev/null || true)"
fi
if ls /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference >/dev/null 2>&1; then
  ORIG_EPP="$(awk 'FNR==1{print; exit}' /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference 2>/dev/null || true)"
fi

if is_on_battery; then
  set_cpu_gov "powersave"
  set_cpu_epp "balance_power"
else
  set_cpu_gov "performance"
  set_cpu_epp "performance"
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
  if [[ -n "${ORIG_EPP}" ]]; then
    set_cpu_epp "${ORIG_EPP}"
  fi
  rm -f "${PID_LOG}"
  if [[ -n "${SLEEP_FLAG:-}" ]]; then
    rm -f "${SLEEP_FLAG}"
  fi
}
trap cleanup EXIT

# Opcional: desliga a tela fisica via swayidle (power off nativo do Sway ou wlopm no labwc)
# e reaplica os Hz configurados automaticamente ao acordar, sem deixar o hz_guard religar a tela.
SLEEP_FILE="$(reims_cfg_file screen-sleep-mins 2>/dev/null || echo "${HOME}/.config/reims-box/screen-sleep-mins")"
SLEEP_FLAG="${STATE_DIR}/screen-sleeping"
rm -f "${SLEEP_FLAG}"
if declare -F reims_find_sway_sock >/dev/null 2>&1; then
  SWAYSOCK_FOUND="$(reims_find_sway_sock 2>/dev/null || true)"
  if [[ -n "${SWAYSOCK_FOUND}" ]]; then
    export SWAYSOCK="${SWAYSOCK_FOUND}"
  fi
fi
if [[ -f "${SLEEP_FILE}" ]] && command -v swayidle >/dev/null 2>&1; then
  MINS="$(tr -d ' \r\n' < "${SLEEP_FILE}" 2>/dev/null || true)"
  if [[ "${MINS}" =~ ^[0-9]+$ ]] && [[ "${MINS}" -ge 1 ]]; then
    SECS="$((MINS * 60))"
    SLEEP_ACTION="${SCRIPT_DIR}/screen-sleep-action.sh"
    if [[ -n "${SWAYSOCK:-}" && -S "${SWAYSOCK}" ]] && command -v swaymsg >/dev/null 2>&1; then
      echo "==> swayidle ativo: desligar tela apos ${MINS} min (${SECS}s; ignora enquanto houver audio/midia ativa)" >> "${SESSION_LOG}"
      swayidle -w \
        timeout "${SECS}" "bash '${SLEEP_ACTION}' off" \
        resume "bash '${SLEEP_ACTION}' on" \
        before-sleep "bash '${SLEEP_ACTION}' force-off" \
        after-resume "bash '${SLEEP_ACTION}' on" >> "${SESSION_LOG}" 2>&1 &
      IDLE_PID="$!"
    elif command -v wlopm >/dev/null 2>&1; then
      echo "==> swayidle (wlopm) ativo: desligar tela apos ${MINS} min (${SECS}s; ignora enquanto houver audio/midia ativa)" >> "${SESSION_LOG}"
      swayidle -w \
        timeout "${SECS}" "bash '${SLEEP_ACTION}' off" \
        resume "bash '${SLEEP_ACTION}' on" \
        before-sleep "bash '${SLEEP_ACTION}' force-off" \
        after-resume "bash '${SLEEP_ACTION}' on" >> "${SESSION_LOG}" 2>&1 &
      IDLE_PID="$!"
    fi
  fi
fi

# Guardiao leve de Hz e hotplug: evita acordar CPU/python a cada 10s em tela unica 60Hz na bateria
if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
  (
    PREV_ACT=0
    sleep 3
    if [[ ! -f "${SLEEP_FLAG}" ]]; then
      bash "${SCRIPT_DIR}/configure-display.sh" --ensure-hz >/dev/null 2>&1 || true
    fi
    while true; do
      CONN_COUNT=0
      for sf in /sys/class/drm/card*-*/status; do
        [[ -r "${sf}" ]] || continue
        if [[ "$(cat "${sf}" 2>/dev/null || true)" == "connected" ]]; then
          CONN_COUNT=$((CONN_COUNT + 1))
        fi
      done
      if is_on_battery && [[ "${CONN_COUNT}" -le 1 && -z "${REIMS_VGPU_WINDOW_REFRESH_RATE:-}" ]]; then
        sleep 60
        continue
      fi
      if is_on_battery && [[ "${CONN_COUNT}" -le 1 ]]; then
        HZ_INT="${REIMS_VGPU_WINDOW_REFRESH_RATE%%.*}"
        if [[ "${HZ_INT}" =~ ^[0-9]+$ && "${HZ_INT}" -le 61 ]]; then
          sleep 60
          continue
        fi
      fi
      # Em tela unica estavel (<= 61Hz) na tomada, evita acordar python3/swaymsg a cada 10s
      if [[ "${CONN_COUNT}" -le 1 && "${PREV_ACT}" -le 1 ]]; then
        HZ_INT="${REIMS_VGPU_WINDOW_REFRESH_RATE%%.*}"
        if [[ -z "${HZ_INT}" || ( "${HZ_INT}" =~ ^[0-9]+$ && "${HZ_INT}" -le 61 ) ]]; then
          sleep 30
          if [[ -f "${SLEEP_FLAG}" ]]; then
            continue
          fi
          bash "${SCRIPT_DIR}/configure-display.sh" --ensure-hz >/dev/null 2>&1 || true
          continue
        fi
      fi
      sleep 10
      # Nunca reaplica mode/enable enquanto a tela estiver em sleep (DPMS/power off)
      if [[ -f "${SLEEP_FLAG}" ]]; then
        continue
      fi
      bash "${SCRIPT_DIR}/configure-display.sh" --ensure-hz >/dev/null 2>&1 || true
      if [[ -n "${SWAYSOCK:-}" && -S "${SWAYSOCK}" ]] && command -v swaymsg >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
        CUR_ACT="$(swaymsg -t get_outputs 2>/dev/null | python3 -c 'import json,sys; print(sum(1 for o in json.load(sys.stdin) if o.get("active")))' 2>/dev/null || echo 0)"
        if [[ "${PREV_ACT}" -ge 2 && "${CUR_ACT}" -eq 1 ]]; then
          FIRST_WIN="$(swaymsg -t get_tree 2>/dev/null | python3 -c '
import json, sys
def walk(n):
    if n.get("type") == "con" and (n.get("app_id") or n.get("window")):
        yield n.get("id")
    for ch in (n.get("nodes") or []) + (n.get("floating_nodes") or []):
        yield from walk(ch)
ids = [i for i in walk(json.load(sys.stdin)) if i]
print(ids[0] if len(ids) >= 2 else "")
' 2>/dev/null || true)"
          if [[ -n "${FIRST_WIN}" ]]; then
            swaymsg "[con_id=${FIRST_WIN}] focus" >/dev/null 2>&1 || true
          fi
        fi
        [[ "${CUR_ACT}" =~ ^[0-9]+$ ]] && PREV_ACT="${CUR_ACT}"
      fi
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
