#!/usr/bin/env bash
set -euo pipefail

# Gera uma ISO bootavel (UEFI + BIOS) baseada no Debian 13 netinst oficial,
# com preseed automatico + instalador grafico GTK + tema ReimsBox no menu de boot
# + setup de primeiro boot abrindo o painel visual.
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
  echo "  sudo apt-get update && sudo apt-get install -y xorriso curl python3"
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

echo "==> [1/5] Preparando payload do ReimsBox..."
mkdir -p "${WORK_DIR}/reims-book/iso" "${WORK_DIR}/reims-firstboot" "${WORK_DIR}/boot/grub/themes/reimsbox" "${WORK_DIR}/isolinux"
cp -a "${PROJECT_DIR}/install.sh" "${PROJECT_DIR}/README.md" "${PROJECT_DIR}/scripts" "${PROJECT_DIR}/panel" "${WORK_DIR}/reims-book/"
cp "${SCRIPT_DIR}/reims-installer-assets.py" "${WORK_DIR}/reims-book/iso/reims-installer-assets.py"
cp "${SCRIPT_DIR}/reims-firstboot.sh" "${WORK_DIR}/reims-firstboot/reims-firstboot.sh"
cp "${SCRIPT_DIR}/reims-firstboot.service" "${WORK_DIR}/reims-firstboot/reims-firstboot.service"
cp "${SCRIPT_DIR}/preseed.cfg" "${WORK_DIR}/preseed.cfg"
chmod +x "${WORK_DIR}/reims-book/install.sh" "${WORK_DIR}/reims-book/scripts/"*.sh "${WORK_DIR}/reims-firstboot/reims-firstboot.sh"

HAS_THEME=0
if command -v python3 >/dev/null 2>&1 && [[ -f "${SCRIPT_DIR}/reims-installer-assets.py" ]]; then
  echo "==> [2/5] Gerando tema GRUB e banner grafico ReimsBox..."
  python3 "${SCRIPT_DIR}/reims-installer-assets.py" "${WORK_DIR}/boot/grub/themes/reimsbox"
  HAS_THEME=1
else
  echo "==> [2/5] python3 ausente; pulando geracao de tema visual da ISO."
fi

echo "==> [3/5] Extraindo menus de boot (GRUB UEFI e ISOLINUX BIOS)..."
xorriso -osirrox on -indev "${INPUT_ISO}" \
  -extract /boot/grub/grub.cfg "${WORK_DIR}/boot/grub/grub.cfg" \
  -extract /isolinux/txt.cfg "${WORK_DIR}/isolinux/txt.cfg" 2>/dev/null || true

# Injeta o banner ReimsBox dentro do initrd grafico GTK (se disponivel)
CUSTOM_GTK_INITRD=""
if [[ "${HAS_THEME}" -eq 1 ]] && command -v gzip >/dev/null 2>&1 && command -v cpio >/dev/null 2>&1; then
  xorriso -osirrox on -indev "${INPUT_ISO}" \
    -extract /install.amd/gtk/initrd.gz "${WORK_DIR}/gtk-initrd.gz" 2>/dev/null || true
  if [[ -f "${WORK_DIR}/gtk-initrd.gz" ]]; then
    echo " -> Aplicando banner ReimsBox no instalador grafico GTK..."
    mkdir -p "${WORK_DIR}/gtk-overlay/usr/share/graphics"
    cp "${WORK_DIR}/boot/grub/themes/reimsbox/banner.png" "${WORK_DIR}/gtk-overlay/usr/share/graphics/logo_debian.png"
    (
      cd "${WORK_DIR}/gtk-overlay"
      find . -print0 | cpio --null -o -H newc --quiet | gzip -9 > "${WORK_DIR}/banner-overlay.cpio.gz"
    )
    cat "${WORK_DIR}/gtk-initrd.gz" "${WORK_DIR}/banner-overlay.cpio.gz" > "${WORK_DIR}/initrd-reimsbox.gz"
    CUSTOM_GTK_INITRD="${WORK_DIR}/initrd-reimsbox.gz"
  fi
fi

echo "==> [4/5] Configurando menu GRUB exclusivo ReimsBox..."
if [[ -f "${WORK_DIR}/boot/grub/grub.cfg" ]]; then
  chmod u+w "${WORK_DIR}/boot/grub/grub.cfg"
  cat > "${WORK_DIR}/boot/grub/grub.cfg" <<'EOF'
if loadfont /boot/grub/font.pf2 ; then
  set gfxmode=1920x1080,1280x720,1024x768,auto
  set gfxpayload=keep
  insmod efi_gop
  insmod efi_uga
  insmod all_video
  insmod gfxterm
  insmod png
  terminal_output gfxterm
fi

if [ -f /boot/grub/themes/reimsbox/theme.txt ]; then
  set theme=/boot/grub/themes/reimsbox/theme.txt
  export theme
fi

set menu_color_normal=light-gray/black
set menu_color_highlight=light-green/black
set default=0
set timeout=10

menuentry --hotkey=r 'Instalar ReimsBox (Grafico - escolher particao)' {
    set background_color=black
    linux    /install.amd/vmlinuz auto=true priority=high preseed/file=/cdrom/preseed.cfg vga=788 --- quiet
    initrd   /install.amd/gtk/initrd.gz
}

menuentry --hotkey=t 'Instalar ReimsBox (Modo texto - fallback)' {
    set background_color=black
    linux    /install.amd/vmlinuz auto=true priority=high preseed/file=/cdrom/preseed.cfg vga=788 --- quiet
    initrd   /install.amd/initrd.gz
}

if [ "${grub_platform}" = "efi" ]; then
  menuentry 'Configuracoes da UEFI / BIOS' {
    fwsetup
  }
fi
EOF
fi

if [[ -f "${WORK_DIR}/isolinux/txt.cfg" ]]; then
  chmod u+w "${WORK_DIR}/isolinux/txt.cfg"
  cat > "${WORK_DIR}/isolinux/txt.cfg" <<'EOF'
default reimsbox
prompt 0
timeout 100

label reimsbox
	menu label ^Instalar ReimsBox (Grafico - escolher particao)
	kernel /install.amd/vmlinuz
	append auto=true priority=high preseed/file=/cdrom/preseed.cfg vga=788 initrd=/install.amd/gtk/initrd.gz --- quiet

label reimsbox-text
	menu label Instalar ReimsBox (Modo ^texto - fallback)
	kernel /install.amd/vmlinuz
	append auto=true priority=high preseed/file=/cdrom/preseed.cfg vga=788 initrd=/install.amd/initrd.gz --- quiet
EOF
fi

echo "==> [5/5] Gerando ISO hibrida bootavel: ${OUTPUT_ISO}"
rm -f "${OUTPUT_ISO}"
MAP_ARGS=(
  -map "${WORK_DIR}/preseed.cfg" /preseed.cfg
  -map "${WORK_DIR}/reims-book" /reims-book
  -map "${WORK_DIR}/reims-firstboot" /reims-firstboot
)
if [[ "${HAS_THEME}" -eq 1 ]]; then
  MAP_ARGS+=(-map "${WORK_DIR}/boot/grub/themes/reimsbox" /boot/grub/themes/reimsbox)
fi
if [[ -n "${CUSTOM_GTK_INITRD}" && -f "${CUSTOM_GTK_INITRD}" ]]; then
  MAP_ARGS+=(-map "${CUSTOM_GTK_INITRD}" /install.amd/gtk/initrd.gz)
fi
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
echo " No boot, escolha: 'Instalar ReimsBox (Grafico - escolher particao)'"
echo "================================================================"
