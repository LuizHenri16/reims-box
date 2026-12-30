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


def _in_diamond(x: float, y: float, cx: float, cy: float, rx: float, ry: float) -> bool:
    return (abs(x - cx) / rx + abs(y - cy) / ry) <= 1.0


def _sample_glass_cube(x: float, y: float, cx: float, cy: float, scale: float) -> tuple[int, int, int, int]:
    """Desenha as 3 camadas isometricas (Cubo de Vidro Tahoe) com composicao alpha."""
    rx = 34.0 * scale
    ry = 16.0 * scale
    # Camadas da base para o topo: (dy, rgb, alpha)
    layers = (
        (22.0 * scale, (48, 209, 88), 0.58),   # Linux / KVM base (verde -> azul suave)
        (4.0 * scale, (10, 132, 255), 0.80),   # Vulkan / Metal bridge
        (-20.0 * scale, (100, 210, 255), 1.0), # macOS display top
    )
    r, g, b, a = 0.0, 0.0, 0.0, 0.0
    for dy, (lr, lg, lb), la in layers:
        ly = cy + dy
        if _in_diamond(x, y, cx, ly, rx, ry):
            # Gradiente horizontal/vertical sutil para efeito vidro
            t = max(0.0, min(1.0, ((x - (cx - rx)) / (2.0 * rx)) * 0.65 + ((y - (ly - ry)) / (2.0 * ry)) * 0.35))
            if dy < 0:
                cr = 100.0 * (1.0 - t) + 10.0 * t
                cg = 210.0 * (1.0 - t) + 132.0 * t
                cb = 255.0
                # Reflexo especular superior
                if _in_diamond(x, y, cx, ly - 1.0 * scale, rx * 0.66, ry * 0.66):
                    cr = cr * 0.78 + 255.0 * 0.22
                    cg = cg * 0.78 + 255.0 * 0.22
                    cb = cb * 0.78 + 255.0 * 0.22
            elif dy < 10 * scale:
                cr = 48.0 * (1.0 - t) + 10.0 * t
                cg = 185.0 * (1.0 - t) + 132.0 * t
                cb = 240.0 * (1.0 - t) + 255.0 * t
            else:
                cr = float(lr) * (1.0 - t) + 10.0 * t
                cg = float(lg) * (1.0 - t) + 132.0 * t
                cb = float(lb) * (1.0 - t) + 255.0 * t
            out_a = la + a * (1.0 - la)
            if out_a > 0:
                r = (cr * la + r * a * (1.0 - la)) / out_a
                g = (cg * la + g * a * (1.0 - la)) / out_a
                b = (cb * la + b * a * (1.0 - la)) / out_a
                a = out_a
    return (int(round(r)), int(round(g)), int(round(b)), int(round(a * 255.0)))


def _blend_over(bg: tuple[int, int, int, int], fg: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    fa = fg[3] / 255.0
    if fa <= 0:
        return bg
    ba = bg[3] / 255.0
    oa = fa + ba * (1.0 - fa)
    if oa <= 0:
        return (0, 0, 0, 0)
    r = (fg[0] * fa + bg[0] * ba * (1.0 - fa)) / oa
    g = (fg[1] * fa + bg[1] * ba * (1.0 - fa)) / oa
    b = (fg[2] * fa + bg[2] * ba * (1.0 - fa)) / oa
    return (int(round(r)), int(round(g)), int(round(b)), int(round(oa * 255.0)))


def banner_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    # Linha fina azul -> menta na base do banner
    if y >= h - 3:
        t = x / max(1, w - 1)
        r = int(10 + (48 - 10) * t)
        g = int(132 + (209 - 132) * t)
        b = int(255 + (88 - 255) * t)
        return (r, g, b, 255)

    nx = x / max(1, w - 1)
    glow = max(0.0, 1.0 - abs(nx - 0.06) / 0.35) ** 2.4
    bg = (int(min(255, 14 + glow * 8)), int(min(255, 18 + glow * 22)), int(min(255, 28 + glow * 34)), 255)

    # Acentos geometricos sutis a direita
    if inside_rounded_rect(x, y, w - 98, 28, w - 62, 44, 8):
        bg = _blend_over(bg, (100, 210, 255, 48))
    if inside_rounded_rect(x, y, w - 52, 28, w - 28, 44, 8):
        bg = _blend_over(bg, (48, 209, 88, 60))

    # Logo Cubo de Vidro ReimsBox a esquerda
    cube = _sample_glass_cube(float(x), float(y), 48.0, 36.0, 0.72)
    if cube[3] > 0:
        return _blend_over(bg, cube)
    return bg


def logo_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    # Icone transparente com o Cubo de Vidro em Camadas (2x2 supersampling)
    scale = (min(w, h) / 100.0) * 1.18
    cx, cy = w / 2.0, h / 2.0
    sr = sg = sb = sa = 0.0
    for ox in (-0.25, 0.25):
        for oy in (-0.25, 0.25):
            r, g, b, a = _sample_glass_cube(x + ox, y + oy, cx, cy, scale)
            af = a / 255.0
            sr += r * af
            sg += g * af
            sb += b * af
            sa += af
    sa /= 4.0
    if sa <= 0:
        return (0, 0, 0, 0)
    return (int(round(sr / (4.0 * sa))), int(round(sg / (4.0 * sa))), int(round(sb / (4.0 * sa))), int(round(sa * 255.0)))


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
