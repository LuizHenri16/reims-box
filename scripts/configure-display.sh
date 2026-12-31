#!/usr/bin/env bash
set -euo pipefail

# Gerenciador automatico de monitores do ReimsBox (Sway primario + fallback labwc/wlr-randr):
# - Detecta ate 4 conectores DRM ativos (eDP-* primeiro, depois DP/HDMI/outros).
# - Respeita ~/.config/reims-box/display.json (com fallback automatico para ~/.config/reims-book).
# - Gera ~/.config/sway/config (e ~/.config/labwc/rc.xml apenas se labwc existir, como fallback).
# - Suporta toggle de teclas XF86Audio* (macos vs PipeWire do host — ~/.config/reims-box/volume-keys-mode).
# - Sincroniza --displays / --resolution / --refresh-rate nativamente no reims-ctl.
# - Aplica via swaymsg (IPC JSON nativo) quando em Sway, ou wlr-randr em sessao labwc.
#
# Uso:
#   ./scripts/configure-display.sh --write-rc
#   ./scripts/configure-display.sh --sync-vm <nome>
#   ./scripts/configure-display.sh --apply-hz
#   ./scripts/configure-display.sh --ensure-hz

export PATH="${HOME}/.cargo/bin:${PATH}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "${SCRIPT_DIR}/lib-paths.sh" ]]; then
  # shellcheck source=scripts/lib-paths.sh
  source "${SCRIPT_DIR}/lib-paths.sh"
  reims_init_paths
fi
BRIGHTNESS_SCRIPT="${SCRIPT_DIR}/brightness-control.sh"
CFG_FILE="$(reims_cfg_file display.json 2>/dev/null || echo "${HOME}/.config/reims-box/display.json")"
VOL_KEYS_FILE="$(reims_cfg_file volume-keys-mode 2>/dev/null || echo "${HOME}/.config/reims-box/volume-keys-mode")"
SWAY_CFG_FILE="${HOME}/.config/sway/config"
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

# Calcula o plano completo de telas em Python puro a partir de /sys/class/drm + display.json
PLAN_JSON="$(python3 - "${CFG_FILE}" <<'PY'
import json, re, sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
cfg = {}
if cfg_path.is_file():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cfg = loaded
    except Exception:
        pass

mode = str(cfg.get("mode") or "extend").strip().lower()
if mode not in ("extend", "mirror", "internal", "external"):
    mode = "extend"
layout = str(cfg.get("layout") or "right").strip().lower()
if layout not in ("above", "below", "left", "right"):
    layout = "right"
primary = str(cfg.get("primary") or "").strip()
outputs_cfg = cfg.get("outputs") if isinstance(cfg.get("outputs"), dict) else {}

edp, ext = [], []
drm = Path("/sys/class/drm")
if drm.is_dir():
    for sf in sorted(drm.glob("card*-*/status")):
        try:
            if sf.read_text(encoding="utf-8", errors="ignore").strip() != "connected":
                continue
        except OSError:
            continue
        cd = sf.parent
        name = re.sub(r"^card\d+-", "", cd.name)
        valid_modes = []
        mf = cd / "modes"
        if mf.is_file():
            for line in mf.read_text(encoding="utf-8", errors="ignore").splitlines():
                m = line.strip()
                if re.match(r"^\d+x\d+$", m) and m not in valid_modes:
                    valid_modes.append(m)
        res = valid_modes[0] if valid_modes else "1920x1080"
        item = {"name": name, "native_res": res, "valid_modes": valid_modes}
        (edp if name.startswith("eDP-") else ext).append(item)

mons = (edp + ext)[:4]
names = [m["name"] for m in mons]
if not mons:
    mons = [{"name": "", "native_res": str(cfg.get("resolution") or "1920x1080")}]
    names = [""]

if primary not in names:
    primary = names[0]

# Ordena com o monitor principal primeiro (Display 0 do reims-vgpu)
ordered = [m for m in mons if m["name"] == primary] + [m for m in mons if m["name"] != primary]

# Aplica overrides individuais (ignora resolucao invalida para evitar vazamento entre telas)
for m in ordered:
    oc = outputs_cfg.get(m["name"]) if isinstance(outputs_cfg.get(m["name"]), dict) else {}
    s_res = str(oc.get("resolution") or (cfg.get("resolution") if m["name"] == primary else "") or "").strip()
    valid_modes = m.get("valid_modes") or []
    if re.match(r"^\d+x\d+$", s_res) and (not valid_modes or s_res in valid_modes):
        m["res"] = s_res
    else:
        m["res"] = m["native_res"]
    s_hz = oc.get("refresh_hz") if oc.get("refresh_hz") not in (None, "") else (cfg.get("refresh_hz") if m["name"] == primary else None)
    m["hz"] = float(s_hz) if s_hz not in (None, "") else None
    s_sc = oc.get("scale")
    sc_val = float(s_sc) if s_sc not in (None, "") else 1.0
    m["scale"] = sc_val if sc_val > 0 else 1.0
    m["vrr"] = bool(oc.get("vrr", False))

# Filtra ativos conforme modo
if mode == "internal":
    active = [m for m in ordered if m["name"].startswith("eDP-")] or ordered[:1]
elif mode == "external":
    active = [m for m in ordered if not m["name"].startswith("eDP-")] or ordered[:1]
else:
    active = list(ordered)
active_names = {m["name"] for m in active}
disabled = [m["name"] for m in ordered if m["name"] not in active_names and m["name"]]

# Calcula posicoes usando dimensoes logicas (divididas pela escala)
if mode == "mirror":
    pos_map = {m["name"]: (0, 0) for m in active}
elif len(active) == 1:
    pos_map = {active[0]["name"]: (0, 0)}
else:
    dims = []
    for m in active:
        mm = re.match(r"^(\d+)x(\d+)$", m["res"])
        rw, rh = (int(mm.group(1)), int(mm.group(2))) if mm else (1920, 1080)
        sc = float(m.get("scale") or 1.0) or 1.0
        dims.append((m["name"], max(1, int(round(rw / sc))), max(1, int(round(rh / sc)))))
    pn, pw, ph = dims[0]
    raw = [(pn, 0, 0)]
    if layout == "above":
        y = 0
        for n, w, h in dims[1:]:
            y -= h
            raw.append((n, (pw - w) // 2, y))
    elif layout == "below":
        y = ph
        for n, w, h in dims[1:]:
            raw.append((n, (pw - w) // 2, y))
            y += h
    elif layout == "left":
        x = 0
        for n, w, h in dims[1:]:
            x -= w
            raw.append((n, x, (ph - h) // 2))
    else:
        x = pw
        for n, w, h in dims[1:]:
            raw.append((n, x, (ph - h) // 2))
            x += w
    mx, my = min(x for _, x, _ in raw), min(y for _, _, y in raw)
    pos_map = {n: (x - mx, y - my) for n, x, y in raw}

for m in active:
    px, py = pos_map.get(m["name"], (0, 0))
    m["x"], m["y"] = px, py

# So trava --refresh-rate unico no reims-ctl quando ha 1 tela ou todas usam o mesmo Hz
hz_vals = [m["hz"] for m in active]
if len(active) == 1:
    sync_hz = hz_vals[0]
elif all(v is not None for v in hz_vals) and len({round(v, 1) for v in hz_vals}) == 1:
    sync_hz = hz_vals[0]
else:
    sync_hz = None

print(json.dumps({
    "mode": mode,
    "layout": layout,
    "primary": primary,
    "active": active,
    "disabled": disabled,
    "display_count": max(1, len(active)),
    "res_csv": ",".join(m["res"] for m in active),
    "primary_res": active[0]["res"],
    "primary_hz": active[0]["hz"],
    "sync_hz": sync_hz,
}))
PY
)"

DISP_COUNT="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["display_count"])' "${PLAN_JSON}")"
PRIMARY_RES="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["primary_res"])' "${PLAN_JSON}")"
SYNC_HZ="$(python3 -c 'import json,sys; v=json.loads(sys.argv[1])["sync_hz"]; print("auto" if v is None else v)' "${PLAN_JSON}")"
RES_CSV="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["res_csv"])' "${PLAN_JSON}")"
DISP_W="${PRIMARY_RES%x*}"
DISP_H="${PRIMARY_RES#*x}"

# 1. Atualiza ~/.config/sway/config (compositor primario)
if [[ "${DO_RC}" -eq 1 ]]; then
  mkdir -p "${HOME}/.config/sway"
  SWAY_OUTPUT_LINES="$(python3 - "${PLAN_JSON}" <<'PY'
import json, sys
plan = json.loads(sys.argv[1])
lines = ["output * bg #000000 solid_color"]
for dname in plan.get("disabled", []):
    lines.append(f'output "{dname}" disable')
for m in plan.get("active", []):
    name = m["name"]
    if not name:
        continue
    res = m["res"]
    hz = m["hz"]
    mode_str = f"{res}@{hz:g}Hz" if hz is not None else res
    scale = m["scale"]
    px, py = m["x"], m["y"]
    vrr = "on" if m.get("vrr") else "off"
    lines.append(f'output "{name}" enable mode {mode_str} scale {scale:g} pos {px} {py} adaptive_sync {vrr}')
print("\n".join(lines))
PY
)"
  cat > "${SWAY_CFG_FILE}" <<EOF
# Gerado automaticamente pelo ReimsBox (configure-display.sh).
# Configuracao minimalista para VM macOS borderless e painel kiosk.
xwayland enable
default_border none
default_floating_border none
hide_edge_borders both
gaps inner 0
gaps outer 0
focus_follows_mouse no
mouse_warping none

${SWAY_OUTPUT_LINES}

input "type:touchpad" {
    tap enabled
    tap_button_map lrm
    natural_scroll enabled
    middle_emulation enabled
}

input "type:keyboard" {
    repeat_rate 35
    repeat_delay 400
}

for_window [app_id=".*"] border none
for_window [class=".*"] border none
# Impede que o SDL3/Wayland (reims-vgpu) bloqueie os atalhos reservados do host (ex.: Fn+brilho)
for_window [app_id="reims-vgpu"] shortcuts_inhibitor disable

# Todos os atalhos (Cmd+Tab, Option+Tab, XF86Audio*, etc.) vao direto para o macOS.
# Atalhos reservados do host:
bindsym --locked XF86MonBrightnessUp exec bash "${BRIGHTNESS_SCRIPT}" up
bindsym --locked XF86MonBrightnessDown exec bash "${BRIGHTNESS_SCRIPT}" down
bindsym Control+Mod1+Tab focus next
bindsym Control+Mod1+Shift+Tab focus prev
bindsym Control+Mod1+Shift+q exit
EOF
  VOL_KEYS_MODE="macos"
  if [[ -f "${VOL_KEYS_FILE}" ]]; then
    RAW_VK="$(tr -d ' \r\n' < "${VOL_KEYS_FILE}" 2>/dev/null || true)"
    [[ "${RAW_VK}" == "host" ]] && VOL_KEYS_MODE="host"
  fi
  if [[ "${VOL_KEYS_MODE}" == "host" ]]; then
    cat >> "${SWAY_CFG_FILE}" <<'EOF'
# Teclas fisicas de volume mapeadas no PipeWire do host (#10)
bindsym --locked XF86AudioRaiseVolume exec pactl set-sink-volume @DEFAULT_SINK@ +5%
bindsym --locked XF86AudioLowerVolume exec pactl set-sink-volume @DEFAULT_SINK@ -5%
bindsym --locked XF86AudioMute exec pactl set-sink-mute @DEFAULT_SINK@ toggle
bindsym --locked XF86AudioMicMute exec pactl set-source-mute @DEFAULT_SOURCE@ toggle
EOF
  fi

  # Fallback: atualiza ~/.config/labwc/rc.xml apenas se labwc estiver instalado
  if command -v labwc >/dev/null 2>&1; then
    mkdir -p "${HOME}/.config/labwc"
    if [[ "${DISP_COUNT}" -ge 2 ]]; then
      WINDOW_RULE_BLOCK='    <windowRule identifier="*" serverDecoration="no" />'
    else
      WINDOW_RULE_BLOCK="    <windowRule identifier=\"*\" serverDecoration=\"no\">
      <action name=\"MoveTo\" x=\"0\" y=\"0\"/>
      <action name=\"ResizeTo\" width=\"${DISP_W}\" height=\"${DISP_H}\"/>
    </windowRule>"
    fi
    if [[ "${VOL_KEYS_MODE}" == "host" ]]; then
      LABWC_VOL_BINDS='    <keybind key="XF86AudioRaiseVolume"><action name="Execute" command="pactl set-sink-volume @DEFAULT_SINK@ +5%" /></keybind>
    <keybind key="XF86AudioLowerVolume"><action name="Execute" command="pactl set-sink-volume @DEFAULT_SINK@ -5%" /></keybind>
    <keybind key="XF86AudioMute"><action name="Execute" command="pactl set-sink-mute @DEFAULT_SINK@ toggle" /></keybind>
    <keybind key="XF86AudioMicMute"><action name="Execute" command="pactl set-source-mute @DEFAULT_SOURCE@ toggle" /></keybind>'
    else
      LABWC_VOL_BINDS='    <keybind key="XF86AudioRaiseVolume"><action name="None" /></keybind>
    <keybind key="XF86AudioLowerVolume"><action name="None" /></keybind>
    <keybind key="XF86AudioMute"><action name="None" /></keybind>
    <keybind key="XF86AudioMicMute"><action name="None" /></keybind>'
    fi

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
    <!-- Atalho seguro do host para alternar telas da VM se desconectar monitor externo -->
    <keybind key="C-A-Tab"><action name="NextWindow" /></keybind>
    <keybind key="C-A-S-Tab"><action name="PreviousWindow" /></keybind>
    <!-- Teclas de volume (${VOL_KEYS_MODE}) e brilho fisico no host -->
${LABWC_VOL_BINDS}
    <keybind key="XF86MonBrightnessUp"><action name="Execute" command="bash ${BRIGHTNESS_SCRIPT} up" /></keybind>
    <keybind key="XF86MonBrightnessDown"><action name="Execute" command="bash ${BRIGHTNESS_SCRIPT} down" /></keybind>
    <repeatRate>35</repeatRate>
    <repeatDelay>400</repeatDelay>
  </keyboard>
</labwc_config>
EOF
  fi
fi

# 2. Sincroniza displays, resolucoes e refresh-rate nativos no reims-ctl
if [[ -n "${SYNC_VM}" ]] && command -v reims-ctl >/dev/null 2>&1; then
  VM_TOML="${VMS_DIR}/${SYNC_VM}/vm.toml"
  if [[ -f "${VM_TOML}" ]]; then
    if ! reims-ctl list 2>/dev/null | grep -iE "(^|[[:space:]])${SYNC_VM}([[:space:]]|$)" | grep -qiE "running|active"; then
      ARGS=(set "${SYNC_VM}" --displays "${DISP_COUNT}" --resolution "${RES_CSV}" --borderless true --refresh-rate "${SYNC_HZ}")
      echo "==> Sincronizando ${DISP_COUNT} tela(s) (${RES_CSV}, Hz=${SYNC_HZ}) na VM '${SYNC_VM}'..."
      reims-ctl "${ARGS[@]}" >/dev/null 2>&1 || true
    fi
  fi
fi

# 3. Aplica via swaymsg (primario, IPC JSON nativo) ou wlr-randr (fallback labwc)
if [[ "${DO_HZ}" -eq 1 ]]; then
  UID_NUM="$(id -u)"
  if [[ -z "${SWAYSOCK:-}" && -d "/run/user/${UID_NUM}" ]]; then
    for sock in "/run/user/${UID_NUM}"/sway-ipc.*.sock; do
      if [[ -S "${sock}" ]]; then
        export SWAYSOCK="${sock}"
        break
      fi
    done
  fi

  if [[ -n "${SWAYSOCK:-}" && -S "${SWAYSOCK}" ]] && command -v swaymsg >/dev/null 2>&1; then
    MAX_TRIES=10
    [[ "${ENSURE_ONLY}" -eq 1 ]] && MAX_TRIES=1
    for _attempt in $(seq 1 "${MAX_TRIES}"); do
      SWAY_JSON="$(swaymsg -t get_outputs 2>/dev/null || true)"
      if [[ -n "${SWAY_JSON}" ]]; then
        SWAY_CMDS="$(python3 - "${PLAN_JSON}" "${ENSURE_ONLY}" "${SWAY_JSON}" <<'PY'
import json, sys
plan = json.loads(sys.argv[1])
ensure = sys.argv[2] == "1"
outputs = json.loads(sys.argv[3])
live = {str(o.get("name")): o for o in outputs if isinstance(o, dict) and o.get("name")}
cmds = []

for dname in plan.get("disabled", []):
    lv = live.get(dname)
    if lv and lv.get("active", False):
        cmds.append(f'output "{dname}" disable')

for m in plan.get("active", []):
    name = m["name"]
    lv = live.get(name)
    if not lv:
        continue
    res = m["res"]
    target_hz = m["hz"]
    scale = float(m["scale"])
    px, py = int(m["x"]), int(m["y"])
    vrr_want = "enabled" if m.get("vrr") else "disabled"

    cur_mode = lv.get("current_mode") or {}
    cur_res = f"{cur_mode.get('width')}x{cur_mode.get('height')}" if cur_mode.get("width") else ""
    cur_hz = float(cur_mode.get("refresh", 0)) / 1000.0 if cur_mode.get("refresh") else None
    cur_scale = float(lv.get("scale") or 1.0)
    rect = lv.get("rect") or {}
    cur_x, cur_y = int(rect.get("x", 0)), int(rect.get("y", 0))
    is_active = bool(lv.get("active", False))
    is_powered_off = (lv.get("power") is False) or (lv.get("dpms") is False)
    cur_vrr = str(lv.get("adaptive_sync_status") or "disabled").lower()
    if ensure and is_powered_off:
        # Nao acorda a tela enquanto estiver em sleep (power/dpms off)
        continue

    modes = lv.get("modes") or []
    live_res_set = {f"{md['width']}x{md['height']}" for md in modes if md.get("width") and md.get("height")}
    eff_res = res if (not live_res_set or res in live_res_set) else (cur_res or res)

    chosen_mode = None
    mode_diff = False
    if target_hz is not None:
        cands = []
        for md in modes:
            if f"{md.get('width')}x{md.get('height')}" == eff_res and md.get("refresh"):
                hz_f = float(md["refresh"]) / 1000.0
                cands.append((abs(hz_f - target_hz), f"{md['refresh']/1000.0:.6f}".rstrip("0").rstrip("."), hz_f))
        if cands:
            cands.sort(key=lambda t: t[0])
            if cands[0][0] <= 2.5 and (cur_res != eff_res or cur_hz is None or abs(cur_hz - cands[0][2]) > 0.5):
                chosen_mode = f"{eff_res}@{cands[0][1]}Hz"
                mode_diff = True
    elif cur_res != eff_res and eff_res in live_res_set:
        chosen_mode = eff_res
        mode_diff = True

    scale_diff = abs(cur_scale - scale) > 0.02
    pos_diff = cur_x != px or cur_y != py
    vrr_diff = cur_vrr != vrr_want
    if ensure and not (not is_active or mode_diff or scale_diff or pos_diff or vrr_diff):
        continue
    if not is_active or mode_diff or scale_diff or pos_diff or vrr_diff:
        parts = [f'output "{name}"', "enable"]
        if chosen_mode:
            parts.append(f"mode {chosen_mode}")
        if scale_diff or not is_active:
            parts.append(f"scale {scale:g}")
        if pos_diff or not is_active:
            parts.append(f"pos {px} {py}")
        if vrr_diff:
            parts.append("adaptive_sync on" if m.get("vrr") else "adaptive_sync off")
        cmds.append(" ".join(parts))

for c in cmds:
    print(c)
PY
)"
        if [[ -n "${SWAY_CMDS}" ]]; then
          OK_ALL=1
          while IFS= read -r scmd; do
            [[ -n "${scmd}" ]] || continue
            echo "==> swaymsg ${scmd}"
            if ! SWAY_ERR="$(swaymsg "${scmd}" 2>&1)"; then
              echo "[AVISO] swaymsg falhou: ${SWAY_ERR}" >&2
              OK_ALL=0
            fi
          done <<< "${SWAY_CMDS}"
          [[ "${OK_ALL}" -eq 1 ]] && break
        else
          break
        fi
      fi
      sleep 0.5
    done
  elif command -v wlr-randr >/dev/null 2>&1; then
    if [[ -z "${WAYLAND_DISPLAY:-}" && -d "/run/user/${UID_NUM}" ]]; then
      for sock in "/run/user/${UID_NUM}"/wayland-*; do
        [[ -e "${sock}" && "${sock}" != *.lock ]] || continue
        export WAYLAND_DISPLAY="$(basename "${sock}")"
        break
      done
    fi

    if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
      MAX_TRIES=10
      [[ "${ENSURE_ONLY}" -eq 1 ]] && MAX_TRIES=1
      for _attempt in $(seq 1 "${MAX_TRIES}"); do
        WLR_OUT="$(wlr-randr 2>/dev/null || true)"
        if [[ -n "${WLR_OUT}" ]]; then
          CMD_LINE="$(python3 - "${PLAN_JSON}" "${ENSURE_ONLY}" "${WLR_OUT}" <<'PY'
import json, re, sys
plan = json.loads(sys.argv[1])
ensure = sys.argv[2] == "1"
wlr_text = sys.argv[3]

# Parser wlr-randr
live = {}
cur = ""
for raw in wlr_text.splitlines():
    if raw and not raw[0].isspace():
        cur = raw.split()[0].strip()
        live[cur] = {"modes": [], "cur_res": None, "cur_hz": None, "x": 0, "y": 0, "scale": 1.0, "enabled": True}
        continue
    if not cur:
        continue
    s = raw.strip()
    if s.startswith("Enabled:"):
        live[cur]["enabled"] = s.split(":", 1)[1].strip().lower() == "yes"
    elif s.startswith("Scale:"):
        try:
            live[cur]["scale"] = float(s.split(":", 1)[1].strip())
        except ValueError:
            pass
    elif s.startswith("Position:"):
        pm = re.match(r"Position:\s*(-?\d+)\s*,\s*(-?\d+)", s)
        if pm:
            live[cur]["x"], live[cur]["y"] = int(pm.group(1)), int(pm.group(2))
    else:
        mm = re.search(r"(\d+x\d+)\s*px,\s*([0-9]+(?:\.[0-9]+)?)\s*Hz", raw)
        if mm:
            r_str, hz_str = mm.group(1), mm.group(2)
            live[cur]["modes"].append((r_str, float(hz_str), hz_str))
            if "current" in raw:
                live[cur]["cur_res"] = r_str
                live[cur]["cur_hz"] = float(hz_str)

args = []
needs_apply = False
for dname in plan.get("disabled", []):
    if dname in live and live[dname]["enabled"]:
        needs_apply = True
        args += ["--output", dname, "--off"]

for m in plan.get("active", []):
    name = m["name"]
    if not name or name not in live:
        continue
    lv = live[name]
    res = m["res"]
    target_hz = m["hz"]
    scale = m["scale"]
    px, py = m["x"], m["y"]

    live_res_set = {rs for rs, _, _ in lv["modes"]}
    eff_res = res if (not live_res_set or res in live_res_set) else (lv["cur_res"] or res)
    chosen_mode = None
    if target_hz is not None:
        cands = [(abs(hz - target_hz), hs, hz) for rs, hz, hs in lv["modes"] if rs == eff_res]
        if cands:
            cands.sort(key=lambda t: t[0])
            if cands[0][0] <= 2.5:
                if lv["cur_res"] != eff_res or lv["cur_hz"] is None or abs(lv["cur_hz"] - cands[0][2]) > 0.5:
                    chosen_mode = f"{eff_res}@{cands[0][1]}Hz"
                    needs_apply = True
    elif lv["cur_res"] != eff_res and eff_res in live_res_set:
        chosen_mode = eff_res
        needs_apply = True

    scale_diff = abs(lv["scale"] - scale) > 0.02
    if not lv["enabled"]:
        needs_apply = True
    if scale_diff:
        needs_apply = True
    if lv["x"] != px or lv["y"] != py:
        needs_apply = True

    args += ["--output", name, "--on"]
    if chosen_mode:
        args += ["--mode", chosen_mode]
    if scale_diff or not lv["enabled"]:
        args += ["--scale", f"{scale:g}"]
    args += ["--pos", f"{px},{py}"]

if args and (not ensure or needs_apply):
    print(" ".join(args))
PY
)"
          if [[ -n "${CMD_LINE}" ]]; then
            echo "==> wlr-randr ${CMD_LINE}"
            # shellcheck disable=SC2086
            if WLR_ERR="$(wlr-randr ${CMD_LINE} 2>&1)"; then
              break
            else
              echo "[AVISO] wlr-randr falhou: ${WLR_ERR}" >&2
            fi
          else
            break
          fi
        fi
        sleep 0.5
      done
    fi
  fi
fi
