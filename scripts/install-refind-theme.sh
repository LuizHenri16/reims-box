#!/usr/bin/env bash
set -euo pipefail

# Instala o gerenciador de boot UEFI horizontal rEFInd com o tema ReimsBox
# (icones lado a lado estilo Boot Picker, handoff grafico sem cursor e deteccao
# automatica de shimx64.efi / grubx64.efi em EFI/debian ou EFI/ReimsBox — #7).
#
# Uso:
#   ./scripts/install-refind-theme.sh              # instala rEFInd + tema ReimsBox
#   ./scripts/install-refind-theme.sh --hide-grub  # tambem oculta menu GRUB intermediario

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"

reims_require_non_root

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

REFIND_DIR="/boot/efi/EFI/refind"
THEME_DIR="${REFIND_DIR}/themes/reimsbox"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

echo "==> [1/4] Instalando rEFInd..."
if ! command -v refind-install >/dev/null 2>&1; then
  reims_sudo apt-get update
  reims_sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y refind
fi

if ! reims_sudo test -d "${REFIND_DIR}"; then
  echo "==> Registrando rEFInd na particao EFI (/boot/efi)..."
  reims_sudo refind-install --yes
fi

echo "==> [2/4] Gerando icones horizontais e fundo ReimsBox..."
python3 "${SCRIPT_DIR}/generate-refind-assets.py" "${TMP_DIR}"

echo "==> [3/4] Instalando tema em ${THEME_DIR}..."
reims_sudo mkdir -p "${THEME_DIR}/icons"
reims_sudo cp "${TMP_DIR}/banner.png" "${TMP_DIR}/selection_big.png" "${TMP_DIR}/selection_small.png" "${THEME_DIR}/"
reims_sudo cp "${TMP_DIR}/icons/"*.png "${THEME_DIR}/icons/"

# Detecta loader EFI automaticamente (ISO Live grava EFI/ReimsBox; Debian padrao grava EFI/debian)
DEBIAN_LOADER="/EFI/debian/grubx64.efi"
for cand in \
  "/EFI/ReimsBox/shimx64.efi" \
  "/EFI/ReimsBox/grubx64.efi" \
  "/EFI/debian/shimx64.efi" \
  "/EFI/debian/grubx64.efi"; do
  if reims_sudo test -f "/boot/efi${cand}"; then
    DEBIAN_LOADER="${cand}"
    break
  fi
done
echo " -> Loader EFI detectado para ReimsBox: ${DEBIAN_LOADER}"

reims_sudo_write 0644 "${THEME_DIR}/theme.conf" <<EOF
# Tema horizontal ReimsBox para rEFInd (Boot Picker minimalista e silencioso)
hideui singleuser,hints,arrows,badges
icons_dir /EFI/refind/themes/reimsbox/icons
banner /EFI/refind/themes/reimsbox/banner.png
banner_scale fillscreen
selection_big /EFI/refind/themes/reimsbox/selection_big.png
selection_small /EFI/refind/themes/reimsbox/selection_small.png
big_icon_size 128
small_icon_size 48
showtools shutdown,reboot,firmware
use_graphics_for osx,linux,windows
scanfor manual,internal
scan_all_linux_kernels false
fold_linux_kernels false
dont_scan_dirs EFI/debian,EFI/ReimsBox,EFI/refind,EFI/BOOT,EFI/tools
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
  if reims_sudo test -f "${conf}"; then
    if ! reims_sudo test -f "${conf}.reimsbox.bak"; then
      reims_sudo cp "${conf}" "${conf}.reimsbox.bak"
    fi
    reims_sudo sed -i '/themes\/reimsbox\/theme\.conf/d; /ReimsBox horizontal Boot Picker theme/d' "${conf}"
    printf '\n# ReimsBox horizontal Boot Picker theme\ninclude themes/reimsbox/theme.conf\n' | reims_sudo tee -a "${conf}" >/dev/null
    echo " -> Tema ativado em ${conf}"
    ACTIVATED=1
  fi
done
if [[ "${ACTIVATED}" -eq 0 ]]; then
  echo "AVISO: nenhum refind.conf encontrado em /boot/efi/EFI/refind ou EFI/BOOT."
fi

if reims_sudo test -d "${REFIND_DIR}/icons"; then
  reims_sudo cp "${TMP_DIR}/icons/"*.png "${REFIND_DIR}/icons/"
fi

if [[ "${HIDE_GRUB}" -eq 1 && -f /etc/default/grub ]]; then
  echo "==> Ajustando GRUB_TIMEOUT=0 / hidden para ir direto do rEFInd ao splash Plymouth..."
  if [[ ! -f /etc/default/grub.reimsbox.bak ]]; then
    reims_sudo cp /etc/default/grub /etc/default/grub.reimsbox.bak
  fi
  for kv in "GRUB_TIMEOUT=0" "GRUB_TIMEOUT_STYLE=hidden" "GRUB_RECORDFAIL_TIMEOUT=0"; do
    k="${kv%%=*}"
    if reims_sudo grep -qE "^#?${k}=" /etc/default/grub; then
      reims_sudo sed -i -E "s|^#?${k}=.*|${kv}|" /etc/default/grub
    else
      echo "${kv}" | reims_sudo tee -a /etc/default/grub >/dev/null
    fi
  done
  reims_sudo update-grub
  if [[ -x /usr/local/sbin/reimsbox-silence-grub ]]; then
    reims_sudo /usr/local/sbin/reimsbox-silence-grub || true
  fi
fi

echo ""
echo "================================================================"
echo " rEFInd + tema horizontal ReimsBox instalado com sucesso!"
echo " Loader: ${DEBIAN_LOADER}"
echo " Reinicie (sudo reboot) para ver os icones lado a lado."
echo "================================================================"
