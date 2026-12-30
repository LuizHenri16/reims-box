#!/usr/bin/env python3
"""Gera assets PNG (stdlib pura, zero dependencias) para o tema horizontal
rEFInd Boot Picker do ReimsBox (substitui o icone do Debian pelo ReimsBox
e gera icones harmonizados para Windows, Ubuntu e outras distros)."""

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


def in_rrect(x: int, y: int, x0: int, y0: int, x1: int, y1: int, r: int) -> bool:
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
    d_mint = math.hypot(nx - 0.18, ny - 0.82)
    d_amb = math.hypot(nx - 0.82, ny - 0.18)
    mint_g = max(0.0, 1.0 - d_mint / 0.65) ** 2.2
    amb_g = max(0.0, 1.0 - d_amb / 0.62) ** 2.2
    r = int(min(255, 18 + amb_g * 26 + mint_g * 6))
    g = int(min(255, 19 + amb_g * 18 + mint_g * 20))
    b = int(min(255, 22 + amb_g * 8 + mint_g * 13))
    return (r, g, b, 255)


def selection_px(x: int, y: int, w: int, h: int, pad: int = 2, r: int = 24, border: int = 3) -> tuple[int, int, int, int]:
    outer = in_rrect(x, y, pad, pad, w - 1 - pad, h - 1 - pad, r)
    if not outer:
        return (0, 0, 0, 0)
    inner = in_rrect(x, y, pad + border, pad + border, w - 1 - pad - border, h - 1 - pad - border, max(1, r - border))
    if not inner:
        # Borda suave menta (#86efac)
        return (134, 239, 172, 185)
    return (255, 255, 255, 14)


def icon_card_base(x: int, y: int, w: int, h: int, accent: tuple[int, int, int]) -> tuple[int, int, int, int] | None:
    if not in_rrect(x, y, 10, 10, w - 11, h - 11, 26):
        return (0, 0, 0, 0)
    if not in_rrect(x, y, 12, 12, w - 13, h - 13, 24):
        return (accent[0], accent[1], accent[2], 95)
    return None


def _in_diamond(x: float, y: float, cx: float, cy: float, rx: float, ry: float) -> bool:
    return (abs(x - cx) / rx + abs(y - cy) / ry) <= 1.0


def _sample_glass_cube(x: float, y: float, cx: float, cy: float, scale: float) -> tuple[int, int, int, int]:
    rx = 34.0 * scale
    ry = 16.0 * scale
    layers = (
        (22.0 * scale, (48, 209, 88), 0.58),
        (4.0 * scale, (10, 132, 255), 0.80),
        (-20.0 * scale, (100, 210, 255), 1.0),
    )
    r, g, b, a = 0.0, 0.0, 0.0, 0.0
    for dy, (lr, lg, lb), la in layers:
        ly = cy + dy
        if _in_diamond(x, y, cx, ly, rx, ry):
            t = max(0.0, min(1.0, ((x - (cx - rx)) / (2.0 * rx)) * 0.65 + ((y - (ly - ry)) / (2.0 * ry)) * 0.35))
            if dy < 0:
                cr = 100.0 * (1.0 - t) + 10.0 * t
                cg = 210.0 * (1.0 - t) + 132.0 * t
                cb = 255.0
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


def reimsbox_icon_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    base = icon_card_base(x, y, w, h, (100, 210, 255))
    if base is not None:
        return base
    bg = (16, 23, 36)
    cx, cy = w / 2.0, h / 2.0
    sr = sg = sb = sa = 0.0
    for ox in (-0.25, 0.25):
        for oy in (-0.25, 0.25):
            r, g, b, a = _sample_glass_cube(x + ox, y + oy, cx, cy, 0.96)
            af = a / 255.0
            sr += r * af
            sg += g * af
            sb += b * af
            sa += af
    sa /= 4.0
    if sa <= 0:
        return (bg[0], bg[1], bg[2], 255)
    fr = sr / (4.0 * sa)
    fg = sg / (4.0 * sa)
    fb = sb / (4.0 * sa)
    return (
        int(round(fr * sa + bg[0] * (1.0 - sa))),
        int(round(fg * sa + bg[1] * (1.0 - sa))),
        int(round(fb * sa + bg[2] * (1.0 - sa))),
        255,
    )


def windows_icon_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    base = icon_card_base(x, y, w, h, (96, 165, 250))
    if base is not None:
        return base
    # 4 quadrados minimalistas estilo Windows 11
    if (
        in_rrect(x, y, 34, 34, 61, 61, 4)
        or in_rrect(x, y, 67, 34, 94, 61, 4)
        or in_rrect(x, y, 34, 67, 61, 94, 4)
        or in_rrect(x, y, 67, 67, 94, 94, 4)
    ):
        return (96, 165, 250, 255)
    return (30, 31, 34, 255)


def ubuntu_icon_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    base = icon_card_base(x, y, w, h, (240, 169, 76))
    if base is not None:
        return base
    cx, cy = w / 2.0, h / 2.0
    d = math.hypot(x - cx, y - cy)
    # Anel limpo ambar/laranja + 3 pontos caracteristicos
    if 18 <= d <= 29:
        ang = math.atan2(y - cy, x - cx)
        # 3 cortes finos no anel
        cuts = (0.0, 2.094, -2.094)
        if all(abs(math.sin((ang - c) / 2.0)) > 0.085 for c in cuts):
            return (244, 132, 66, 255)
    for c in (0.0, 2.094, -2.094):
        px = cx + 31 * math.cos(c)
        py = cy + 31 * math.sin(c)
        if math.hypot(x - px, y - py) <= 8.5:
            return (244, 132, 66, 255)
    return (30, 31, 34, 255)


def linux_icon_px(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    base = icon_card_base(x, y, w, h, (161, 166, 176))
    if base is not None:
        return base
    # Icone minimalista de terminal / prompt ">_" para outras distros Linux
    cx, cy = x - 40, y - 48
    if (0 <= cx <= 20 and abs(cx - cy) <= 4 and cy <= 20) or (0 <= cx <= 20 and abs(cx - (32 - cy)) <= 4 and cy >= 14):
        return (243, 244, 246, 255)
    if in_rrect(x, y, 64, 74, 92, 82, 3):
        return (134, 239, 172, 255)
    return (30, 31, 34, 255)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Uso: generate-refind-assets.py <pasta_saida>")
    out = Path(sys.argv[1])
    icons = out / "icons"
    icons.mkdir(parents=True, exist_ok=True)

    write_png(out / "banner.png", 1920, 1080, bg_px)
    write_png(out / "selection_big.png", 144, 144, lambda x, y, w, h: selection_px(x, y, w, h, pad=2, r=30, border=3))
    write_png(out / "selection_small.png", 64, 64, lambda x, y, w, h: selection_px(x, y, w, h, pad=2, r=14, border=2))

    # ReimsBox substitui automaticamente o icone do Debian
    write_png(icons / "os_debian.png", 128, 128, reimsbox_icon_px)
    write_png(icons / "os_reimsbox.png", 128, 128, reimsbox_icon_px)
    # Windows (detectado automaticamente pelo rEFInd)
    write_png(icons / "os_win.png", 128, 128, windows_icon_px)
    write_png(icons / "os_win8.png", 128, 128, windows_icon_px)
    # Ubuntu e outras distros Linux
    write_png(icons / "os_ubuntu.png", 128, 128, ubuntu_icon_px)
    write_png(icons / "os_linux.png", 128, 128, linux_icon_px)
    print(f"Assets rEFInd gerados em: {out}")


if __name__ == "__main__":
    main()
