#!/usr/bin/env bash
set -euo pipefail

# Ativa ou desativa o inicio automatico da VM macOS e da CLI ReimsBox no boot do Debian 13.
# Uso:
#   ./scripts/enable-autostart.sh            # ativa autoboot + auto-CLI para a VM 'mac'
#   ./scripts/enable-autostart.sh --vm meu   # ativa para outra VM
#   ./scripts/enable-autostart.sh --off      # desativa o autoboot (mantem ou altera auto-CLI)
#   ./scripts/enable-autostart.sh --cli-on   # abre a CLI 'reimsbox' ao cancelar o autoboot
#   ./scripts/enable-autostart.sh --cli-off  # vai direto ao bash ao cancelar o autoboot
#   ./scripts/enable-autostart.sh --status   # mostra o estado atual

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_USER="${USER}"
CFG_DIR="${HOME}/.config/reims-book"
FLAG_FILE="${CFG_DIR}/autostart"
AUTO_CLI_FLAG="${CFG_DIR}/auto-cli"
VM_FILE="${CFG_DIR}/autostart-vm"
GETTY_DIR="/etc/systemd/system/getty@tty1.service.d"
GETTY_CONF="${GETTY_DIR}/autologin.conf"
HOOK_START="# >>> reims-book autostart >>>"
HOOK_END="# <<< reims-book autostart <<<"
MODE="on"
VM_NAME="mac"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --on) MODE="on"; shift ;;
    --off) MODE="off"; shift ;;
    --cli-on) MODE="cli-on"; shift ;;
    --cli-off) MODE="cli-off"; shift ;;
    --status) MODE="status"; shift ;;
    --vm) VM_NAME="${2:-mac}"; shift 2 ;;
    -h|--help)
      echo "Uso: ./scripts/enable-autostart.sh [--on|--off|--cli-on|--cli-off|--status] [--vm NOME]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: $1"
      exit 1
      ;;
  esac
done

mkdir -p "${CFG_DIR}"

install_tty1_hook() {
  # 1. Configura autologin no tty1 (garante XDG_RUNTIME_DIR e seatd reais para o labwc)
  sudo mkdir -p "${GETTY_DIR}"
  sudo tee "${GETTY_CONF}" >/dev/null <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin ${TARGET_USER} --noclear %I \$TERM
EOF
  sudo systemctl daemon-reload

  # 2. Cria snippet de autostart + auto-CLI (somente no tty1; SSH e outros TTYs ficam normais)
  cat > "${CFG_DIR}/tty1-autostart.sh" <<EOF
# Executado automaticamente apenas no /dev/tty1
if [[ "\$(tty 2>/dev/null)" == "/dev/tty1" && -z "\${WAYLAND_DISPLAY:-}\${DISPLAY:-}" ]]; then
  AUTO_VM="\$(cat "\${HOME}/.config/reims-book/autostart-vm" 2>/dev/null || echo mac)"
  SKIP_POWEROFF="\${HOME}/.local/state/reims-book/no-poweroff-once"
  CLI_FLAG="\${HOME}/.config/reims-book/auto-cli"
  OPEN_CLI=0

  if [[ -f "\${HOME}/.config/reims-book/autostart" ]]; then
    echo ""
    echo "========================================================"
    echo " ReimsBox: iniciando VM '\${AUTO_VM}' em 3 segundos..."
    echo " Pressione qualquer tecla para cancelar e abrir opcoes."
    echo "========================================================"
    if read -r -t 3 -n 1 _; then
      echo ""
      echo "Autoboot cancelado."
      OPEN_CLI=1
    else
      rm -f "\${SKIP_POWEROFF}"
      if "${PROJECT_DIR}/scripts/launch-vm.sh" "\${AUTO_VM}"; then
        if [[ -f "\${SKIP_POWEROFF}" ]]; then
          rm -f "\${SKIP_POWEROFF}"
          echo ""
          echo "VM parada pelo painel."
          OPEN_CLI=1
        else
          echo ""
          echo "========================================================"
          echo " macOS encerrado. Desligando o computador em 5 segundos..."
          echo " Pressione qualquer tecla para cancelar e ficar no Debian."
          echo "========================================================"
          if read -r -t 5 -n 1 _; then
            echo ""
            OPEN_CLI=1
          else
            systemctl poweroff
          fi
        fi
      else
        echo ""
        echo "AVISO: a VM encerrou com erro."
        OPEN_CLI=1
      fi
    fi
  else
    OPEN_CLI=1
  fi

  if [[ "\${OPEN_CLI}" -eq 1 ]]; then
    BOOT_MODE="\$(cat "\${HOME}/.config/reims-book/boot-mode" 2>/dev/null || true)"
    if [[ "\${BOOT_MODE}" == "panel" && -f "${PROJECT_DIR}/scripts/launch-panel.sh" ]]; then
      bash "${PROJECT_DIR}/scripts/launch-panel.sh"
    elif [[ "\${BOOT_MODE}" == "cli" || ( -z "\${BOOT_MODE}" && -f "\${CLI_FLAG}" ) ]]; then
      python3 "${PROJECT_DIR}/scripts/reimsbox-cli.py"
    fi
  fi
fi
EOF
  chmod +x "${CFG_DIR}/tty1-autostart.sh"

  # 3. Adiciona hook no ~/.profile (e ~/.bash_profile se existir) sem duplicar
  local TARGET_PROFILE="${HOME}/.profile"
  if [[ -f "${HOME}/.bash_profile" ]]; then
    TARGET_PROFILE="${HOME}/.bash_profile"
  fi

  if ! grep -qF "${HOOK_START}" "${TARGET_PROFILE}" 2>/dev/null; then
    cat >> "${TARGET_PROFILE}" <<EOF

${HOOK_START}
if [ -n "\${BASH_VERSION:-}" ] && [ -f "\${HOME}/.config/reims-book/tty1-autostart.sh" ]; then
  . "\${HOME}/.config/reims-book/tty1-autostart.sh"
fi
${HOOK_END}
EOF
  fi
}

case "${MODE}" in
  status)
    if [[ -f "${FLAG_FILE}" ]]; then
      echo "Autoboot VM: ATIVO (VM: $(cat "${VM_FILE}" 2>/dev/null || echo mac))"
    else
      echo "Autoboot VM: DESATIVADO"
    fi
    if [[ -f "${AUTO_CLI_FLAG}" ]]; then
      echo "Auto-CLI (reimsbox): ATIVA"
    else
      echo "Auto-CLI (reimsbox): DESATIVADA"
    fi
    if [[ -f "${GETTY_CONF}" ]]; then
      echo "Autologin tty1: ATIVO (${GETTY_CONF})"
    else
      echo "Autologin tty1: DESATIVADO"
    fi
    exit 0
    ;;
  cli-on)
    touch "${AUTO_CLI_FLAG}"
    install_tty1_hook
    echo "Auto-CLI ativada! Ao cancelar o autoboot (ou com ele off), a CLI 'reimsbox' abre automaticamente."
    exit 0
    ;;
  cli-off)
    rm -f "${AUTO_CLI_FLAG}"
    if [[ ! -f "${FLAG_FILE}" && -f "${GETTY_CONF}" ]]; then
      sudo rm -f "${GETTY_CONF}"
      sudo systemctl daemon-reload
    fi
    echo "Auto-CLI desativada! Ao cancelar o autoboot, voce cai direto no terminal bash."
    exit 0
    ;;
  off)
    rm -f "${FLAG_FILE}"
    if [[ ! -f "${AUTO_CLI_FLAG}" && -f "${GETTY_CONF}" ]]; then
      sudo rm -f "${GETTY_CONF}"
      sudo systemctl daemon-reload
    fi
    echo "Autoboot da VM desativado."
    exit 0
    ;;
esac

# Modo: ON
touch "${FLAG_FILE}"
if [[ ! -f "${AUTO_CLI_FLAG}" ]]; then
  touch "${AUTO_CLI_FLAG}"
fi
echo "${VM_NAME}" > "${VM_FILE}"
install_tty1_hook

echo ""
echo "================================================================"
echo " ReimsBox autostart ATIVADO para a VM '${VM_NAME}'!"
echo " - No boot, abre '${VM_NAME}' automaticamente (3s para cancelar)."
echo " - Se cancelar (ou se autoboot estiver off), abre a CLI 'reimsbox'."
echo " - Desativar autoboot: ${PROJECT_DIR}/scripts/enable-autostart.sh --off"
echo " - Desativar auto-CLI: ${PROJECT_DIR}/scripts/enable-autostart.sh --cli-off"
echo "================================================================"
