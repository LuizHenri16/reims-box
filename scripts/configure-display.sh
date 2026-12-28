#!/usr/bin/env bash
set -euo pipefail

# Detecta o monitor ativo (conector DRM com status == connected) em tempo de execucao,
# gera/atualiza ~/.config/labwc/rc.xml com a resolucao real e aplica a taxa de atualizacao (Hz)
# salva em ~/.config/reims-book/display.json quando estiver em sessao Wayland (labwc).
# Uso:
#   ./scripts/configure-display.sh --write-rc    # atualiza labwc/rc.xml (antes de iniciar labwc)
#   ./scripts/configure-display.sh --apply-hz    # aplica modo/Hz via wlr-randr (dentro do Wayland)

CFG_FILE="${HOME}/.config/reims-book/display.json"
RC_FILE="${HOME}/.config/labwc/rc.xml"
DO_RC=0
DO_HZ=0

for arg in "$@"; do
  case "${arg}" in
    --write-rc) DO_RC=1 ;;
    --apply-hz) DO_HZ=1 ;;
    -h|--help)
      echo "Uso: $0 [--write-rc] [--apply-hz]"
      exit 0
      ;;
  esac
done

if [[ "${DO_RC}" -eq 0 && "${DO_HZ}" -eq 0 ]]; then
  DO_RC=1
  DO_HZ=1
fi

detect_connector() {
  local edp_conn=""
  local any_conn=""
  for status_file in /sys/class/drm/card*-*/status; do
    [[ -r "${status_file}" ]] || continue
    local st
    st="$(tr -d ' \r\n' < "${status_file}" 2>/dev/null || true)"
    [[ "${st}" == "connected" ]] || continue
    local dir base name
    dir="$(dirname "${status_file}")"
    base="$(basename "${dir}")"
    name="${base#card*-}"
    if [[ "${name}" == eDP-* && -z "${edp_conn}" ]]; then
      edp_conn="${dir}|${name}"
    elif [[ -z "${any_conn}" ]]; then
      any_conn="${dir}|${name}"
    fi
  done
  if [[ -n "${edp_conn}" ]]; then
    echo "${edp_conn}"
  else
    echo "${any_conn}"
  fi
}

read_saved_cfg() {
  if [[ -f "${CFG_FILE}" ]] && command -v python3 >/dev/null 2>&1; then
    python3 - "${CFG_FILE}" <<'PY'
import json, sys
try:
    d = json.loads(open(sys.argv[1], encoding="utf-8").read())
    print(f"{d.get('resolution','')}|{d.get('refresh_hz','')}")
except Exception:
    print("|")
PY
  else
    echo "|"
  fi
}

CONN_INFO="$(detect_connector)"
CONN_DIR="${CONN_INFO%%|*}"
CONN_NAME="${CONN_INFO##*|}"

DISP_RES=""
if [[ -n "${CONN_DIR}" && -r "${CONN_DIR}/modes" ]]; then
  DISP_RES="$(awk '/^[0-9]+x[0-9]+$/ {print; exit}' "${CONN_DIR}/modes" 2>/dev/null || true)"
fi

SAVED_INFO="$(read_saved_cfg)"
SAVED_RES="${SAVED_INFO%%|*}"
SAVED_HZ="${SAVED_INFO##*|}"

if [[ "${SAVED_RES}" =~ ^[0-9]+x[0-9]+$ ]]; then
  TARGET_RES="${SAVED_RES}"
elif [[ "${DISP_RES}" =~ ^[0-9]+x[0-9]+$ ]]; then
  TARGET_RES="${DISP_RES}"
else
  TARGET_RES="1920x1080"
fi

DISP_W="${TARGET_RES%x*}"
DISP_H="${TARGET_RES#*x}"

if [[ "${DO_RC}" -eq 1 ]]; then
  mkdir -p "${HOME}/.config/labwc"
  if [[ ! -f "${RC_FILE}" ]] || ! grep -q "ResizeTo\" width=\"${DISP_W}\" height=\"${DISP_H}\"" "${RC_FILE}" 2>/dev/null || ! grep -q "XF86AudioRaiseVolume" "${RC_FILE}" 2>/dev/null; then
    cat > "${RC_FILE}" <<EOF
<?xml version="1.0"?>
<labwc_config>
  <core>
    <decoration>server</decoration>
    <gap>0</gap>
  </core>
  <windowRules>
    <windowRule identifier="*" serverDecoration="no">
      <action name="MoveTo" x="0" y="0"/>
      <action name="ResizeTo" width="${DISP_W}" height="${DISP_H}"/>
    </windowRule>
  </windowRules>
  <libinput>
    <device category="touchpad">
      <tap>yes</tap>
      <tapButtonMap>lrm</tapButtonMap>
      <naturalScroll>yes</naturalScroll>
      <middleEmulation>yes</middleEmulation>
    </device>
  </libinput>
  <keyboard>
    <default />
    <!-- Limpa atalhos do labwc para passar tudo direto ao macOS -->
    <keybind key="A-Tab"><action name="None" /></keybind>
    <keybind key="A-S-Tab"><action name="None" /></keybind>
    <keybind key="A-space"><action name="None" /></keybind>
    <keybind key="A-F4"><action name="None" /></keybind>
    <keybind key="A-F11"><action name="None" /></keybind>
    <keybind key="W-Tab"><action name="None" /></keybind>
    <keybind key="W-space"><action name="None" /></keybind>
    <!-- Libera teclas de volume e brilho para passar direto ao macOS (como no cage) -->
    <keybind key="XF86AudioRaiseVolume"><action name="None" /></keybind>
    <keybind key="XF86AudioLowerVolume"><action name="None" /></keybind>
    <keybind key="XF86AudioMute"><action name="None" /></keybind>
    <keybind key="XF86AudioMicMute"><action name="None" /></keybind>
    <keybind key="XF86MonBrightnessUp"><action name="None" /></keybind>
    <keybind key="XF86MonBrightnessDown"><action name="None" /></keybind>
    <repeatRate>35</repeatRate>
    <repeatDelay>400</repeatDelay>
  </keyboard>
</labwc_config>
EOF
  fi
fi

if [[ "${DO_HZ}" -eq 1 && -n "${WAYLAND_DISPLAY:-}" && -n "${CONN_NAME}" ]] && command -v wlr-randr >/dev/null 2>&1; then
  if [[ -n "${SAVED_HZ}" && "${SAVED_HZ}" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
    EXACT_MODE="$(wlr-randr 2>/dev/null | python3 - "${CONN_NAME}" "${DISP_W}x${DISP_H}" "${SAVED_HZ}" <<'PY'
import re, sys
conn, res, target_s = sys.argv[1], sys.argv[2], sys.argv[3]
target = float(target_s)
cur = ""
best = None
for line in sys.stdin:
    if line and not line[0].isspace():
        cur = line.split()[0].strip()
        continue
    if cur != conn:
        continue
    m = re.search(r"(\d+x\d+)\s*px,\s*([0-9]+(?:\.[0-9]+)?)\s*Hz", line)
    if m and m.group(1) == res:
        hz = float(m.group(2))
        diff = abs(hz - target)
        if best is None or diff < best[0]:
            best = (diff, f"{res}@{m.group(2)}Hz")
if best and best[0] <= 2.5:
    print(best[1])
PY
)"
    if [[ -n "${EXACT_MODE}" ]]; then
      echo "==> Aplicando modo exato no monitor (${CONN_NAME}): ${EXACT_MODE}"
      wlr-randr --output "${CONN_NAME}" --mode "${EXACT_MODE}" || true
    else
      wlr-randr --output "${CONN_NAME}" --mode "${DISP_W}x${DISP_H}@${SAVED_HZ}Hz" >/dev/null 2>&1 || \
        wlr-randr --output "${CONN_NAME}" --mode "${DISP_W}x${DISP_H}" >/dev/null 2>&1 || true
    fi
  fi
fi
