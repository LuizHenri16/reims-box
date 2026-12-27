#!/usr/bin/env bash
set -euo pipefail

# Gera uma ISO bootavel (UEFI + BIOS) baseada no Debian 13 netinst oficial,
# com preseed automatico + projeto Reims-Book + setup de primeiro boot.
#
# Deve ser executado em Linux (Debian/Ubuntu) ou WSL2.
# Uso:
#   ./iso/build-iso.sh [caminho-para-debian-13-netinst.iso] [saida.iso]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
INPUT_ISO="${1:-${SCRIPT_DIR}/debian-13-netinst-amd64.iso}"
OUTPUT_ISO="${2:-${SCRIPT_DIR}/reimsbox-debian13-amd64.iso}"

if ! command -v xorriso >/dev/null 2>&1; then
  echo "Erro: 'xorriso' nao encontrado."
  echo "Instale em Debian/Ubuntu/WSL2 com:"
  echo "  sudo apt-get update && sudo apt-get install -y xorriso curl"
  exit 1
fi

if [[ ! -f "${INPUT_ISO}" ]]; then
  echo "ISO base nao encontrada em: ${INPUT_ISO}"
  echo "Baixe a ISO oficial Debian 13 (trixie) amd64 netinst e salve nesse caminho,"
  echo "ou passe o caminho como argumento:"
  echo "  ./iso/build-iso.sh /caminho/debian-13.x.x-amd64-netinst.iso"
  echo ""
  echo "Download oficial: https://www.debian.org/distrib/netinst"
  exit 1
fi

WORK_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

echo "==> [1/4] Preparando payload do Reims-Book..."
mkdir -p "${WORK_DIR}/reims-book" "${WORK_DIR}/reims-firstboot" "${WORK_DIR}/boot/grub" "${WORK_DIR}/isolinux"
cp -a "${PROJECT_DIR}/install.sh" "${PROJECT_DIR}/README.md" "${PROJECT_DIR}/scripts" "${PROJECT_DIR}/panel" "${WORK_DIR}/reims-book/"
cp "${SCRIPT_DIR}/reims-firstboot.sh" "${WORK_DIR}/reims-firstboot/reims-firstboot.sh"
cp "${SCRIPT_DIR}/reims-firstboot.service" "${WORK_DIR}/reims-firstboot/reims-firstboot.service"
cp "${SCRIPT_DIR}/preseed.cfg" "${WORK_DIR}/preseed.cfg"
chmod +x "${WORK_DIR}/reims-book/install.sh" "${WORK_DIR}/reims-book/scripts/"*.sh "${WORK_DIR}/reims-firstboot/reims-firstboot.sh"

echo "==> [2/4] Extraindo menus de boot (GRUB UEFI e ISOLINUX BIOS)..."
xorriso -osirrox on -indev "${INPUT_ISO}" \
  -extract /boot/grub/grub.cfg "${WORK_DIR}/boot/grub/grub.cfg" \
  -extract /isolinux/txt.cfg "${WORK_DIR}/isolinux/txt.cfg" 2>/dev/null || true

echo "==> [3/4] Adicionando entrada 'Instalar ReimsBox (Debian 13)'..."
if [[ -f "${WORK_DIR}/boot/grub/grub.cfg" ]]; then
  chmod u+w "${WORK_DIR}/boot/grub/grub.cfg"
  cat >> "${WORK_DIR}/boot/grub/grub.cfg" <<'EOF'

menuentry --hotkey=r 'Instalar ReimsBox (Debian 13 - escolher particao)' {
    set background_color=black
    linux    /install.amd/vmlinuz auto=true priority=high preseed/file=/cdrom/preseed.cfg vga=788 --- quiet
    initrd   /install.amd/initrd.gz
}
EOF
fi

if [[ -f "${WORK_DIR}/isolinux/txt.cfg" ]]; then
  chmod u+w "${WORK_DIR}/isolinux/txt.cfg"
  cat >> "${WORK_DIR}/isolinux/txt.cfg" <<'EOF'

label reimsbox
	menu label ^Instalar ReimsBox (Debian 13 - escolher particao)
	kernel /install.amd/vmlinuz
	append auto=true priority=high preseed/file=/cdrom/preseed.cfg vga=788 initrd=/install.amd/initrd.gz --- quiet
EOF
fi

echo "==> [4/4] Gerando ISO hibrida bootavel: ${OUTPUT_ISO}"
rm -f "${OUTPUT_ISO}"
MAP_ARGS=(
  -map "${WORK_DIR}/preseed.cfg" /preseed.cfg
  -map "${WORK_DIR}/reims-book" /reims-book
  -map "${WORK_DIR}/reims-firstboot" /reims-firstboot
)
if [[ -f "${WORK_DIR}/boot/grub/grub.cfg" ]]; then
  MAP_ARGS+=(-map "${WORK_DIR}/boot/grub/grub.cfg" /boot/grub/grub.cfg)
fi
if [[ -f "${WORK_DIR}/isolinux/txt.cfg" ]]; then
  MAP_ARGS+=(-map "${WORK_DIR}/isolinux/txt.cfg" /isolinux/txt.cfg)
fi

xorriso -indev "${INPUT_ISO}" \
  -outdev "${OUTPUT_ISO}" \
  -boot_image any replay \
  "${MAP_ARGS[@]}" \
  -commit

echo ""
echo "================================================================"
echo " ISO gerada com sucesso!"
echo " Arquivo: ${OUTPUT_ISO}"
echo " Grave no pendrive com Rufus (modo DD) ou Ventoy."
echo " No boot, escolha: 'Instalar ReimsBox (Debian 13 - escolher particao)'"
echo "================================================================"
