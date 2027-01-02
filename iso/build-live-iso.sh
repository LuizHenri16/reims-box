#!/usr/bin/env bash
set -euo pipefail

# Gera a ISO Live Visual ReimsBox (Debian 13 + Sway + WebKitGTK Kiosk)
# com instalador grafico proprio (Tahoe Liquid Glass), escolha visual de espaco
# vazio / disco vazio / manual (+ GParted) e suporte opcional a reims-vgpu offline.
#
# Deve ser executado como root em Debian/Ubuntu (ou WSL2 Linux).
# Uso:
#   sudo ./iso/build-live-iso.sh [--out caminho.iso] [--reims-tarball arquivo.tar.gz]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUTPUT_ISO="${SCRIPT_DIR}/reimsbox-live-debian13-amd64.iso"
REIMS_TARBALL=""
INCLUDE_GPARTED=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) OUTPUT_ISO="$2"; shift 2 ;;
    --reims-tarball) REIMS_TARBALL="$2"; shift 2 ;;
    --no-gparted) INCLUDE_GPARTED=0; shift ;;
    -h|--help)
      echo "Uso: sudo ./iso/build-live-iso.sh [--out saida.iso] [--reims-tarball reims-ctl.tar.gz] [--no-gparted]"
      exit 0
      ;;
    *) echo "Argumento desconhecido: $1"; exit 1 ;;
  esac
done

for tool in debootstrap mksquashfs xorriso grub-mkrescue; do
  if ! command -v "${tool}" >/dev/null 2>&1; then
    echo "Erro: '${tool}' nao encontrado."
    echo "Instale com: sudo apt-get update && sudo apt-get install -y debootstrap squashfs-tools xorriso grub-pc-bin grub-efi-amd64-bin grub-common mtools"
    exit 1
  fi
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "Erro: execute com sudo."
  exit 1
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/reimsbox-live.XXXXXX")"
CHROOT_DIR="${WORK_DIR}/chroot"
ISO_DIR="${WORK_DIR}/iso"

cleanup() {
  for mp in dev/pts dev proc sys run; do
    umount -lf "${CHROOT_DIR}/${mp}" 2>/dev/null || true
  done
  rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

echo "==> [1/6] Bootstrapping Debian 13 (trixie) minimo..."
debootstrap --arch=amd64 --components=main,contrib,non-free,non-free-firmware trixie "${CHROOT_DIR}" http://deb.debian.org/debian

echo "==> [2/6] Instalando kernel, live-boot, Sway, WebKitGTK, GParted e utilitarios de disco..."
for mp in dev dev/pts proc sys run; do
  mkdir -p "${CHROOT_DIR}/${mp}"
  mount --bind "/${mp}" "${CHROOT_DIR}/${mp}"
done

GPARTED_PKG="gparted"
if [[ "${INCLUDE_GPARTED}" -eq 0 ]]; then
  echo " -> Modo enxuto: omitindo gparted (usando parted + instalador visual)."
  GPARTED_PKG=""
fi

chroot "${CHROOT_DIR}" /usr/bin/env DEBIAN_FRONTEND=noninteractive GPARTED_PKG="${GPARTED_PKG}" bash -euo pipefail -c '
  apt-get update
  apt-get install -y --no-install-recommends \
    linux-image-amd64 live-boot systemd-sysv sudo curl python3 ca-certificates \
    sway xwayland python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
    network-manager wpasupplicant rfkill parted ${GPARTED_PKG} dosfstools e2fsprogs squashfs-tools os-prober \
    grub-efi-amd64-bin grub-pc-bin grub2-common efibootmgr pciutils usbutils \
    udev util-linux fonts-dejavu-core seatd dbus dbus-user-session libpam-systemd \
    xkb-data mesa-vulkan-drivers libgl1-mesa-dri libegl-mesa0 libgbm1 \
    firmware-linux-free firmware-amd-graphics firmware-intel-graphics firmware-nvidia-graphics \
    firmware-iwlwifi firmware-realtek firmware-atheros
  apt-get clean
  rm -rf /var/lib/apt/lists/*
  # Enxuga documentacao, manpages, locales nao usados e checksums dpkg dentro da ISO Live
  rm -rf /usr/share/doc/* /usr/share/man/* /usr/share/info/* /usr/share/lintian/* /usr/share/groff/*
  rm -f /var/lib/dpkg/info/*.md5sums
  if [[ -d /usr/share/locale ]]; then
    find /usr/share/locale -mindepth 1 -maxdepth 1 -type d \
      ! -name "en" ! -name "en_US" ! -name "pt" ! -name "pt_BR" \
      -exec rm -rf {} +
  fi
  systemctl enable seatd dbus wpa_supplicant NetworkManager >/dev/null 2>&1 || true
  echo "reimsbox-live" > /etc/hostname
  id -u live >/dev/null 2>&1 || useradd -m -s /bin/bash live
  echo "live:live" | chpasswd
  usermod -aG sudo,video,audio,render,input,netdev live
  echo "live ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/99-reims-live
  chmod 0440 /etc/sudoers.d/99-reims-live
'

echo "==> [3/6] Injetando payload ReimsBox + Instalador Visual..."
mkdir -p "${CHROOT_DIR}/opt/reimsbox/iso"
cp -a "${PROJECT_DIR}/install.sh" "${PROJECT_DIR}/README.md" "${PROJECT_DIR}/scripts" "${PROJECT_DIR}/panel" "${CHROOT_DIR}/opt/reimsbox/"
# Copia iso/ excluindo imagens *.iso ja existentes (evita ISOs aninhadas gigantes!)
(
  cd "${PROJECT_DIR}/iso"
  tar -cf - --exclude='*.iso' --exclude='*.iso.part*' .
) | tar -xf - -C "${CHROOT_DIR}/opt/reimsbox/iso"
chmod +x "${CHROOT_DIR}/opt/reimsbox/install.sh" "${CHROOT_DIR}/opt/reimsbox/scripts/"*.sh "${CHROOT_DIR}/opt/reimsbox/iso/live-installer/launch-installer.sh"

# Autologin na tty1 iniciando diretamente o Instalador Visual em fullscreen
mkdir -p "${CHROOT_DIR}/etc/systemd/system/getty@tty1.service.d"
cat > "${CHROOT_DIR}/etc/systemd/system/getty@tty1.service.d/autologin.conf" <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear %I $TERM
EOF

cat > "${CHROOT_DIR}/root/.bash_profile" <<'EOF'
if [[ -z "${WAYLAND_DISPLAY:-}" && "$(tty 2>/dev/null || true)" == "/dev/tty1" && ! -f /tmp/reims-installer-ran ]]; then
  touch /tmp/reims-installer-ran
  bash /opt/reimsbox/iso/live-installer/launch-installer.sh || true
fi
EOF

echo "==> [4/6] Preparando arvore ISO (squashfs + kernel/initrd + tema GRUB)..."
mkdir -p "${ISO_DIR}/live" "${ISO_DIR}/boot/grub/themes/reimsbox"
cp "${CHROOT_DIR}/boot/vmlinuz-"* "${ISO_DIR}/live/vmlinuz"
cp "${CHROOT_DIR}/boot/initrd.img-"* "${ISO_DIR}/live/initrd.img"

if [[ -n "${REIMS_TARBALL}" && -f "${REIMS_TARBALL}" ]]; then
  echo " -> Embutindo reims-vgpu offline: ${REIMS_TARBALL}"
  mkdir -p "${ISO_DIR}/reimsbox-offline"
  cp "${REIMS_TARBALL}" "${ISO_DIR}/reimsbox-offline/"
fi

for mp in run sys proc dev/pts dev; do
  umount -lf "${CHROOT_DIR}/${mp}" 2>/dev/null || true
done

mksquashfs "${CHROOT_DIR}" "${ISO_DIR}/live/filesystem.squashfs" -comp zstd -Xcompression-level 19 -b 1M -e boot

echo "==> [5/6] Configurando menu GRUB com tema ReimsBox..."
if [[ -f "${SCRIPT_DIR}/reims-installer-assets.py" ]]; then
  python3 "${SCRIPT_DIR}/reims-installer-assets.py" "${ISO_DIR}/boot/grub/themes/reimsbox"
fi

cat > "${ISO_DIR}/boot/grub/grub.cfg" <<'EOF'
if loadfont /boot/grub/font.pf2 ; then
  set gfxmode=1920x1080,1280x720,1024x768,auto
  set gfxpayload=keep
  insmod all_video
  insmod gfxterm
  insmod png
  terminal_output gfxterm
fi
if [ -f /boot/grub/themes/reimsbox/theme.txt ]; then
  set theme=/boot/grub/themes/reimsbox/theme.txt
  export theme
fi
set default=0
set timeout=8

menuentry 'Iniciar Instalador Visual ReimsBox' {
  linux /live/vmlinuz boot=live components quiet splash
  initrd /live/initrd.img
}

menuentry 'Iniciar ReimsBox (Safe graphics / nomodeset)' {
  linux /live/vmlinuz boot=live components nomodeset
  initrd /live/initrd.img
}

if [ "${grub_platform}" = "efi" ]; then
  menuentry 'Configuracoes da UEFI / BIOS' {
    fwsetup
  }
fi
EOF

echo "==> [6/6] Gerando ISO hibrida UEFI+BIOS: ${OUTPUT_ISO}"
rm -f "${OUTPUT_ISO}"
grub-mkrescue -o "${OUTPUT_ISO}" "${ISO_DIR}" -- -volid "REIMSBOX_LIVE"

echo ""
echo "================================================================"
echo " ISO Live Visual ReimsBox gerada com sucesso!"
echo " Arquivo: ${OUTPUT_ISO}"
echo " Grave com Rufus (DD) ou Ventoy."
echo "================================================================"
