#!/usr/bin/env bash
set -euo pipefail

# Instala um tema GRUB minimalista (1920x1080, paleta grafite + menta + ambar)
# em /boot/grub/themes/reims-book e atualiza /etc/default/grub com backup seguro.
# Uso: ./scripts/install-grub-theme.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

THEME_DIR="/boot/grub/themes/reims-book"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

echo "==> [1/4] Gerando background PNG minimalista (Python stdlib, sem dependencias)..."
python3 - "${TMP_DIR}" <<'PY'
import math
import struct
import sys
import zlib
from pathlib import Path

out = Path(sys.argv[1])

def write_png(path: Path, w: int, h: int, pixel_fn) -> None:
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            r, g, b, a = pixel_fn(x, y, w, h)
            raw.extend((r, g, b, a))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))

# Fundo 640x360 escalado limpo pelo GRUB (gera rapido e fica super suave!)
def bg_px(x, y, w, h):
    nx = x / max(1, w - 1)
    ny = y / max(1, h - 1)
    # Base grafite #141517 com leve brilho radial menta/ambar nos cantos
    d_mint = math.hypot(nx - 0.16, ny - 0.85)
    d_amb = math.hypot(nx - 0.84, ny - 0.15)
    mint_g = max(0.0, 1.0 - d_mint / 0.65) ** 2.2
    amb_g = max(0.0, 1.0 - d_amb / 0.62) ** 2.2
    r = int(min(255, 18 + amb_g * 28 + mint_g * 6))
    g = int(min(255, 19 + amb_g * 19 + mint_g * 22))
    b = int(min(255, 22 + amb_g * 8 + mint_g * 14))
    return (r, g, b, 255)

write_png(out / "background.png", 640, 360, bg_px)

# Barra de selecao 3-slice: borda menta fixa (w) + fundo translucido (c) + borda fina (e)
def sel_w(x, y, w, h):
    return (134, 239, 172, 240)  # #86efac menta

def sel_c(x, y, w, h):
    if y == 0 or y == h - 1:
        return (255, 255, 255, 34)
    return (255, 255, 255, 22)

def sel_e(x, y, w, h):
    return (255, 255, 255, 34)

write_png(out / "select_w.png", 4, 36, sel_w)
write_png(out / "select_c.png", 16, 36, sel_c)
write_png(out / "select_e.png", 1, 36, sel_e)

# Caixa simples para progress/timeout
def solid_px(color):
    return lambda x, y, w, h: color

write_png(out / "progress_bg_c.png", 8, 6, solid_px((255, 255, 255, 28)))
write_png(out / "progress_hl_c.png", 8, 6, solid_px((240, 169, 76, 255)))  # #f0a94c ambar
PY

cat > "${TMP_DIR}/theme.txt" <<'EOF'
# ReimsBox GRUB Theme — Grafite + Menta + Ambar

title-text: ""
desktop-image: "background.png"
desktop-color: "#141517"
terminal-font: "Unknown Regular 16"
terminal-left: "6%"
terminal-top: "12%"
terminal-width: "88%"
terminal-height: "76%"

# Titulo minimalista
+ label {
  top = 20%
  left = 0
  width = 100%
  height = 40
  align = "center"
  text = "REIMSBOX"
  color = "#f3f4f6"
}

+ label {
  top = 24%
  left = 0
  width = 100%
  height = 28
  align = "center"
  text = "Escolha o sistema operacional"
  color = "#8b919b"
}

# Menu de boot
+ boot_menu {
  left = 26%
  top = 34%
  width = 48%
  height = 40%
  item_color = "#a1a6b0"
  selected_item_color = "#86efac"
  item_height = 42
  item_padding = 14
  item_spacing = 8
  item_icon_space = 12
  selected_item_pixmap_style = "select_*.png"
  scrollbar = false
}

# Barra de contagem regressiva (ambar)
+ progress_bar {
  id = "__timeout__"
  left = 34%
  top = 80%
  width = 32%
  height = 6
  show_text = false
  bg_color = "#2a2c31"
  fg_color = "#f0a94c"
  border_color = "#2a2c31"
}

+ label {
  top = 84%
  left = 0
  width = 100%
  height = 26
  align = "center"
  text = "Enter: iniciar  |  Setas: navegar  |  E: editar"
  color = "#6f747d"
}
EOF

echo "==> [2/4] Copiando tema para ${THEME_DIR}..."
sudo mkdir -p "${THEME_DIR}"
sudo cp "${TMP_DIR}/background.png" "${TMP_DIR}/select_w.png" "${TMP_DIR}/select_c.png" "${TMP_DIR}/select_e.png" "${TMP_DIR}/progress_bg_c.png" "${TMP_DIR}/progress_hl_c.png" "${TMP_DIR}/theme.txt" "${THEME_DIR}/"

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
