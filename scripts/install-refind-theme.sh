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

if ! sudo test -d "${REFIND_DIR}"; then
  echo "==> Registrando rEFInd na particao EFI (/boot/efi)..."
  sudo refind-install --yes
fi

echo "==> [2/4] Gerando icones horizontais e fundo ReimsBox..."
python3 "${SCRIPT_DIR}/generate-refind-assets.py" "${TMP_DIR}"

echo "==> [3/4] Instalando tema em ${THEME_DIR}..."
sudo mkdir -p "${THEME_DIR}/icons"
sudo cp "${TMP_DIR}/banner.png" "${TMP_DIR}/selection_big.png" "${TMP_DIR}/selection_small.png" "${THEME_DIR}/"
sudo cp "${TMP_DIR}/icons/"*.png "${THEME_DIR}/icons/"

# Detecta loader EFI do Debian com sudo (pois /boot/efi costuma ser 0700 root:root)
DEBIAN_LOADER="/EFI/debian/grubx64.efi"
if sudo test -f /boot/efi/EFI/debian/shimx64.efi; then
  DEBIAN_LOADER="/EFI/debian/shimx64.efi"
fi

# Desativa duplicatas (GRUB EFI, vmlinuz crus, MokManager, fallback BOOTX64)
# e cria uma unica entrada limpa "ReimsBox" ao lado do Windows / Ubuntu / outras distros.
sudo tee "${THEME_DIR}/theme.conf" >/dev/null <<EOF
# Tema horizontal ReimsBox para rEFInd (Boot Picker minimalista)
hideui singleuser,hints,arrows,badges
icons_dir /EFI/refind/themes/reimsbox/icons
banner /EFI/refind/themes/reimsbox/banner.png
banner_scale fillscreen
selection_big /EFI/refind/themes/reimsbox/selection_big.png
selection_small /EFI/refind/themes/reimsbox/selection_small.png
big_icon_size 128
small_icon_size 48
showtools shutdown,reboot,firmware
scanfor manual,internal
scan_all_linux_kernels false
fold_linux_kernels false
dont_scan_dirs EFI/debian,EFI/refind,EFI/BOOT,EFI/tools
dont_scan_files fbx64.efi,mmx64.efi,MokManager.efi,bootmgr.efi,memtest86.efi,BOOTX64.EFI,bootx64.efi
timeout 5
default_selection "ReimsBox"

menuentry "ReimsBox" {
    icon /EFI/refind/themes/reimsbox/icons/os_reimsbox.png
    loader ${DEBIAN_LOADER}
}
EOF

echo "==> [4/4] Ativando tema em refind.conf..."
ACTIVATED=0
for conf in "${REFIND_DIR}/refind.conf" "/boot/efi/EFI/BOOT/refind.conf"; do
  if sudo test -f "${conf}"; then
    if ! sudo test -f "${conf}.reimsbox.bak"; then
      sudo cp "${conf}" "${conf}.reimsbox.bak"
    fi
    # Remove include antigo e garante que o tema ReimsBox fique POR ULTIMO (sobrescreve defaults)
    sudo sed -i '/themes\/reimsbox\/theme\.conf/d; /ReimsBox horizontal Boot Picker theme/d' "${conf}"
    printf '\n# ReimsBox horizontal Boot Picker theme\ninclude themes/reimsbox/theme.conf\n' | sudo tee -a "${conf}" >/dev/null
    echo " -> Tema ativado em ${conf}"
    ACTIVATED=1
  fi
done
if [[ "${ACTIVATED}" -eq 0 ]]; then
  echo "AVISO: nenhum refind.conf encontrado em /boot/efi/EFI/refind ou EFI/BOOT."
fi

# Copia icones tambem para o diretorio padrao de icones do rEFInd como fallback
if sudo test -d "${REFIND_DIR}/icons"; then
  sudo cp "${TMP_DIR}/icons/"*.png "${REFIND_DIR}/icons/"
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
