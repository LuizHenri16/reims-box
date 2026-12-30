#!/usr/bin/env bash
set -euo pipefail

# Controle zero-dependencia do brilho fisico do painel em notebooks (sysfs + fallback brightnessctl).
# Uso:
#   ./scripts/brightness-control.sh up [passo_pct]     # padrao: 5%
#   ./scripts/brightness-control.sh down [passo_pct]   # padrao: 5% (minimo 5% para nao apagar a tela)
#   ./scripts/brightness-control.sh set <pct>          # define brilho (5..100%)
#   ./scripts/brightness-control.sh get                # imprime porcentagem atual

ACTION="${1:-get}"
VAL="${2:-5}"
BACKLIGHT_ROOT="${REIMS_BACKLIGHT_DIR:-/sys/class/backlight}"

if python3 - "${BACKLIGHT_ROOT}" "${ACTION}" "${VAL}" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
action = sys.argv[2].strip().lower()
arg = sys.argv[3].strip()

if not root.is_dir():
    sys.exit(2)

# Prefere backlight nativo (type=raw, ex.: intel_backlight / amdgpu_bl*), depois firmware/platform
candidates = []
for d in sorted(root.iterdir()):
    br = d / "brightness"
    mx = d / "max_brightness"
    if not (br.is_file() and mx.is_file()):
        continue
    try:
        kind = (d / "type").read_text(encoding="utf-8", errors="ignore").strip().lower() if (d / "type").is_file() else ""
    except OSError:
        kind = ""
    prio = 0 if kind == "raw" else (1 if kind == "firmware" else 2)
    candidates.append((prio, d.name, d, br, mx))

if not candidates:
    sys.exit(2)

candidates.sort(key=lambda t: (t[0], t[1]))
_, _, dev_dir, br_file, mx_file = candidates[0]

try:
    max_b = int(mx_file.read_text(encoding="utf-8").strip())
    cur_b = int(br_file.read_text(encoding="utf-8").strip())
except (OSError, ValueError):
    sys.exit(2)

if max_b <= 0:
    sys.exit(2)

if action == "get":
    pct = int(round((cur_b / max_b) * 100))
    print(f"{max(0, min(100, pct))}")
    sys.exit(0)

try:
    num = float(arg)
except ValueError:
    print(f"Valor invalido: {arg}", file=sys.stderr)
    sys.exit(1)

min_b = max(1, int(round(max_b * 0.05)))
if action == "up":
    step = max(1, int(round(max_b * (max(1.0, min(50.0, num)) / 100.0))))
    target = min(max_b, cur_b + step)
elif action == "down":
    step = max(1, int(round(max_b * (max(1.0, min(50.0, num)) / 100.0))))
    target = max(min_b, cur_b - step)
elif action == "set":
    pct = max(5.0, min(100.0, num))
    target = max(min_b, min(max_b, int(round(max_b * (pct / 100.0)))))
else:
    print(f"Acao desconhecida: {action} (use get, up, down ou set)", file=sys.stderr)
    sys.exit(1)

try:
    br_file.write_text(f"{target}\n", encoding="utf-8")
except PermissionError:
    sys.exit(3)
except OSError:
    sys.exit(2)

print(f"{int(round((target / max_b) * 100))}")
PY
then
  exit 0
else
  RC=$?
fi

# Fallback via brightnessctl (ex.: logind sem permissao direta no grupo video)
if command -v brightnessctl >/dev/null 2>&1; then
  case "${ACTION}" in
    up)
      exec brightnessctl -q set "+${VAL}%"
      ;;
    down)
      exec brightnessctl -q -n 5% set "${VAL}%-"
      ;;
    set)
      exec brightnessctl -q -n 5% set "${VAL}%"
      ;;
    get)
      CUR="$(brightnessctl g 2>/dev/null || echo 0)"
      MAX="$(brightnessctl m 2>/dev/null || echo 1)"
      python3 -c "c,m=float(${CUR}),float(${MAX}); print(int(round((c/m)*100)) if m>0 else 0)"
      exit 0
      ;;
  esac
fi

exit "${RC}"
