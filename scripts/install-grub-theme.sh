#!/usr/bin/env bash
set -euo pipefail

# Instala um tema GRUB minimalista (1920x1080, Tahoe Glass) em /boot/grub/themes/reims-box,
# silencia mensagens "Loading Linux / Loading initial ramdisk" e cursor piscando (#7).
# Uso: ./scripts/install-grub-theme.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"

reims_require_non_root

THEME_DIR="/boot/grub/themes/reims-box"
LEGACY_THEME_DIR="/boot/grub/themes/reims-book"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

echo "==> [1/4] Gerando tema GRUB ReimsBox (mesma identidade visual da ISO)..."
if [[ -f "${PROJECT_DIR}/iso/reims-installer-assets.py" ]]; then
  python3 "${PROJECT_DIR}/iso/reims-installer-assets.py" "${TMP_DIR}"
else
  echo "Erro: iso/reims-installer-assets.py nao encontrado."
  exit 1
fi

sed -i 's/Instalador Debian 13 + KVM + reims-vgpu/Escolha o sistema operacional/' "${TMP_DIR}/theme.txt"
sed -i 's/Enter: instalar  |  Setas: navegar  |  R: modo grafico/Enter: iniciar  |  Setas: navegar  |  E: editar/' "${TMP_DIR}/theme.txt"

echo "==> [2/4] Copiando tema para ${THEME_DIR}..."
reims_sudo mkdir -p "${THEME_DIR}"
reims_sudo cp "${TMP_DIR}/background.png" "${TMP_DIR}/logo_sm.png" "${TMP_DIR}/select_w.png" "${TMP_DIR}/select_c.png" "${TMP_DIR}/select_e.png" "${TMP_DIR}/progress_bg_c.png" "${TMP_DIR}/progress_hl_c.png" "${TMP_DIR}/theme.txt" "${THEME_DIR}/"
if reims_sudo test -d "${LEGACY_THEME_DIR}" && ! reims_sudo test -L "${LEGACY_THEME_DIR}"; then
  reims_sudo rm -rf "${LEGACY_THEME_DIR}"
  reims_sudo ln -s "${THEME_DIR}" "${LEGACY_THEME_DIR}" 2>/dev/null || true
fi

echo "==> [3/4] Atualizando /etc/default/grub (boot silencioso sem cursor)..."
if [[ ! -f /etc/default/grub.bak ]]; then
  reims_sudo cp /etc/default/grub /etc/default/grub.bak
fi

set_grub_var() {
  local key="$1"
  local val="$2"
  if reims_sudo grep -qE "^#?${key}=" /etc/default/grub; then
    reims_sudo sed -i -E "s|^#?${key}=.*|${key}=${val}|" /etc/default/grub
  else
    echo "${key}=${val}" | reims_sudo tee -a /etc/default/grub >/dev/null
  fi
}

SILENT_ARGS="quiet splash loglevel=0 systemd.show_status=false rd.systemd.show_status=false udev.log_level=0 rd.udev.log_level=0 vt.global_cursor_default=0 printk.devkmsg=off consoleblank=0 fsck.mode=auto fsck.repair=yes"
if command -v nvidia-smi >/dev/null 2>&1 || lsmod 2>/dev/null | grep -qi '^nvidia'; then
  SILENT_ARGS="${SILENT_ARGS} nvidia-drm.modeset=1"
fi

set_grub_var "GRUB_THEME" "\"${THEME_DIR}/theme.txt\""
set_grub_var "GRUB_GFXMODE" "\"1920x1080,auto\""
set_grub_var "GRUB_GFXPAYLOAD_LINUX" "\"keep\""
set_grub_var "GRUB_TIMEOUT" "5"
set_grub_var "GRUB_DISABLE_OS_PROBER" "false"
set_grub_var "GRUB_CMDLINE_LINUX_DEFAULT" "\"${SILENT_ARGS}\""

if [[ -f /etc/grub.d/10_linux ]]; then
  if [[ ! -f /etc/grub.d/10_linux.reimsbox.bak ]]; then
    reims_sudo cp /etc/grub.d/10_linux /etc/grub.d/10_linux.reimsbox.bak
  fi
  reims_sudo python3 - <<'PY'
from pathlib import Path
import re

p = Path("/etc/grub.d/10_linux")
text = p.read_text(encoding="utf-8", errors="ignore")
text = re.sub(
    r'(?m)^([ \t]*)(echo[ \t]+[\'"]?\$\(echo[ \t]+"\$message"[ \t]*\|[ \t]*grub_quote\)[\'"]?)$',
    r'\1# [ReimsBox] \2',
    text,
)
text = re.sub(
    r'(?m)^([ \t]*)(echo[ \t]+[^\n]*Loading (?:Linux|initial ramdisk)[^\n]*)$',
    r'\1# [ReimsBox] \2',
    text,
)
p.write_text(text, encoding="utf-8")
PY
fi

echo "==> [4/4] Rodando update-grub..."
reims_sudo update-grub

echo ""
echo "================================================================"
echo " Tema GRUB ReimsBox instalado com sucesso!"
echo " Backup salvo em: /etc/default/grub.bak"
echo " Reinicie (sudo reboot) para ver o novo visual no boot!"
echo "================================================================"
