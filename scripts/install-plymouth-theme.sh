#!/usr/bin/env bash
set -euo pipefail

# Instala um tema Plymouth minimalista (fundo grafite #141517 + logo ReimsBox)
# para esconder mensagens do kernel durante o boot do Debian 13.
# Uso: ./scripts/install-plymouth-theme.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
THEME_DIR="/usr/share/plymouth/themes/reimsbox"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

echo "==> [1/4] Instalando Plymouth (se necessario)..."
if ! command -v plymouth-set-default-theme >/dev/null 2>&1; then
  sudo apt-get install -y plymouth plymouth-themes || {
    echo "AVISO: nao foi possivel instalar plymouth; pulando splash de boot."
    exit 0
  }
fi

echo "==> [2/4] Gerando logo ReimsBox (PNG transparente)..."
if [[ -f "${PROJECT_DIR}/iso/reims-installer-assets.py" ]]; then
  python3 "${PROJECT_DIR}/iso/reims-installer-assets.py" "${TMP_DIR}"
else
  python3 - "${TMP_DIR}" <<'PY'
import struct, sys, zlib
from pathlib import Path
def rr(x, y, x0, y0, x1, y1, r):
    if not (x0 <= x <= x1 and y0 <= y <= y1): return False
    if x0 + r <= x <= x1 - r or y0 + r <= y <= y1 - r: return True
    cx = x0 + r if x < x0 + r else x1 - r
    cy = y0 + r if y < y0 + r else y1 - r
    return (x - cx) ** 2 + (y - cy) ** 2 <= r ** 2
w = h = 128
raw = bytearray()
for y in range(h):
    raw.append(0)
    for x in range(w):
        if rr(x, y, 50, 18, 78, 110, 8) or rr(x, y, 18, 50, 110, 78, 8):
            raw.extend((233, 245, 157, 255))
        else:
            raw.extend((0, 0, 0, 0))
def ch(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
Path(sys.argv[1], "logo.png").write_bytes(
    b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + ch(b"IDAT", zlib.compress(bytes(raw), 6)) + ch(b"IEND", b"")
)
PY
fi

echo "==> [3/4] Criando tema em ${THEME_DIR}..."
sudo mkdir -p "${THEME_DIR}"
sudo cp "${TMP_DIR}/logo.png" "${THEME_DIR}/logo.png"

sudo tee "${THEME_DIR}/reimsbox.plymouth" >/dev/null <<EOF
[Plymouth Theme]
Name=ReimsBox
Description=Minimal charcoal boot splash for ReimsBox
ModuleName=script

[script]
ImageDir=${THEME_DIR}
ScriptFile=${THEME_DIR}/reimsbox.script
EOF

sudo tee "${THEME_DIR}/reimsbox.script" >/dev/null <<'EOF'
Window.SetBackgroundTopColor(0.078, 0.082, 0.090);
Window.SetBackgroundBottomColor(0.078, 0.082, 0.090);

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
EOF

echo "==> [4/4] Configurando boot e shutdown silenciosos (zero texto e zero cursor piscando)..."
# Plymouth imediato (sem atraso de 5s)
sudo mkdir -p /etc/plymouth
sudo tee /etc/plymouth/plymouthd.conf >/dev/null <<'EOF'
[Daemon]
Theme=reimsbox
ShowDelay=0
DeviceTimeout=8
EOF

# Silencia status do systemd durante boot e desligamento
sudo mkdir -p /etc/systemd/system.conf.d
sudo tee /etc/systemd/system.conf.d/99-reimsbox-silent.conf >/dev/null <<'EOF'
[Manager]
ShowStatus=no
LogLevel=err
EOF

# Parametros silenciosos no kernel (sem cursor '_', sem logs, sem mensagens de fsck/udev/systemd)
SILENT_ARGS="quiet splash loglevel=0 systemd.show_status=false rd.systemd.show_status=false udev.log_level=0 rd.udev.log_level=0 vt.global_cursor_default=0 fsck.mode=auto fsck.repair=yes"
if [[ -f /etc/default/grub ]]; then
  if sudo grep -qE '^#?GRUB_CMDLINE_LINUX_DEFAULT=' /etc/default/grub; then
    sudo sed -i -E "s|^#?GRUB_CMDLINE_LINUX_DEFAULT=.*|GRUB_CMDLINE_LINUX_DEFAULT=\"${SILENT_ARGS}\"|" /etc/default/grub
  else
    echo "GRUB_CMDLINE_LINUX_DEFAULT=\"${SILENT_ARGS}\"" | sudo tee -a /etc/default/grub >/dev/null
  fi
  # Remove texto "Loading Linux ... / Loading initial ramdisk ..." do GRUB
  if [[ -f /etc/grub.d/10_linux ]]; then
    sudo sed -i -E 's/^[[:space:]]*echo[[:space:]]+"\$\(gettext_printf "Loading /# [ReimsBox] echo Loading /' /etc/grub.d/10_linux || true
    sudo sed -i -E 's/^[[:space:]]*echo[[:space:]]+"\$\(gettext "Loading /# [ReimsBox] echo Loading /' /etc/grub.d/10_linux || true
  fi
  sudo update-grub || true
fi

sudo plymouth-set-default-theme -R reimsbox || {
  echo "AVISO: falha ao regenerar initramfs com Plymouth."
  exit 0
}

echo "Splash silencioso 'reimsbox' (boot + shutdown) instalado com sucesso!"
