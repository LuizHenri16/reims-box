#!/usr/bin/env bash
set -euo pipefail

# Instala um tema GRUB minimalista (1920x1080, paleta grafite + menta + ambar)
# em /boot/grub/themes/reims-book e atualiza /etc/default/grub com backup seguro.
# Uso: ./scripts/install-grub-theme.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
THEME_DIR="/boot/grub/themes/reims-book"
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

# Ajusta apenas subtitulo e dica de rodape para o menu pos-instalacao (dual-boot)
sed -i 's/Instalador Debian 13 + KVM + reims-vgpu/Escolha o sistema operacional/' "${TMP_DIR}/theme.txt"
sed -i 's/Enter: instalar  |  Setas: navegar  |  R: modo grafico/Enter: iniciar  |  Setas: navegar  |  E: editar/' "${TMP_DIR}/theme.txt"

echo "==> [2/4] Copiando tema para ${THEME_DIR}..."
sudo mkdir -p "${THEME_DIR}"
sudo cp "${TMP_DIR}/background.png" "${TMP_DIR}/logo_sm.png" "${TMP_DIR}/select_w.png" "${TMP_DIR}/select_c.png" "${TMP_DIR}/select_e.png" "${TMP_DIR}/progress_bg_c.png" "${TMP_DIR}/progress_hl_c.png" "${TMP_DIR}/theme.txt" "${THEME_DIR}/"

echo "==> [3/4] Atualizando /etc/default/grub (com backup em /etc/default/grub.bak)..."
if [[ ! -f /etc/default/grub.bak ]]; then
  sudo cp /etc/default/grub /etc/default/grub.bak
fi

set_grub_var() {
  local key="$1"
  local val="$2"
  if sudo grep -qE "^#?${key}=" /etc/default/grub; then
    sudo sed -i -E "s|^#?${key}=.*|${key}=${val}|" /etc/default/grub
  else
    echo "${key}=${val}" | sudo tee -a /etc/default/grub >/dev/null
  fi
}

set_grub_var "GRUB_THEME" "\"${THEME_DIR}/theme.txt\""
set_grub_var "GRUB_GFXMODE" "\"1920x1080,auto\""
set_grub_var "GRUB_GFXPAYLOAD_LINUX" "\"keep\""
set_grub_var "GRUB_TIMEOUT" "5"
set_grub_var "GRUB_DISABLE_OS_PROBER" "false"
set_grub_var "GRUB_CMDLINE_LINUX_DEFAULT" "\"quiet loglevel=2 udev.log_level=3\""

echo "==> [4/4] Rodando update-grub..."
sudo update-grub

echo ""
echo "================================================================"
echo " Tema GRUB Reims-Book instalado com sucesso!"
echo " Backup salvo em: /etc/default/grub.bak"
echo " Reinicie (sudo reboot) para ver o novo visual no boot!"
echo "================================================================"
