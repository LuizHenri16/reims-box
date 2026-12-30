#!/usr/bin/env bash
set -euo pipefail

# Wrapper de sessao Wayland (Sway primario, fallback labwc -S) para o painel kiosk do ReimsBox.
# Aplica a taxa de atualizacao (Hz) salva antes de abrir o WebKitGTK.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URL="${1:-http://127.0.0.1:8088}"

if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
  bash "${SCRIPT_DIR}/configure-display.sh" --apply-hz || true
  (sleep 2; bash "${SCRIPT_DIR}/configure-display.sh" --ensure-hz >/dev/null 2>&1 || true) &
fi

exec python3 "${SCRIPT_DIR}/panel-kiosk.py" "${URL}"
