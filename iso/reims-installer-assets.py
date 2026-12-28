#!/usr/bin/env python3
"""Gera assets PNG (stdlib pura, zero dependencias) para o menu GRUB da ISO
e o banner do instalador grafico GTK (debian-installer) do ReimsBox."""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path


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
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def inside_rounded_rect(x: int, y: int, x0: int, y0: int, x1: int, y1: int, r: int) -> bool:
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    if x0 + r <= x <= x1 - r or y0 + r <= y <= y1 - r:
        return True
    cx = x0 + r if x < x0 + r else x1 - r
    cy = y0 + r if y < y0 + r else y1 - r
    return (x - cx) ** 2 + (y - cy) ** 2 <= r ** 2


def bg_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    nx = x / max(1, w - 1)
    ny = y / max(1, h - 1)
    d_mint = math.hypot(nx - 0.16, ny - 0.85)
    d_amb = math.hypot(nx - 0.84, ny - 0.15)
    mint_g = max(0.0, 1.0 - d_mint / 0.65) ** 2.2
    amb_g = max(0.0, 1.0 - d_amb / 0.62) ** 2.2
    r = int(min(255, 18 + amb_g * 28 + mint_g * 6))
    g = int(min(255, 19 + amb_g * 19 + mint_g * 22))
    b = int(min(255, 22 + amb_g * 8 + mint_g * 14))
    return (r, g, b, 255)


def banner_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    # Linha fina menta -> ambar na base do banner
    if y >= h - 3:
        t = x / max(1, w - 1)
        r = int(134 + (240 - 134) * t)
        g = int(239 + (169 - 239) * t)
        b = int(172 + (76 - 172) * t)
        return (r, g, b, 255)

    # Logo cruz ReimsBox (#e9f59d) a esquerda
    if inside_rounded_rect(x, y, 42, 14, 54, 58, 3) or inside_rounded_rect(x, y, 26, 30, 70, 42, 3):
        return (233, 245, 157, 255)

    # Acentos geometricos sutis a direita
    if inside_rounded_rect(x, y, w - 98, 28, w - 62, 44, 8):
        return (134, 239, 172, 46)
    if inside_rounded_rect(x, y, w - 52, 28, w - 28, 44, 8):
        return (240, 169, 76, 62)

    nx = x / max(1, w - 1)
    glow = max(0.0, 1.0 - abs(nx - 0.06) / 0.35) ** 2.4
    r = int(min(255, 20 + glow * 16))
    g = int(min(255, 21 + glow * 20))
    b = int(min(255, 24 + glow * 8))
    return (r, g, b, 255)


def logo_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    # Icone 128x128 transparente com a cruz ReimsBox (#e9f59d) para Plymouth
    if inside_rounded_rect(x, y, 50, 18, 78, 110, 8) or inside_rounded_rect(x, y, 18, 50, 110, 78, 8):
        return (233, 245, 157, 255)
    return (0, 0, 0, 0)


def main() -> None:
    if len(sys.argv) < 2:
        sys.stderr.write("Uso: reims-installer-assets.py <dir_saida>\n")
        sys.exit(1)

    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)

    write_png(out / "background.png", 640, 360, bg_px)
    write_png(out / "select_w.png", 4, 36, lambda x, y, w, h: (134, 239, 172, 240))
    write_png(out / "select_c.png", 16, 36, lambda x, y, w, h: (255, 255, 255, 34 if y in (0, h - 1) else 22))
    write_png(out / "select_e.png", 1, 36, lambda x, y, w, h: (255, 255, 255, 34))
    write_png(out / "progress_bg_c.png", 8, 6, lambda x, y, w, h: (255, 255, 255, 28))
    write_png(out / "progress_hl_c.png", 8, 6, lambda x, y, w, h: (240, 169, 76, 255))
    write_png(out / "banner.png", 800, 75, banner_px)
    write_png(out / "logo.png", 128, 128, logo_px)
    write_png(out / "logo_sm.png", 56, 56, logo_px)

    (out / "theme.txt").write_text(
        """# ReimsBox ISO GRUB Theme — Grafite + Lima + Menta + Ambar

title-text: ""
desktop-image: "background.png"
desktop-color: "#141517"
terminal-font: "Unknown Regular 16"
terminal-left: "6%"
terminal-top: "12%"
terminal-width: "88%"
terminal-height: "76%"

+ image {
  top = 14%
  left = 50%-28
  width = 56
  height = 56
  file = "logo_sm.png"
}

+ label {
  top = 24%
  left = 0
  width = 100%
  height = 42
  align = "center"
  text = "REIMSBOX"
  color = "#f3f4f6"
}

+ label {
  top = 29%
  left = 0
  width = 100%
  height = 28
  align = "center"
  text = "Instalador Debian 13 + KVM + reims-vgpu"
  color = "#9499a4"
}

+ boot_menu {
  left = 24%
  top = 39%
  width = 52%
  height = 36%
  item_color = "#bcc1cb"
  selected_item_color = "#86efac"
  item_height = 44
  item_padding = 16
  item_spacing = 10
  item_icon_space = 12
  selected_item_pixmap_style = "select_*.png"
  scrollbar = false
}

+ progress_bar {
  id = "__timeout__"
  left = 34%
  top = 79%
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
  text = "Enter: instalar  |  Setas: navegar  |  R: modo grafico"
  color = "#9499a4"
}
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
