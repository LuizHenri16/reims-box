#!/usr/bin/env bash
set -euo pipefail

# Instala o splash Plymouth ReimsBox e finaliza o boot/shutdown 100% silencioso
# (sem "Loading Linux / initial ramdisk", sem logs de kernel/systemd e sem cursor piscando — #7).
# Uso: ./scripts/install-plymouth-theme.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"

reims_require_non_root

THEME_DIR="/usr/share/plymouth/themes/reimsbox"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

echo "==> [1/4] Instalando Plymouth (se necessario)..."
if ! command -v plymouth-set-default-theme >/dev/null 2>&1; then
  reims_sudo apt-get install -y plymouth plymouth-themes || {
    echo "AVISO: nao foi possivel instalar plymouth; pulando splash de boot."
    exit 0
  }
fi

echo "==> [2/4] Gerando logo ReimsBox (PNG transparente)..."
if [[ -f "${PROJECT_DIR}/iso/reims-installer-assets.py" ]]; then
  python3 "${PROJECT_DIR}/iso/reims-installer-assets.py" "${TMP_DIR}"
else
  echo "Erro: iso/reims-installer-assets.py nao encontrado."
  exit 1
fi

echo "==> [3/4] Criando tema em ${THEME_DIR}..."
reims_sudo mkdir -p "${THEME_DIR}"
reims_sudo cp "${TMP_DIR}/logo.png" "${THEME_DIR}/logo.png"

reims_sudo_write 0644 "${THEME_DIR}/reimsbox.plymouth" <<EOF
[Plymouth Theme]
Name=ReimsBox
Description=Minimal charcoal boot splash for ReimsBox
ModuleName=script

[script]
ImageDir=${THEME_DIR}
ScriptFile=${THEME_DIR}/reimsbox.script
EOF

reims_sudo_write 0644 "${THEME_DIR}/reimsbox.script" <<'EOF'
Window.SetBackgroundTopColor(0.047, 0.063, 0.094);
Window.SetBackgroundBottomColor(0.047, 0.063, 0.094);

logo.image = Image("logo.png");
logo.sprite = Sprite(logo.image);
logo.sprite.SetX(Window.GetWidth() / 2 - logo.image.GetWidth() / 2);
logo.sprite.SetY(Window.GetHeight() / 2 - logo.image.GetHeight() / 2);

progress = 0;
fun refresh_callback () {
  progress++;
  pulse = 0.62 + 0.38 * Math.Sin(progress * 0.10);
  logo.sprite.SetOpacity(pulse);
}
Plymouth.SetRefreshFunction(refresh_callback);

# Esconde qualquer texto de status/mensagem sobre o icone (boot e shutdown)
fun message_callback (text) {
}
Plymouth.SetMessageFunction(message_callback);
Plymouth.SetUpdateStatusFunction(message_callback);
Plymouth.SetDisplayNormalFunction(fun () {});
EOF

echo "==> [4/4] Configurando boot e shutdown silenciosos (zero texto e zero cursor piscando)..."
reims_sudo_write 0644 /etc/plymouth/plymouthd.conf <<'EOF'
[Daemon]
Theme=reimsbox
ShowDelay=0
DeviceTimeout=8
EOF

reims_sudo_write 0644 /etc/systemd/system.conf.d/99-reimsbox-silent.conf <<'EOF'
[Manager]
ShowStatus=no
LogLevel=err
EOF

SILENT_ARGS="quiet splash loglevel=0 systemd.show_status=false rd.systemd.show_status=false udev.log_level=0 rd.udev.log_level=0 vt.global_cursor_default=0 printk.devkmsg=off consoleblank=0 fsck.mode=auto fsck.repair=yes"
if command -v nvidia-smi >/dev/null 2>&1 || lsmod 2>/dev/null | grep -qi '^nvidia'; then
  SILENT_ARGS="${SILENT_ARGS} nvidia-drm.modeset=1"
fi

if [[ -f /etc/default/grub ]]; then
  if reims_sudo grep -qE '^#?GRUB_CMDLINE_LINUX_DEFAULT=' /etc/default/grub; then
    reims_sudo sed -i -E "s|^#?GRUB_CMDLINE_LINUX_DEFAULT=.*|GRUB_CMDLINE_LINUX_DEFAULT=\"${SILENT_ARGS}\"|" /etc/default/grub
  else
    echo "GRUB_CMDLINE_LINUX_DEFAULT=\"${SILENT_ARGS}\"" | reims_sudo tee -a /etc/default/grub >/dev/null
  fi

  # Remove "Loading Linux ... / Loading initial ramdisk ..." do 10_linux e do grub.cfg gerado
  reims_sudo_write 0755 /usr/local/sbin/reimsbox-silence-grub <<'EOF'
#!/usr/bin/env python3
import re
from pathlib import Path

p10 = Path("/etc/grub.d/10_linux")
if p10.is_file():
    bak = Path("/etc/grub.d/10_linux.reimsbox.bak")
    if not bak.exists():
        bak.write_bytes(p10.read_bytes())
    txt = p10.read_text(encoding="utf-8", errors="ignore")
    txt2 = re.sub(
        r'(?m)^([ \t]*)(echo[ \t]+[\'"]?\$\(echo[ \t]+"\$message"[ \t]*\|[ \t]*grub_quote\)[\'"]?)$',
        r'\1# [ReimsBox] \2',
        txt,
    )
    txt2 = re.sub(
        r'(?m)^([ \t]*)(echo[ \t]+[^\n]*Loading (?:Linux|initial ramdisk)[^\n]*)$',
        r'\1# [ReimsBox] \2',
        txt2,
    )
    if txt2 != txt:
        p10.write_text(txt2, encoding="utf-8")

cfg = Path("/boot/grub/grub.cfg")
if cfg.is_file():
    ctxt = cfg.read_text(encoding="utf-8", errors="ignore")
    ctxt2 = re.sub(
        r"(?m)^([ \t]*)(echo[ \t]+['\"]Loading (?:Linux|initial ramdisk)[^\n]*)$",
        r"\1# [ReimsBox] \2",
        ctxt,
    )
    if ctxt2 != ctxt:
        cfg.write_text(ctxt2, encoding="utf-8")
EOF
  reims_sudo /usr/local/sbin/reimsbox-silence-grub

  # Mantem grub.cfg silencioso mesmo apos futuras atualizacoes de kernel/grub via APT
  if [[ -d /etc/kernel/postinst.d ]]; then
    reims_sudo_write 0755 /etc/kernel/postinst.d/zz-reimsbox-silent-grub <<'EOF'
#!/bin/sh
[ -x /usr/local/sbin/reimsbox-silence-grub ] && /usr/local/sbin/reimsbox-silence-grub || true
exit 0
EOF
  fi

  if [[ -d /etc/initramfs-tools/conf.d ]]; then
    reims_sudo_write 0644 /etc/initramfs-tools/conf.d/99-reimsbox-splash <<'EOF'
FRAMEBUFFER=y
EOF
  fi
  reims_sudo update-grub || true
  reims_sudo /usr/local/sbin/reimsbox-silence-grub || true
fi

reims_sudo plymouth-set-default-theme -R reimsbox || {
  echo "AVISO: falha ao regenerar initramfs com Plymouth."
  exit 0
}

echo "Splash silencioso 'reimsbox' (boot + shutdown) instalado com sucesso!"
