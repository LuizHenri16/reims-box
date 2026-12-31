#!/usr/bin/env bash
set -euo pipefail

# Ativa ou desativa o inicio automatico da VM macOS e da CLI ReimsBox no boot do Debian 13,
# com autologin silencioso sem banner nem cursor piscando no tty1 (#6, #7).
# Uso:
#   ./scripts/enable-autostart.sh            # ativa autoboot + auto-CLI para a VM 'mac'
#   ./scripts/enable-autostart.sh --vm meu   # ativa para outra VM
#   ./scripts/enable-autostart.sh --off      # desativa o autoboot
#   ./scripts/enable-autostart.sh --cli-on   # abre a CLI 'reimsbox' ao cancelar o autoboot
#   ./scripts/enable-autostart.sh --cli-off  # vai direto ao bash ao cancelar o autoboot
#   ./scripts/enable-autostart.sh --status   # mostra o estado atual

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"
# shellcheck source=scripts/lib-paths.sh
source "${SCRIPT_DIR}/lib-paths.sh"

reims_require_non_root
reims_init_paths

TARGET_USER="${USER}"
CFG_DIR="${REIMS_CFG_DIR}"
FLAG_FILE="${CFG_DIR}/autostart"
AUTO_CLI_FLAG="${CFG_DIR}/auto-cli"
VM_FILE="${CFG_DIR}/autostart-vm"
GETTY_DIR="/etc/systemd/system/getty@tty1.service.d"
GETTY_CONF="${GETTY_DIR}/autologin.conf"
HOOK_START="# >>> reims-box autostart >>>"
HOOK_END="# <<< reims-box autostart <<<"
LEGACY_HOOK_START="# >>> reims-book autostart >>>"
LEGACY_HOOK_END="# <<< reims-book autostart <<<"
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
  # 1. Configura autologin silencioso no tty1 (sem banner de login/issue e sem cursor piscando)
  touch "${HOME}/.hushlogin"
  reims_sudo_write 0644 "${GETTY_CONF}" <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin ${TARGET_USER} --skip-login --noissue --nonewline --nohostname --noclear %I \$TERM
Type=idle
EOF
  reims_sudo systemctl daemon-reload

  # 2. Cria snippet de autostart + auto-CLI (somente no tty1; SSH e outros TTYs ficam normais)
  cat > "${CFG_DIR}/tty1-autostart.sh" <<EOF
# Executado automaticamente apenas no /dev/tty1
if [[ "\$(tty 2>/dev/null)" == "/dev/tty1" && -z "\${WAYLAND_DISPLAY:-}\${DISPLAY:-}" ]]; then
  CFG_D="\${HOME}/.config/reims-box"
  [[ ! -d "\${CFG_D}" && -d "\${HOME}/.config/reims-book" ]] && CFG_D="\${HOME}/.config/reims-book"
  ST_D="\${HOME}/.local/state/reims-box"
  [[ ! -d "\${ST_D}" && -d "\${HOME}/.local/state/reims-book" ]] && ST_D="\${HOME}/.local/state/reims-book"
  AUTO_VM="\$(cat "\${CFG_D}/autostart-vm" 2>/dev/null || echo mac)"
  SKIP_POWEROFF="\${ST_D}/no-poweroff-once"
  CLI_FLAG="\${CFG_D}/auto-cli"
  OPEN_CLI=0

  printf '\033[?25l' 2>/dev/null || true

  if [[ -f "\${CFG_D}/autostart" ]]; then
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

  printf '\033[?25h' 2>/dev/null || true

  if [[ "\${OPEN_CLI}" -eq 1 ]]; then
    BOOT_MODE="\$(cat "\${CFG_D}/boot-mode" 2>/dev/null || true)"
    if [[ "\${BOOT_MODE}" == "panel" && -f "${PROJECT_DIR}/scripts/launch-panel.sh" ]]; then
      bash "${PROJECT_DIR}/scripts/launch-panel.sh"
    elif [[ "\${BOOT_MODE}" == "cli" || ( -z "\${BOOT_MODE}" && -f "\${CLI_FLAG}" ) ]]; then
      python3 "${PROJECT_DIR}/scripts/reimsbox-cli.py"
    fi
  fi
fi
EOF
  chmod +x "${CFG_DIR}/tty1-autostart.sh"

  # 3. Atualiza/adiciona hook no ~/.profile (ou ~/.bash_profile) removendo bloco legado reims-book se existir
  local TARGET_PROFILE="${HOME}/.profile"
  if [[ -f "${HOME}/.bash_profile" ]]; then
    TARGET_PROFILE="${HOME}/.bash_profile"
  fi

  if [[ -f "${TARGET_PROFILE}" ]] && grep -qF "${LEGACY_HOOK_START}" "${TARGET_PROFILE}" 2>/dev/null; then
    python3 - "${TARGET_PROFILE}" "${LEGACY_HOOK_START}" "${LEGACY_HOOK_END}" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s, e = sys.argv[2], sys.argv[3]
lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
out, skip = [], False
for ln in lines:
    if s in ln:
        skip = True
        continue
    if skip and e in ln:
        skip = False
        continue
    if not skip:
        out.append(ln)
p.write_text("".join(out), encoding="utf-8")
PY
  fi

  if ! grep -qF "${HOOK_START}" "${TARGET_PROFILE}" 2>/dev/null; then
    cat >> "${TARGET_PROFILE}" <<EOF

${HOOK_START}
if [ -n "\${BASH_VERSION:-}" ]; then
  if [ -f "\${HOME}/.config/reims-box/tty1-autostart.sh" ]; then
    . "\${HOME}/.config/reims-box/tty1-autostart.sh"
  elif [ -f "\${HOME}/.config/reims-book/tty1-autostart.sh" ]; then
    . "\${HOME}/.config/reims-book/tty1-autostart.sh"
  fi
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
      reims_sudo rm -f "${GETTY_CONF}"
      reims_sudo systemctl daemon-reload
    fi
    echo "Auto-CLI desativada! Ao cancelar o autoboot, voce cai direto no terminal bash."
    exit 0
    ;;
  off)
    rm -f "${FLAG_FILE}"
    if [[ ! -f "${AUTO_CLI_FLAG}" && -f "${GETTY_CONF}" ]]; then
      reims_sudo rm -f "${GETTY_CONF}"
      reims_sudo systemctl daemon-reload
    fi
    echo "Autoboot da VM desativado."
    exit 0
    ;;
esac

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
