#!/usr/bin/env bash
set -euo pipefail

# Instala o gerenciador de boot UEFI horizontal rEFInd com o tema ReimsBox
# (icones lado a lado estilo Boot Picker: ReimsBox no lugar do Debian,
# Windows, Ubuntu e demais sistemas detectados automaticamente).
#
# Uso:
#   ./scripts/install-refind-theme.sh              # instala rEFInd + tema ReimsBox
#   ./scripts/install-refind-theme.sh --hide-grub  # tambem define GRUB_TIMEOUT=0

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

HIDE_GRUB=0
for arg in "$@"; do
  case "${arg}" in
    --hide-grub) HIDE_GRUB=1 ;;
    -h|--help)
      echo "Uso: ./scripts/install-refind-theme.sh [--hide-grub]"
      exit 0
      ;;
  esac
done

if [[ ! -d /sys/firmware/efi ]]; then
  echo "Erro: este sistema nao esta em modo UEFI (rEFInd exige UEFI)."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REFIND_DIR="/boot/efi/EFI/refind"
THEME_DIR="${REFIND_DIR}/themes/reimsbox"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

echo "==> [1/4] Instalando rEFInd..."
if ! command -v refind-install >/dev/null 2>&1; then
  sudo apt-get update
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y refind
fi

if [[ ! -d "${REFIND_DIR}" ]]; then
  echo "==> Registrando rEFInd na particao EFI (/boot/efi)..."
  sudo refind-install --yes
fi

echo "==> [2/4] Gerando icones horizontais e fundo ReimsBox..."
python3 "${SCRIPT_DIR}/generate-refind-assets.py" "${TMP_DIR}"

echo "==> [3/4] Instalando tema em ${THEME_DIR}..."
sudo mkdir -p "${THEME_DIR}/icons"
sudo cp "${TMP_DIR}/banner.png" "${TMP_DIR}/selection_big.png" "${TMP_DIR}/selection_small.png" "${THEME_DIR}/"
sudo cp "${TMP_DIR}/icons/"*.png "${THEME_DIR}/icons/"

sudo tee "${THEME_DIR}/theme.conf" >/dev/null <<'EOF'
# Tema horizontal ReimsBox para rEFInd (Boot Picker minimalista)
hideui singleuser,hints,arrows,badges
icons_dir themes/reimsbox/icons
banner themes/reimsbox/banner.png
banner_scale fillscreen
selection_big themes/reimsbox/selection_big.png
selection_small themes/reimsbox/selection_small.png
big_icon_size 128
small_icon_size 48
showtools shutdown,reboot,firmware
scanfor internal,external,optical,manual
timeout 5
default_selection "debian,reimsbox,vmlinuz"
EOF

echo "==> [4/4] Ativando tema em ${REFIND_DIR}/refind.conf..."
REFIND_CONF="${REFIND_DIR}/refind.conf"
if [[ -f "${REFIND_CONF}" ]]; then
  if [[ ! -f "${REFIND_CONF}.reimsbox.bak" ]]; then
    sudo cp "${REFIND_CONF}" "${REFIND_CONF}.reimsbox.bak"
  fi
  if ! sudo grep -q 'themes/reimsbox/theme.conf' "${REFIND_CONF}"; then
    printf '\n# ReimsBox horizontal Boot Picker theme\ninclude themes/reimsbox/theme.conf\n' | sudo tee -a "${REFIND_CONF}" >/dev/null
  fi
fi

if [[ "${HIDE_GRUB}" -eq 1 && -f /etc/default/grub ]]; then
  echo "==> Ajustando GRUB_TIMEOUT=0 para ir direto do rEFInd ao ReimsBox..."
  if [[ ! -f /etc/default/grub.reimsbox.bak ]]; then
    sudo cp /etc/default/grub /etc/default/grub.reimsbox.bak
  fi
  if sudo grep -qE '^#?GRUB_TIMEOUT=' /etc/default/grub; then
    sudo sed -i -E 's|^#?GRUB_TIMEOUT=.*|GRUB_TIMEOUT=0|' /etc/default/grub
  else
    echo 'GRUB_TIMEOUT=0' | sudo tee -a /etc/default/grub >/dev/null
  fi
  sudo update-grub
fi

echo ""
echo "================================================================"
echo " rEFInd + tema horizontal ReimsBox instalado com sucesso!"
echo " Reinicie (sudo reboot) para ver os icones lado a lado."
echo " - ReimsBox (substitui o icone do Debian)"
echo " - Windows / Ubuntu / outras distros detectados automaticamente"
echo "================================================================"
