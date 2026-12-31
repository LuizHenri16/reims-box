#!/usr/bin/env bash
set -euo pipefail

# Abre o painel web local do ReimsBox em tela cheia usando WebKitGTK.
# Funciona tanto em sessao grafica quanto direto de um TTY puro (via labwc -S).
# Se o usuario clicar em Iniciar VM no modo kiosk, fecha o painel e abre a VM em fullscreen.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URL="${1:-${REIMS_PANEL_URL:-http://127.0.0.1:8088}}"
if [[ -f "${SCRIPT_DIR}/lib-paths.sh" ]]; then
  # shellcheck source=scripts/lib-paths.sh
  source "${SCRIPT_DIR}/lib-paths.sh"
  reims_init_paths
fi
if [[ -f "${SCRIPT_DIR}/lib-session.sh" ]]; then
  # shellcheck source=/dev/null
  source "${SCRIPT_DIR}/lib-session.sh"
  reims_setup_session_env
fi
KIOSK="${SCRIPT_DIR}/panel-kiosk.py"
STATE_D="${REIMS_STATE_DIR:-${HOME}/.local/state/reims-box}"
LAUNCH_FLAG="${STATE_D}/kiosk-launch-vm"

if ! python3 -c "import gi; gi.require_version('Gtk', '3.0')" >/dev/null 2>&1; then
  echo "Erro: dependencias do WebKitGTK ausentes."
  echo "Instale com: sudo apt-get install -y python3-gi gir1.2-webkit2-4.1"
  exit 1
fi

# Garante que o servico local do painel responda antes de abrir a janela
for _ in $(seq 1 10); do
  if curl -fsS -m 1 "${URL}/api/system/health" >/dev/null 2>&1 || curl -fsS -m 1 "${URL}" >/dev/null 2>&1; then
    break
  fi
  sleep 0.3
done

rm -f "${LAUNCH_FLAG}"

run_kiosk() {
  if [[ -n "${WAYLAND_DISPLAY:-}" || -n "${DISPLAY:-}" ]]; then
    echo "==> Abrindo Painel ReimsBox em tela cheia (${URL})..."
    python3 "${KIOSK}" "${URL}"
    return
  fi

  CUR_TTY="$(tty 2>/dev/null || true)"
  if [[ -n "${SSH_TTY:-}" || ! "${CUR_TTY}" =~ ^/dev/tty[0-9]+$ ]]; then
    echo "Erro: o painel fullscreen (labwc/WebKitGTK) precisa ser aberto no console local (/dev/tty1), nao via SSH."
    echo "Use o teclado do proprio notebook/desktop (Ctrl+Alt+F1 ou ao cancelar o autoboot) e rode:"
    echo "  reimsbox-panel"
    echo "Ou acesse pelo navegador em outro dispositivo: http://<IP_DO_HOST>:8088"
    exit 1
  fi

  if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
    UID_NUM="$(id -u)"
    if [[ -d "/run/user/${UID_NUM}" ]]; then
      export XDG_RUNTIME_DIR="/run/user/${UID_NUM}"
    else
      export XDG_RUNTIME_DIR="/tmp/reims-xdg-${UID_NUM}"
      mkdir -p -m 700 "${XDG_RUNTIME_DIR}"
    fi
  fi

  if command -v sway >/dev/null 2>&1; then
    if declare -F reims_prepare_display_rc >/dev/null 2>&1; then
      reims_prepare_display_rc "${SCRIPT_DIR}"
    elif [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
      "${SCRIPT_DIR}/configure-display.sh" --write-rc || true
    fi
    SWAY_SESSION_CFG="$(mktemp)"
    cat > "${SWAY_SESSION_CFG}" <<EOF
include "${HOME}/.config/sway/config"
exec sh -c "bash '${SCRIPT_DIR}/run-panel-session.sh' '${URL}'; swaymsg exit"
EOF
    SWAY_ARGS=(-c "${SWAY_SESSION_CFG}")
    if (declare -F reims_has_nvidia >/dev/null 2>&1 && reims_has_nvidia) || [[ -d /proc/driver/nvidia ]]; then
      SWAY_ARGS=(--unsupported-gpu "${SWAY_ARGS[@]}")
    fi
    echo "==> Abrindo Painel ReimsBox em tela cheia via Sway (Ctrl+Q para sair)..."
    sway "${SWAY_ARGS[@]}"
    rm -f "${SWAY_SESSION_CFG}"
    return
  fi

  if command -v labwc >/dev/null 2>&1; then
    if declare -F reims_prepare_display_rc >/dev/null 2>&1; then
      reims_prepare_display_rc "${SCRIPT_DIR}"
    elif [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
      "${SCRIPT_DIR}/configure-display.sh" --write-rc || true
    fi
    echo "==> Abrindo Painel ReimsBox em tela cheia via labwc (fallback; Ctrl+Q para sair)..."
    labwc -S "bash ${SCRIPT_DIR}/run-panel-session.sh ${URL}"
    return
  fi

  if command -v cage >/dev/null 2>&1; then
    echo "==> Abrindo Painel ReimsBox em tela cheia via cage (Ctrl+Q para sair)..."
    cage -- python3 "${KIOSK}" "${URL}"
    return
  fi

  echo "Erro: nenhum servidor grafico (Wayland/X11), sway, labwc ou cage disponivel."
  exit 1
}

run_kiosk

if [[ -f "${LAUNCH_FLAG}" ]]; then
  TARGET_VM="$(tr -d '\r\n' < "${LAUNCH_FLAG}" 2>/dev/null || true)"
  rm -f "${LAUNCH_FLAG}"
  if [[ -n "${TARGET_VM}" && "${TARGET_VM}" =~ ^[A-Za-z0-9_-]+$ ]]; then
    SKIP_POWEROFF="${STATE_D}/no-poweroff-once"
    rm -f "${SKIP_POWEROFF}"
    echo "==> Entregando tela cheia para a VM '${TARGET_VM}'..."
    if bash "${SCRIPT_DIR}/launch-vm.sh" "${TARGET_VM}"; then
      if [[ -f "${SKIP_POWEROFF}" ]]; then
        rm -f "${SKIP_POWEROFF}"
        echo ""
        echo "VM parada pelo painel."
      else
        echo ""
        echo "========================================================"
        echo " macOS encerrado. Desligando o computador em 5 segundos..."
        echo " Pressione qualquer tecla para cancelar e ficar no Debian."
        echo "========================================================"
        if ! read -r -t 5 -n 1 _; then
          systemctl poweroff
        fi
      fi
    fi
  fi
fi
