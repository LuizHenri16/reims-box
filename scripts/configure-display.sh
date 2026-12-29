#!/usr/bin/env bash
set -euo pipefail

# Detecta AUTOMATICAMENTE todos os monitores ativos (conectores DRM com status == connected),
# gera/atualiza ~/.config/labwc/rc.xml (1 tela: MoveTo/ResizeTo fullscreen; 2+ telas: sem MoveTo
# para nao empilhar janelas), sincroniza automaticamente --displays / --resolution / --refresh-rate
# no reims-ctl e aplica a taxa de atualizacao (Hz) salva via wlr-randr.
#
# Uso:
#   ./scripts/configure-display.sh --write-rc           # atualiza labwc/rc.xml
#   ./scripts/configure-display.sh --sync-vm <nome>     # sincroniza displays/res/Hz no reims-ctl
#   ./scripts/configure-display.sh --apply-hz           # aplica modo/Hz via wlr-randr (dentro do Wayland)
#   ./scripts/configure-display.sh --ensure-hz          # reaplica so se divergir (sem flicker)

export PATH="${HOME}/.cargo/bin:${PATH}"
CFG_FILE="${HOME}/.config/reims-book/display.json"
RC_FILE="${HOME}/.config/labwc/rc.xml"
VMS_DIR="${HOME}/.local/share/reims-ctl/vms"
DO_RC=0
DO_HZ=0
ENSURE_ONLY=0
SYNC_VM=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --write-rc) DO_RC=1; shift ;;
    --apply-hz) DO_HZ=1; shift ;;
    --ensure-hz) DO_HZ=1; ENSURE_ONLY=1; shift ;;
    --sync-vm)
      SYNC_VM="${2:-}"
      shift 2
      ;;
    -h|--help)
      echo "Uso: $0 [--write-rc] [--sync-vm <nome>] [--apply-hz] [--ensure-hz]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: $1"
      exit 1
      ;;
  esac
done

if [[ "${DO_RC}" -eq 0 && "${DO_HZ}" -eq 0 && -z "${SYNC_VM}" ]]; then
  DO_RC=1
  DO_HZ=1
fi

# Lista conectores conectados (eDP-* primeiro, depois DP/HDMI/demais), no maximo 4 (limite do reims-vgpu)
# Formato por linha: <dir>|<name>|<native_res>
detect_all_connectors() {
  local edp_list=()
  local ext_list=()
  local status_file
  for status_file in /sys/class/drm/card*-*/status; do
    [[ -r "${status_file}" ]] || continue
    local st
    st="$(tr -d ' \r\n' < "${status_file}" 2>/dev/null || true)"
    [[ "${st}" == "connected" ]] || continue
    local dir base name res
    dir="$(dirname "${status_file}")"
    base="$(basename "${dir}")"
    name="${base#card*-}"
    res=""
    if [[ -r "${dir}/modes" ]]; then
      res="$(awk '/^[0-9]+x[0-9]+$/ {print; exit}' "${dir}/modes" 2>/dev/null || true)"
    fi
    [[ "${res}" =~ ^[0-9]+x[0-9]+$ ]] || res="1920x1080"
    if [[ "${name}" == eDP-* ]]; then
      edp_list+=("${dir}|${name}|${res}")
    else
      ext_list+=("${dir}|${name}|${res}")
    fi
  done
  local all=("${edp_list[@]}" "${ext_list[@]}")
  local count=0
  local entry
  for entry in "${all[@]}"; do
    [[ -n "${entry}" ]] || continue
    echo "${entry}"
    count=$((count + 1))
    [[ "${count}" -ge 4 ]] && break
  done
}

read_saved_cfg() {
  if [[ -f "${CFG_FILE}" ]] && command -v python3 >/dev/null 2>&1; then
    python3 - "${CFG_FILE}" <<'PY'
import json, sys
try:
    d = json.loads(open(sys.argv[1], encoding="utf-8").read())
    print(f"{d.get('resolution','')}|{d.get('refresh_hz','')}|{d.get('layout','right')}")
except Exception:
    print("||right")
PY
  else
    echo "||right"
  fi
}

mapfile -t CONN_ROWS < <(detect_all_connectors)
DISP_COUNT="${#CONN_ROWS[@]}"

CONN_DIR=""
CONN_NAME=""
PRIMARY_RES="1920x1080"
RES_LIST=()
for row in "${CONN_ROWS[@]}"; do
  [[ -n "${row}" ]] || continue
  IFS='|' read -r r_dir r_name r_res <<< "${row}"
  if [[ -z "${CONN_NAME}" ]]; then
    CONN_DIR="${r_dir}"
    CONN_NAME="${r_name}"
    PRIMARY_RES="${r_res}"
  fi
  RES_LIST+=("${r_res}")
done

SAVED_INFO="$(read_saved_cfg)"
IFS='|' read -r SAVED_RES SAVED_HZ SAVED_LAYOUT <<< "${SAVED_INFO}"
[[ -n "${SAVED_LAYOUT}" ]] || SAVED_LAYOUT="right"

if [[ "${DISP_COUNT}" -eq 0 ]]; then
  DISP_COUNT=1
  if [[ "${SAVED_RES}" =~ ^[0-9]+x[0-9]+$ ]]; then
    PRIMARY_RES="${SAVED_RES}"
  fi
  RES_LIST=("${PRIMARY_RES}")
elif [[ "${DISP_COUNT}" -eq 1 && "${SAVED_RES}" =~ ^[0-9]+x[0-9]+$ ]]; then
  PRIMARY_RES="${SAVED_RES}"
  RES_LIST=("${SAVED_RES}")
fi

RES_CSV="$(IFS=,; echo "${RES_LIST[*]}")"
DISP_W="${PRIMARY_RES%x*}"
DISP_H="${PRIMARY_RES#*x}"

# 1. Atualiza ~/.config/labwc/rc.xml
#    - 1 tela: MoveTo 0,0 + ResizeTo WxH (garante preenchimento em tela cheia)
#    - 2+ telas: remove MoveTo/ResizeTo para o reims-vgpu posicionar cada janela em seu monitor!
if [[ "${DO_RC}" -eq 1 ]]; then
  mkdir -p "${HOME}/.config/labwc"
  if [[ "${DISP_COUNT}" -ge 2 ]]; then
    WINDOW_RULE_BLOCK='    <windowRule identifier="*" serverDecoration="no" />'
    RC_MARKER="serverDecoration=\"no\" />"
  else
    WINDOW_RULE_BLOCK="    <windowRule identifier=\"*\" serverDecoration=\"no\">
      <action name=\"MoveTo\" x=\"0\" y=\"0\"/>
      <action name=\"ResizeTo\" width=\"${DISP_W}\" height=\"${DISP_H}\"/>
    </windowRule>"
    RC_MARKER="ResizeTo\" width=\"${DISP_W}\" height=\"${DISP_H}\""
  fi

  if [[ ! -f "${RC_FILE}" ]] || ! grep -q "${RC_MARKER}" "${RC_FILE}" 2>/dev/null || ! grep -q "XF86AudioRaiseVolume" "${RC_FILE}" 2>/dev/null; then
    cat > "${RC_FILE}" <<EOF
<?xml version="1.0"?>
<labwc_config>
  <core>
    <decoration>server</decoration>
    <gap>0</gap>
  </core>
  <windowRules>
${WINDOW_RULE_BLOCK}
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
    <!-- Libera teclas de volume e brilho para passar direto ao macOS -->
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

# 2. Sincroniza automaticamente telas, resolucoes e refresh-rate nativos no reims-ctl
if [[ -n "${SYNC_VM}" ]] && command -v reims-ctl >/dev/null 2>&1; then
  VM_TOML="${VMS_DIR}/${SYNC_VM}/vm.toml"
  if [[ -f "${VM_TOML}" ]]; then
    # So altera se a VM nao estiver rodando
    if ! reims-ctl list 2>/dev/null | grep -iE "(^|[[:space:]])${SYNC_VM}([[:space:]]|$)" | grep -qiE "running|active"; then
      ARGS=(set "${SYNC_VM}" --displays "${DISP_COUNT}" --resolution "${RES_CSV}" --borderless true)
      if [[ -n "${SAVED_HZ}" && "${SAVED_HZ}" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
        ARGS+=(--refresh-rate "${SAVED_HZ}")
      fi
      echo "==> Sincronizando ${DISP_COUNT} tela(s) (${RES_CSV}) na VM '${SYNC_VM}'..."
      reims-ctl "${ARGS[@]}" >/dev/null 2>&1 || true
    fi
  fi
fi

# 3. Aplica/confirma a taxa de atualizacao (Hz) e a posicao multi-monitor via wlr-randr
if [[ "${DO_HZ}" -eq 1 ]] && command -v wlr-randr >/dev/null 2>&1; then
  if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
    UID_NUM="$(id -u)"
    if [[ -d "/run/user/${UID_NUM}" ]]; then
      for sock in "/run/user/${UID_NUM}"/wayland-*; do
        [[ -e "${sock}" && "${sock}" != *.lock ]] || continue
        export WAYLAND_DISPLAY="$(basename "${sock}")"
        break
      done
    fi
  fi

  if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
    # Aplica posicionamento multi-monitor salvo (above / below / left / right)
    if [[ "${DISP_COUNT}" -ge 2 ]]; then
      MON_SPEC="$(for row in "${CONN_ROWS[@]}"; do IFS='|' read -r _ rn rr <<< "${row}"; echo "${rn}:${rr}"; done | paste -sd, -)"
      POS_ARGS="$(python3 - "${MON_SPEC}" "${SAVED_LAYOUT}" <<'PY'
import re, sys
spec, layout = sys.argv[1], sys.argv[2]
dims = []
for part in spec.split(","):
    if ":" not in part:
        continue
    name, res = part.split(":", 1)
    m = re.match(r"^(\d+)x(\d+)$", res)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (1920, 1080)
    dims.append((name, w, h))
if len(dims) < 2:
    sys.exit(0)
pn, pw, ph = dims[0]
raw = [(pn, 0, 0)]
ext = dims[1:]
if layout == "above":
    y = 0
    for n, w, h in ext:
        y -= h
        raw.append((n, (pw - w) // 2, y))
elif layout == "below":
    y = ph
    for n, w, h in ext:
        raw.append((n, (pw - w) // 2, y))
        y += h
elif layout == "left":
    x = 0
    for n, w, h in ext:
        x -= w
        raw.append((n, x, (ph - h) // 2))
else:
    x = pw
    for n, w, h in ext:
        raw.append((n, x, (ph - h) // 2))
        x += w
mx, my = min(x for _, x, _ in raw), min(y for _, _, y in raw)
print(" ".join(f"--output {n} --pos {x - mx},{y - my}" for n, x, y in raw))
PY
)"
      if [[ -n "${POS_ARGS}" ]]; then
        # shellcheck disable=SC2086
        wlr-randr ${POS_ARGS} >/dev/null 2>&1 || true
      fi
    fi

    if [[ -n "${SAVED_HZ}" && "${SAVED_HZ}" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
      MAX_TRIES=10
      [[ "${ENSURE_ONLY}" -eq 1 ]] && MAX_TRIES=1
      for _attempt in $(seq 1 "${MAX_TRIES}"); do
        WLR_OUT="$(wlr-randr 2>/dev/null || true)"
        if [[ -n "${WLR_OUT}" ]]; then
          EXACT_INFO="$(printf '%s\n' "${WLR_OUT}" | python3 - "${CONN_NAME}" "${DISP_W}x${DISP_H}" "${SAVED_HZ}" "${ENSURE_ONLY}" <<'PY'
import re, sys
conn, res, target_s, ensure_s = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
target = float(target_s)
ensure = ensure_s == "1"
cur = ""
best = None
current_hz = None
for line in sys.stdin:
    if line and not line[0].isspace():
        cur = line.split()[0].strip()
        continue
    if conn and cur != conn:
        continue
    m = re.search(r"(\d+x\d+)\s*px,\s*([0-9]+(?:\.[0-9]+)?)\s*Hz", line)
    if m and m.group(1) == res:
        hz = float(m.group(2))
        if "current" in line:
            current_hz = hz
        diff = abs(hz - target)
        if best is None or diff < best[0]:
            best = (diff, f"{cur}|{res}@{m.group(2)}Hz")
if ensure and current_hz is not None and abs(current_hz - target) <= 2.5:
    sys.exit(0)
if best and best[0] <= 2.5:
    print(best[1])
PY
)"
          if [[ -n "${EXACT_INFO}" ]]; then
            OUT_CONN="${EXACT_INFO%%|*}"
            EXACT_MODE="${EXACT_INFO##*|}"
            echo "==> Aplicando modo exato no monitor (${OUT_CONN}): ${EXACT_MODE}"
            if wlr-randr --output "${OUT_CONN}" --mode "${EXACT_MODE}" >/dev/null 2>&1; then
              break
            fi
          elif [[ "${ENSURE_ONLY}" -eq 1 ]]; then
            break
          fi
        fi
        sleep 0.5
      done
    fi
  fi
fi
