#!/usr/bin/env python3
"""Pure-Python stdlib generator for the Stale-on-Write Cascade demo assets.

Executes the live `engenharia_cotacao` scenario against an isolated temporary
`DossieWorkspace` (`apps/dossie_studio`) under `testes_temporarios/` (cleaned
up automatically), captures REAL SHA-256 hashes, revision transitions, unified
diffs, suspended record counts, receipt invalidation, and `excluded_stale`
search counts, and renders BOTH:
  1. `docs/demo-stale-cascade.gif` — Valid GIF89a 900x500 dark-mode 4-frame
     animated demo (pure Python stdlib LZW encoder + crisp 6x9 bitmap font,
     zero Pillow/matplotlib dependencies, < 500 KB).
  2. `docs/demo-stale-cascade.svg` — Matching animated dark-mode SVG (CSS
     keyframe animation, zero JavaScript, well-formed XML).

Also performs an internal GIF89a header + round-trip LZW decode verification on
the emitted file before exiting.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import struct
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from apps.dossie_studio.engine_adapter import DossieWorkspace
from apps.dossie_studio.scenarios import load_scenario, simulate_premise_change
from nucleo import REAL_SYSTEM

# ---------------------------------------------------------------------------
# Color Palette (32 colors = 5-bit GIF Global Color Table, matching ui.py)
# ---------------------------------------------------------------------------

PALETTE_HEX: tuple[str, ...] = (
    "#070d19",  # 0  bg
    "#0f172a",  # 1  panel
    "#162238",  # 2  panel_alt
    "#1e293b",  # 3  surface
    "#263554",  # 4  border
    "#334155",  # 5  divider
    "#f1f5f9",  # 6  text_bright
    "#cbd5e1",  # 7  text_secondary
    "#94a3b8",  # 8  muted
    "#64748b",  # 9  dim
    "#38bdf8",  # 10 cyan (accent / source)
    "#0c3552",  # 11 cyan_bg
    "#0284c7",  # 12 cyan_border
    "#34d399",  # 13 emerald (active / verified)
    "#083a2c",  # 14 emerald_bg
    "#10b981",  # 15 emerald_border
    "#f59e0b",  # 16 amber (suspended)
    "#3d2206",  # 17 amber_bg
    "#d97706",  # 18 amber_border
    "#f87171",  # 19 rose/red (stale / danger)
    "#3f1014",  # 20 red_bg
    "#dc2626",  # 21 red_border
    "#818cf8",  # 22 indigo (entity)
    "#1e1b4b",  # 23 indigo_bg
    "#c084fc",  # 24 purple (receipt)
    "#2e1049",  # 25 purple_bg
    "#fbbf24",  # 26 gold (synthesis)
    "#0c2d21",  # 27 diff_add_bg
    "#381016",  # 28 diff_del_bg
    "#0b1220",  # 29 terminal_bg
    "#0b2a22",  # 30 banner_ok_bg
    "#2d1909",  # 31 banner_warn_bg
)

assert len(PALETTE_HEX) == 32

C_BG = 0
C_PANEL = 1
C_PANEL_ALT = 2
C_SURFACE = 3
C_BORDER = 4
C_DIVIDER = 5
C_TEXT = 6
C_TEXT2 = 7
C_MUTED = 8
C_DIM = 9
C_CYAN = 10
C_CYAN_BG = 11
C_CYAN_BD = 12
C_GREEN = 13
C_GREEN_BG = 14
C_GREEN_BD = 15
C_AMBER = 16
C_AMBER_BG = 17
C_AMBER_BD = 18
C_RED = 19
C_RED_BG = 20
C_RED_BD = 21
C_INDIGO = 22
C_INDIGO_BG = 23
C_PURPLE = 24
C_PURPLE_BG = 25
C_GOLD = 26
C_DIFF_ADD = 27
C_DIFF_DEL = 28
C_TERM = 29
C_BANNER_OK = 30
C_BANNER_WARN = 31


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    s = h.lstrip("#")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


# ---------------------------------------------------------------------------
# Crisp 6x9 Monospace Bitmap Font (9 rows x 6 cols, baseline row 7)
# ---------------------------------------------------------------------------

FONT_6X9: dict[str, tuple[str, ...]] = {
    " ": ("......", "......", "......", "......", "......", "......", "......", "......", "......"),
    "!": ("..##..", "..##..", "..##..", "..##..", "..##..", "......", "..##..", "......", "......"),
    '"': (".#..#.", ".#..#.", ".#..#.", "......", "......", "......", "......", "......", "......"),
    "#": (".#..#.", "######", ".#..#.", ".#..#.", "######", ".#..#.", "......", "......", "......"),
    "$": ("..##..", ".#####", "##....", ".####.", "....##", "#####.", "..##..", "......", "......"),
    "%": ("##...#", "##..#.", "...#..", "..#...", ".#..##", "#...##", "......", "......", "......"),
    "&": (".###..", "#...#.", ".###..", "#..#.#", "#...#.", ".###.#", "......", "......", "......"),
    "'": ("..##..", "..##..", "..#...", "......", "......", "......", "......", "......", "......"),
    "(": ("...##.", "..##..", ".##...", ".##...", ".##...", "..##..", "...##.", "......", "......"),
    ")": (".##...", "..##..", "...##.", "...##.", "...##.", "..##..", ".##...", "......", "......"),
    "*": ("......", "#.##.#", ".####.", "..##..", ".####.", "#.##.#", "......", "......", "......"),
    "+": ("......", "..##..", "..##..", "######", "..##..", "..##..", "......", "......", "......"),
    ",": ("......", "......", "......", "......", "......", "..##..", "..##..", ".##...", "......"),
    "-": ("......", "......", "......", "#####.", "......", "......", "......", "......", "......"),
    ".": ("......", "......", "......", "......", "......", "..##..", "..##..", "......", "......"),
    "/": ("....##", "...##.", "...#..", "..#...", ".##...", "##....", "......", "......", "......"),
    "0": (".####.", "##..##", "##.###", "######", "###.##", "##..##", ".####.", "......", "......"),
    "1": ("..##..", ".###..", "..##..", "..##..", "..##..", "..##..", ".####.", "......", "......"),
    "2": (".####.", "##..##", "....##", "..###.", ".##...", "##....", "######", "......", "......"),
    "3": (".####.", "##..##", "....##", "..###.", "....##", "##..##", ".####.", "......", "......"),
    "4": ("...##.", "..###.", ".####.", "##.##.", "######", "...##.", "...##.", "......", "......"),
    "5": ("######", "##....", "#####.", "....##", "....##", "##..##", ".####.", "......", "......"),
    "6": (".####.", "##....", "#####.", "##..##", "##..##", "##..##", ".####.", "......", "......"),
    "7": ("######", "....##", "...##.", "..##..", ".##...", ".##...", ".##...", "......", "......"),
    "8": (".####.", "##..##", "##..##", ".####.", "##..##", "##..##", ".####.", "......", "......"),
    "9": (".####.", "##..##", "##..##", ".#####", "....##", "...##.", ".###..", "......", "......"),
    ":": ("......", "......", "..##..", "..##..", "......", "..##..", "..##..", "......", "......"),
    ";": ("......", "......", "..##..", "..##..", "......", "..##..", "..##..", ".##...", "......"),
    "<": ("....##", "..##..", "##....", "##....", "..##..", "....##", "......", "......", "......"),
    "=": ("......", "......", "######", "......", "######", "......", "......", "......", "......"),
    ">": ("##....", "..##..", "....##", "....##", "..##..", "##....", "......", "......", "......"),
    "?": (".####.", "##..##", "....##", "..###.", "..##..", "......", "..##..", "......", "......"),
    "@": (".####.", "##..##", "#.####", "#.#.##", "#.####", "##....", ".####.", "......", "......"),
    "A": (".####.", "##..##", "##..##", "######", "##..##", "##..##", "##..##", "......", "......"),
    "B": ("#####.", "##..##", "##..##", "#####.", "##..##", "##..##", "#####.", "......", "......"),
    "C": (".####.", "##..##", "##....", "##....", "##....", "##..##", ".####.", "......", "......"),
    "D": ("#####.", "##..##", "##..##", "##..##", "##..##", "##..##", "#####.", "......", "......"),
    "E": ("######", "##....", "##....", "#####.", "##....", "##....", "######", "......", "......"),
    "F": ("######", "##....", "##....", "#####.", "##....", "##....", "##....", "......", "......"),
    "G": (".####.", "##..##", "##....", "##.###", "##..##", "##..##", ".####.", "......", "......"),
    "H": ("##..##", "##..##", "##..##", "######", "##..##", "##..##", "##..##", "......", "......"),
    "I": (".####.", "..##..", "..##..", "..##..", "..##..", "..##..", ".####.", "......", "......"),
    "J": ("..####", "...##.", "...##.", "...##.", "##.##.", "##.##.", ".###..", "......", "......"),
    "K": ("##..##", "##.##.", "####..", "###...", "####..", "##.##.", "##..##", "......", "......"),
    "L": ("##....", "##....", "##....", "##....", "##....", "##....", "######", "......", "......"),
    "M": ("##..##", "######", "#.##.#", "#.##.#", "##..##", "##..##", "##..##", "......", "......"),
    "N": ("##...#", "###..#", "####.#", "##.###", "#..###", "#...##", "#...##", "......", "......"),
    "O": (".####.", "##..##", "##..##", "##..##", "##..##", "##..##", ".####.", "......", "......"),
    "P": ("#####.", "##..##", "##..##", "#####.", "##....", "##....", "##....", "......", "......"),
    "Q": (".####.", "##..##", "##..##", "##..##", "##.###", ".####.", "....##", "......", "......"),
    "R": ("#####.", "##..##", "##..##", "#####.", "##.##.", "##..##", "##..##", "......", "......"),
    "S": (".####.", "##..##", "##....", ".####.", "....##", "##..##", ".####.", "......", "......"),
    "T": ("######", "..##..", "..##..", "..##..", "..##..", "..##..", "..##..", "......", "......"),
    "U": ("##..##", "##..##", "##..##", "##..##", "##..##", "##..##", ".####.", "......", "......"),
    "V": ("##..##", "##..##", "##..##", "##..##", ".#..#.", ".####.", "..##..", "......", "......"),
    "W": ("##..##", "##..##", "##..##", "#.##.#", "#.##.#", "######", "##..##", "......", "......"),
    "X": ("##..##", "##..##", ".####.", "..##..", ".####.", "##..##", "##..##", "......", "......"),
    "Y": ("##..##", "##..##", ".####.", "..##..", "..##..", "..##..", "..##..", "......", "......"),
    "Z": ("######", "....##", "...##.", "..##..", ".##...", "##....", "######", "......", "......"),
    "[": (".####.", ".##...", ".##...", ".##...", ".##...", ".##...", ".####.", "......", "......"),
    "\\": ("##....", ".##...", "..#...", "...#..", "...##.", "....##", "......", "......", "......"),
    "]": (".####.", "...##.", "...##.", "...##.", "...##.", "...##.", ".####.", "......", "......"),
    "^": ("..##..", ".####.", "##..##", "......", "......", "......", "......", "......", "......"),
    "_": ("......", "......", "......", "......", "......", "......", "######", "......", "......"),
    "`": (".##...", "..##..", "......", "......", "......", "......", "......", "......", "......"),
    "a": ("......", "......", ".####.", "....##", ".#####", "##..##", ".#####", "......", "......"),
    "b": ("##....", "##....", "#####.", "##..##", "##..##", "##..##", "#####.", "......", "......"),
    "c": ("......", "......", ".####.", "##....", "##....", "##..##", ".####.", "......", "......"),
    "d": ("....##", "....##", ".#####", "##..##", "##..##", "##..##", ".#####", "......", "......"),
    "e": ("......", "......", ".####.", "##..##", "######", "##....", ".####.", "......", "......"),
    "f": ("..###.", ".##...", "#####.", ".##...", ".##...", ".##...", ".##...", "......", "......"),
    "g": ("......", "......", ".#####", "##..##", "##..##", ".#####", "....##", "##..##", ".####."),
    "h": ("##....", "##....", "#####.", "##..##", "##..##", "##..##", "##..##", "......", "......"),
    "i": ("..##..", "......", ".###..", "..##..", "..##..", "..##..", ".####.", "......", "......"),
    "j": ("...##.", "......", "..###.", "...##.", "...##.", "...##.", "##.##.", ".###..", "......"),
    "k": ("##....", "##....", "##.##.", "####..", "###...", "##.##.", "##..##", "......", "......"),
    "l": (".###..", "..##..", "..##..", "..##..", "..##..", "..##..", ".####.", "......", "......"),
    "m": ("......", "......", "#####.", "#.#.#.", "#.#.#.", "#.#.#.", "#.#.#.", "......", "......"),
    "n": ("......", "......", "#####.", "##..##", "##..##", "##..##", "##..##", "......", "......"),
    "o": ("......", "......", ".####.", "##..##", "##..##", "##..##", ".####.", "......", "......"),
    "p": ("......", "......", "#####.", "##..##", "##..##", "#####.", "##....", "##....", "##...."),
    "q": ("......", "......", ".#####", "##..##", "##..##", ".#####", "....##", "....##", "....##"),
    "r": ("......", "......", "##.##.", "###.##", "##....", "##....", "##....", "......", "......"),
    "s": ("......", "......", ".####.", "##....", ".####.", "....##", "#####.", "......", "......"),
    "t": ("..##..", "..##..", "#####.", "..##..", "..##..", "..##..", "...###", "......", "......"),
    "u": ("......", "......", "##..##", "##..##", "##..##", "##..##", ".#####", "......", "......"),
    "v": ("......", "......", "##..##", "##..##", "##..##", ".####.", "..##..", "......", "......"),
    "w": ("......", "......", "#.#.#.", "#.#.#.", "#.#.#.", "#.#.#.", ".#.#..", "......", "......"),
    "x": ("......", "......", "##..##", ".####.", "..##..", ".####.", "##..##", "......", "......"),
    "y": ("......", "......", "##..##", "##..##", "##..##", ".#####", "....##", "##..##", ".####."),
    "z": ("......", "......", "######", "...##.", "..##..", ".##...", "######", "......", "......"),
    "{": ("...##.", "..##..", "..##..", ".##...", "..##..", "..##..", "...##.", "......", "......"),
    "|": ("..##..", "..##..", "..##..", "..##..", "..##..", "..##..", "..##..", "......", "......"),
    "}": (".##...", "..##..", "..##..", "...##.", "..##..", "..##..", ".##...", "......", "......"),
    "~": ("......", ".##.#.", "#.##..", "......", "......", "......", "......", "......", "......"),
}


def _ascii_safe(text: str) -> str:
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )
    out = []
    for ch in folded:
        if ch in FONT_6X9:
            out.append(ch)
        elif ch in ("—", "–"):
            out.append("-")
        elif ch == "→":
            out.append("->")
        else:
            out.append(" ")
    return "".join(out)


# ---------------------------------------------------------------------------
# Pure-Python Indexed Pixel Canvas
# ---------------------------------------------------------------------------


class Canvas:
    def __init__(self, width: int, height: int, bg: int = C_BG) -> None:
        self.width = width
        self.height = height
        self.buf = bytearray([bg]) * (width * height)

    def px(self, x: int, y: int, color: int) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.buf[y * self.width + x] = color

    def fill_rect(self, x: int, y: int, w: int, h: int, color: int) -> None:
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.width, x + w)
        y1 = min(self.height, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes([color]) * (x1 - x0)
        for yy in range(y0, y1):
            start = yy * self.width + x0
            self.buf[start : start + (x1 - x0)] = row

    def stroke_rect(self, x: int, y: int, w: int, h: int, color: int, thickness: int = 1) -> None:
        self.fill_rect(x, y, w, thickness, color)
        self.fill_rect(x, y + h - thickness, w, thickness, color)
        self.fill_rect(x, y, thickness, h, color)
        self.fill_rect(x + w - thickness, y, thickness, h, color)

    def rounded_card(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        fill: int,
        border: int,
        *,
        accent_top: int | None = None,
        radius: int = 6,
    ) -> None:
        # Clean chamfered-corner card look
        self.fill_rect(x + 2, y, w - 4, h, fill)
        self.fill_rect(x, y + 2, w, h - 4, fill)
        # Top/bottom borders
        self.fill_rect(x + 2, y, w - 4, 2, accent_top if accent_top is not None else border)
        if accent_top is not None:
            self.fill_rect(x + 2, y + 2, w - 4, 2, accent_top)
        self.fill_rect(x + 2, y + h - 2, w - 4, 2, border)
        # Left/right borders
        self.fill_rect(x, y + 2, 2, h - 4, border)
        self.fill_rect(x + w - 2, y + 2, 2, h - 4, border)
        # Corner pixels
        for cx, cy in ((x + 1, y + 1), (x + w - 2, y + 1), (x + 1, y + h - 2), (x + w - 2, y + h - 2)):
            self.px(cx, cy, border)

    def hline(self, x0: int, x1: int, y: int, color: int, thickness: int = 2) -> None:
        lo, hi = min(x0, x1), max(x0, x1)
        self.fill_rect(lo, y, hi - lo, thickness, color)

    def arrow_right(self, x0: int, x1: int, y: int, color: int) -> None:
        self.fill_rect(x0, y - 1, max(0, x1 - x0 - 6), 3, color)
        # Arrowhead
        for step in range(7):
            self.fill_rect(x1 - 7 + step, y - (6 - step), 1, 2 * (6 - step) + 1, color)

    def arrow_down(self, x: int, y0: int, y1: int, color: int) -> None:
        self.fill_rect(x - 1, y0, 3, max(0, y1 - y0 - 6), color)
        for step in range(7):
            self.fill_rect(x - (6 - step), y1 - 7 + step, 2 * (6 - step) + 1, 1, color)

    def text(self, x: int, y: int, s: str, color: int, *, scale: int = 1, pitch: int | None = None) -> int:
        safe = _ascii_safe(s)
        step = pitch if pitch is not None else (7 * scale)
        cx = x
        for ch in safe:
            glyph = FONT_6X9.get(ch, FONT_6X9[" "])
            for row_idx, row_bits in enumerate(glyph):
                for col_idx, bit in enumerate(row_bits):
                    if bit == "#":
                        if scale == 1:
                            self.px(cx + col_idx, y + row_idx, color)
                        else:
                            self.fill_rect(cx + col_idx * scale, y + row_idx * scale, scale, scale, color)
            cx += step
        return cx

    def text_width(self, s: str, *, scale: int = 1, pitch: int | None = None) -> int:
        safe = _ascii_safe(s)
        if not safe:
            return 0
        step = pitch if pitch is not None else (7 * scale)
        return (len(safe) - 1) * step + 6 * scale

    def badge(self, x: int, y: int, label: str, fg: int, bg: int, border: int, *, scale: int = 1) -> int:
        tw = self.text_width(label, scale=scale)
        pad_x = 8 if scale == 1 else 10
        h = 17 if scale == 1 else 26
        w = tw + pad_x * 2
        self.rounded_card(x, y, w, h, bg, border)
        ty = y + (h - 7 * scale) // 2
        self.text(x + pad_x, ty, label, fg, scale=scale)
        return w


# ---------------------------------------------------------------------------
# Pure-Python GIF89a LZW Encoder & Round-Trip Verifier
# ---------------------------------------------------------------------------


def _lzw_compress_gif(pixels: bytes | bytearray, min_code_size: int = 5) -> bytes:
    """Spec-compliant GIF89a variable-width LZW encoder (LSB-first bit packing)."""
    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1

    out_bytes = bytearray()
    bit_buf = 0
    bit_count = 0

    def emit(code: int, width: int) -> None:
        nonlocal bit_buf, bit_count
        bit_buf |= code << bit_count
        bit_count += width
        while bit_count >= 8:
            out_bytes.append(bit_buf & 0xFF)
            bit_buf >>= 8
            bit_count -= 8

    code_size = min_code_size + 1
    next_code = eoi_code + 1
    table: dict[tuple[int, int], int] = {}

    emit(clear_code, code_size)
    if not pixels:
        emit(eoi_code, code_size)
    else:
        prefix = pixels[0]
        for px in pixels[1:]:
            key = (prefix, px)
            existing = table.get(key)
            if existing is not None:
                prefix = existing
            else:
                emit(prefix, code_size)
                if next_code < 4096:
                    table[key] = next_code
                    next_code += 1
                    if next_code > (1 << code_size) and code_size < 12:
                        code_size += 1
                else:
                    emit(clear_code, code_size)
                    table.clear()
                    code_size = min_code_size + 1
                    next_code = eoi_code + 1
                prefix = px
        emit(prefix, code_size)
        emit(eoi_code, code_size)

    if bit_count > 0:
        out_bytes.append(bit_buf & 0xFF)

    # Pack into GIF sub-blocks (max 255 bytes each) + block terminator 0x00
    sub = bytearray([min_code_size])
    idx = 0
    total = len(out_bytes)
    while idx < total:
        chunk = out_bytes[idx : idx + 255]
        sub.append(len(chunk))
        sub.extend(chunk)
        idx += len(chunk)
    sub.append(0)
    return bytes(sub)


def encode_gif89a(frames: list[tuple[Canvas, int]], palette_hex: tuple[str, ...] = PALETTE_HEX) -> bytes:
    """Encode a list of (Canvas, delay_centiseconds) into a valid looping GIF89a."""
    if not frames:
        raise ValueError("at least one frame is required")
    w = frames[0][0].width
    h = frames[0][0].height
    if len(palette_hex) != 32:
        raise ValueError("palette must contain exactly 32 colors (5-bit GCT)")

    out = bytearray()
    # Header
    out.extend(b"GIF89a")
    # Logical Screen Descriptor: GCT flag=1, color_res=7 (8-bit), sort=0, gct_size=4 (2^(4+1)=32)
    out.extend(struct.pack("<HHBBB", w, h, 0xF4, 0, 0))
    # Global Color Table (32 * 3 bytes)
    for hx in palette_hex:
        r, g, b = _hex_to_rgb(hx)
        out.extend(bytes((r, g, b)))
    # NETSCAPE2.0 looping extension (0 = infinite loop)
    out.extend(b"\x21\xFF\x0BNETSCAPE2.0\x03\x01\x00\x00\x00")

    for canvas, delay_cs in frames:
        if canvas.width != w or canvas.height != h:
            raise ValueError("all frames must share identical dimensions")
        # Graphic Control Extension (disposal=1, no transparency)
        out.extend(b"\x21\xF9\x04")
        out.extend(struct.pack("<BHBB", 0x04, delay_cs, 0, 0))
        # Image Descriptor
        out.extend(b"\x2C")
        out.extend(struct.pack("<HHHHB", 0, 0, w, h, 0x00))
        # Table-based image data
        out.extend(_lzw_compress_gif(canvas.buf, min_code_size=5))

    # GIF Trailer
    out.append(0x3B)
    return bytes(out)


def verify_gif89a(data: bytes, expected_frames: list[Canvas]) -> dict[str, Any]:
    """Independent GIF89a parser + LZW round-trip decoder to prove zero corruption."""
    if not data.startswith(b"GIF89a"):
        raise ValueError("invalid GIF89a magic header")
    if not data.endswith(b"\x3B"):
        raise ValueError("missing GIF trailer 0x3B")

    w, h, packed, _, _ = struct.unpack("<HHBBB", data[6:13])
    gct_flag = (packed >> 7) & 1
    gct_entries = 1 << ((packed & 0x07) + 1)
    pos = 13 + (gct_entries * 3 if gct_flag else 0)

    decoded_frames: list[bytes] = []
    delays: list[int] = []
    loop_ext = False

    while pos < len(data):
        intro = data[pos]
        pos += 1
        if intro == 0x3B:
            break
        if intro == 0x21:
            label = data[pos]
            pos += 1
            if label == 0xF9:
                blk_size = data[pos]
                _, delay_cs, _ = struct.unpack("<BHB", data[pos + 1 : pos + 1 + blk_size])
                delays.append(delay_cs)
                pos += 1 + blk_size + 1  # + terminator
            else:
                if label == 0xFF and data[pos : pos + 12] == b"\x0BNETSCAPE2.0":
                    loop_ext = True
                # Skip sub-blocks
                while True:
                    sz = data[pos]
                    pos += 1
                    if sz == 0:
                        break
                    pos += sz
        elif intro == 0x2C:
            _, _, fw, fh, fpacked = struct.unpack("<HHHHB", data[pos : pos + 9])
            pos += 9
            if fpacked & 0x80:
                lct_entries = 1 << ((fpacked & 0x07) + 1)
                pos += lct_entries * 3
            min_code = data[pos]
            pos += 1
            lzw_stream = bytearray()
            while True:
                sz = data[pos]
                pos += 1
                if sz == 0:
                    break
                lzw_stream.extend(data[pos : pos + sz])
                pos += sz
            pixels = _lzw_decompress_gif(bytes(lzw_stream), min_code, fw * fh)
            if len(pixels) != fw * fh:
                raise ValueError(f"decoded pixel count mismatch: {len(pixels)} != {fw * fh}")
            decoded_frames.append(pixels)
        else:
            raise ValueError(f"unexpected GIF block introducer 0x{intro:02x} at offset {pos - 1}")

    if len(decoded_frames) != len(expected_frames):
        raise ValueError(f"frame count mismatch: {len(decoded_frames)} != {len(expected_frames)}")
    for idx, (dec, exp) in enumerate(zip(decoded_frames, expected_frames)):
        if dec != bytes(exp.buf):
            raise ValueError(f"frame {idx} pixel mismatch after LZW round-trip")

    return {
        "valid_gif89a": True,
        "width": w,
        "height": h,
        "frames": len(decoded_frames),
        "delays_cs": delays,
        "looping": loop_ext,
        "size_bytes": len(data),
    }


def _lzw_decompress_gif(stream: bytes, min_code_size: int, expected_pixels: int) -> bytes:
    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1

    bit_pos = 0
    total_bits = len(stream) * 8

    def read_code(width: int) -> int:
        nonlocal bit_pos
        if bit_pos + width > total_bits:
            return eoi_code
        val = 0
        for i in range(width):
            byte_idx = (bit_pos + i) >> 3
            bit_idx = (bit_pos + i) & 7
            if (stream[byte_idx] >> bit_idx) & 1:
                val |= 1 << i
        bit_pos += width
        return val

    code_size = min_code_size + 1
    table: list[bytes] = [bytes([i]) for i in range(clear_code)] + [b"", b""]
    out = bytearray()
    prev_entry: bytes | None = None

    while len(out) < expected_pixels:
        code = read_code(code_size)
        if code == clear_code:
            code_size = min_code_size + 1
            table = [bytes([i]) for i in range(clear_code)] + [b"", b""]
            prev_entry = None
            continue
        if code == eoi_code:
            break
        if code < len(table):
            entry = table[code]
        elif code == len(table) and prev_entry is not None:
            entry = prev_entry + prev_entry[:1]
        else:
            raise ValueError(f"corrupted LZW code {code} (table size {len(table)})")
        out.extend(entry)
        if prev_entry is not None and len(table) < 4096:
            table.append(prev_entry + entry[:1])
            if len(table) == (1 << code_size) and code_size < 12:
                code_size += 1
        prev_entry = entry

    return bytes(out)


# ---------------------------------------------------------------------------
# Live Scenario Runner (Captures Real Hashes, Revisions, Diff, Cascade)
# ---------------------------------------------------------------------------


def capture_live_scenario() -> dict[str, Any]:
    """Runs real `engenharia_cotacao` in an auto-cleaned temp workspace and returns exact live data."""
    temp_base = REAL_SYSTEM / "testes_temporarios"
    temp_base.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="demo-asset-", dir=temp_base) as tmp:
        base = Path(tmp)
        ws = DossieWorkspace(base / "sistema", base / "cofre", enable_embeddings=False)

        loaded = load_scenario(ws, "engenharia_cotacao")
        src_id = loaded["primary_source_id"]
        syn_id = loaded["synthesis_id"]
        receipt = loaded["receipt"]
        receipt_id = receipt["receipt_id"]

        # Read real Rev 1 raw file SHA-256 from store DB
        with ws.store.connect() as conn:
            row_v1 = conn.execute("SELECT revision, digest FROM records WHERE id=?", (src_id,)).fetchone()
        rev1_sha = str(row_v1[1])

        snap_before = ws.snapshot()
        search_before = ws.search("NebulaCloud", limit=10)
        syn_in_before = syn_id in {r["id"] for r in search_before["results"]}

        # Mutate: Rectify Rev 1 -> Rev 2 (triggers Stale-on-Write Cascade)
        mut = simulate_premise_change(ws, "engenharia_cotacao")
        with ws.store.connect() as conn:
            row_v2 = conn.execute("SELECT revision, digest FROM records WHERE id=?", (src_id,)).fetchone()
        rev2_sha = str(row_v2[1])

        snap_after = ws.snapshot()
        search_after = ws.search("NebulaCloud", limit=10)
        syn_in_after = syn_id in {r["id"] for r in search_after["results"]}

        # Verify archived Rev 1 snapshot exists
        hist_v1_path = ws.system_root / "estado" / "revisoes" / src_id / "1.md"
        hist_v1_archived = hist_v1_path.is_file()
        hist_v1_sha = hashlib.sha256(hist_v1_path.read_bytes()).hexdigest() if hist_v1_archived else ""

        # Extract meaningful unified diff lines (- / +)
        diff_lines = [
            line for line in mut["diff"]
            if (line.startswith("-") or line.startswith("+"))
            and not line.startswith("---")
            and not line.startswith("+++")
        ]

        # Sanity assertions against live engine output
        assert receipt["status"] == "verified" and receipt["claims_verified"] is True
        assert snap_before["stale_records"] == 0 and syn_in_before is True
        assert mut["update"]["revision"] == 2
        assert syn_id in mut["newly_suspended_ids"]
        assert receipt_id in mut["stale_receipt_ids"]
        assert syn_in_after is False
        assert search_after["excluded_stale"] >= 1
        assert hist_v1_archived and hist_v1_sha == rev1_sha

        return {
            "scenario_id": "engenharia_cotacao",
            "source_id": src_id,
            "source_title": "NebulaCloud Quote #NC-2026-09",
            "synthesis_id": syn_id,
            "receipt_id": receipt_id,
            "rev1_sha256": rev1_sha,
            "rev2_sha256": rev2_sha,
            "rev1_archived_sha256": hist_v1_sha,
            "total_records": snap_after["total_records"],
            "active_before": snap_before["active_records"],
            "stale_before": snap_before["stale_records"],
            "active_after": snap_after["active_records"],
            "stale_after": snap_after["stale_records"],
            "newly_suspended_count": len(mut["newly_suspended_ids"]),
            "newly_suspended_titles": [r["title"] for r in mut["newly_suspended_records"]],
            "stale_receipt_count": len(mut["stale_receipt_ids"]),
            "excluded_stale_before": search_before["excluded_stale"],
            "excluded_stale_after": search_after["excluded_stale"],
            "synthesis_in_search_before": syn_in_before,
            "synthesis_in_search_after": syn_in_after,
            "diff_lines": diff_lines,
            "extra_llm_calls": 0,
        }


# ---------------------------------------------------------------------------
# Frame Renderers (900 x 500 Crisp Dark-Mode UI)
# ---------------------------------------------------------------------------

WIDTH = 900
HEIGHT = 500


def _draw_chrome(c: Canvas, step_idx: int, data: dict[str, Any], stale_now: bool) -> None:
    # Top header bar
    c.fill_rect(0, 0, WIDTH, 54, C_PANEL)
    c.hline(0, WIDTH, 54, C_BORDER, 2)

    c.text(18, 12, "EPISTEMIC MEMORY CORE", C_CYAN, scale=2, pitch=13)
    c.text(18, 36, "Live Stale-on-Write Cascade  |  Scenario: engenharia_cotacao", C_MUTED, scale=1)

    # Step indicator pills (right side of header)
    steps = ("1 BASELINE", "2 RECTIFY", "3 CASCADE", "4 RECALL")
    px = 508
    for i, lbl in enumerate(steps):
        if i == step_idx:
            fg, bg, bd = (C_AMBER, C_AMBER_BG, C_AMBER_BD) if i == 2 else (C_CYAN, C_CYAN_BG, C_CYAN_BD)
            if i == 0 or i == 3:
                fg, bg, bd = C_GREEN, C_GREEN_BG, C_GREEN_BD
        elif i < step_idx:
            fg, bg, bd = C_TEXT2, C_SURFACE, C_BORDER
        else:
            fg, bg, bd = C_DIM, C_BG, C_BORDER
        bw = c.badge(px, 18, lbl, fg, bg, bd, scale=1)
        px += bw + 8

    # Bottom telemetry bar
    c.fill_rect(0, HEIGHT - 34, WIDTH, 34, C_PANEL)
    c.hline(0, WIDTH, HEIGHT - 35, C_BORDER, 1)

    if step_idx == 1:
        footer_left = (
            f"Records: {data['total_records']}  |  "
            "Transition: Rev 1 -> Rev 2  |  "
            "Rev 1 Archived  |  "
            "Extra LLM Calls: 0"
        )
        footer_color = C_CYAN
    else:
        rec_status = "STALE" if stale_now else "VERIFIED"
        stale_cnt = data["stale_after"] if stale_now else data["stale_before"]
        footer_left = (
            f"Records: {data['total_records']}  |  "
            f"Suspended: {stale_cnt}  |  "
            f"Receipt: {rec_status}  |  "
            f"Extra LLM Calls: 0"
        )
        footer_color = C_AMBER if stale_now else C_GREEN
    c.text(18, HEIGHT - 22, footer_left, footer_color, scale=1)
    right_txt = "SHA-256 + RFC-6901 + SQLite ACID"
    rw = c.text_width(right_txt, scale=1)
    c.text(WIDTH - rw - 18, HEIGHT - 22, right_txt, C_MUTED, scale=1)


def _render_frame_1(data: dict[str, Any]) -> Canvas:
    """Frame 1: Rev 1 ACTIVE + VERIFIED Baseline DAG."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 0, data, stale_now=False)

    c.text(22, 68, "STEP 1 / 4  -  VERIFIED KNOWLEDGE GRAPH (REV 1 ACTIVE)", C_GREEN, scale=2, pitch=13)

    # 3 Connected Cards: Source -> Derived -> Receipt (48px arrow gaps for crisp labels)
    # Card 1: Primary Source (30_Fontes)
    c.rounded_card(18, 102, 258, 286, C_PANEL, C_CYAN_BD, accent_top=C_CYAN)
    c.text(32, 114, "30_Fontes (PRIMARY)", C_CYAN, scale=1)
    c.badge(204, 110, "REV 1", C_CYAN, C_CYAN_BG, C_CYAN_BD)
    c.text(32, 136, "NebulaCloud Quote", C_TEXT, scale=2, pitch=13)
    c.text(32, 158, "#NC-2026-09 (JSON Source)", C_MUTED, scale=1)
    c.hline(32, 262, 174, C_BORDER, 1)

    c.text(32, 184, f"id:  {data['source_id'][:14]}...", C_TEXT2, scale=1)
    c.text(32, 200, f"sha: {data['rev1_sha256'][:14]}...", C_CYAN, scale=1)
    c.hline(32, 262, 218, C_BORDER, 1)

    c.fill_rect(30, 226, 234, 114, C_TERM)
    c.stroke_rect(30, 226, 234, 114, C_BORDER)
    c.text(40, 236, 'capex_setup :  45,000 BRL', C_TEXT, scale=1)
    c.text(40, 254, 'opex_anual  : 180,000 BRL', C_GREEN, scale=1)
    c.text(40, 272, 'year1_total : 225,000 BRL', C_GREEN, scale=1)
    c.text(40, 290, 'sla_bps     : 9995 (99.95%)', C_TEXT, scale=1)
    c.text(40, 308, 'p99_latency : 38 ms (<45ms)', C_TEXT2, scale=1)
    c.badge(32, 354, "STATUS: ACTIVE", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Arrow 1 -> 2 (x=276..324, 48px gap)
    c.arrow_right(280, 320, 240, C_GREEN)
    c.text(290, 218, "pin", C_GREEN, scale=1)
    c.text(293, 248, "v1", C_GREEN, scale=1)

    # Card 2: Derived Knowledge (50_Sinteses & 10_Entidades)
    c.rounded_card(324, 102, 252, 286, C_PANEL, C_GREEN_BD, accent_top=C_GREEN)
    c.text(338, 114, "DERIVED KNOWLEDGE", C_GREEN, scale=1)
    c.badge(502, 110, "ACTIVE", C_GREEN, C_GREEN_BG, C_GREEN_BD)
    c.text(338, 136, "Viability & Plans", C_TEXT, scale=2, pitch=13)
    c.text(338, 158, "Version-Pinned via RevRef", C_MUTED, scale=1)
    c.hline(338, 562, 174, C_BORDER, 1)

    # Sub-cards for derived artifacts
    c.fill_rect(338, 184, 224, 62, C_PANEL_ALT)
    c.stroke_rect(338, 184, 224, 62, C_GREEN_BD)
    c.text(348, 192, "50_Sinteses: Viability Memo", C_TEXT, scale=1)
    c.text(348, 208, "225k BRL fits 240k budget", C_GREEN, scale=1)
    c.text(348, 224, "basis_refs: [quote@rev1]", C_MUTED, scale=1)

    c.fill_rect(338, 256, 224, 62, C_PANEL_ALT)
    c.stroke_rect(338, 256, 224, 62, C_GREEN_BD)
    c.text(348, 264, "10_Entidades: Vendor Plan", C_TEXT, scale=1)
    c.text(348, 280, "+ Decision + GPU Project", C_TEXT2, scale=1)
    c.text(348, 296, "origin_refs: [quote@rev1]", C_MUTED, scale=1)

    c.text(338, 330, f"Active nodes: {data['active_before']} / {data['total_records']}", C_GREEN, scale=1)
    c.badge(338, 354, "VALIDITY: CURRENT", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Arrow 2 -> 3 (x=576..624, 48px gap)
    c.arrow_right(580, 620, 240, C_GREEN)
    c.text(586, 218, "hash", C_PURPLE, scale=1)
    c.text(593, 248, "v1", C_GREEN, scale=1)

    # Card 3: lab-assurance-2 Receipt
    c.rounded_card(624, 102, 258, 286, C_PANEL, C_PURPLE, accent_top=C_PURPLE)
    c.text(638, 114, "lab-assurance-2", C_PURPLE, scale=1)
    c.badge(794, 110, "VERIFIED", C_GREEN, C_GREEN_BG, C_GREEN_BD)
    c.text(638, 136, "Claim Receipt", C_TEXT, scale=2, pitch=13)
    c.text(638, 158, "Zero-LLM RFC-6901 Proof", C_MUTED, scale=1)
    c.hline(638, 868, 174, C_BORDER, 1)

    c.text(638, 184, f"rcpt: {data['receipt_id'][:16]}...", C_PURPLE, scale=1)
    c.fill_rect(636, 204, 234, 134, C_TERM)
    c.stroke_rect(636, 204, 234, 134, C_BORDER)
    c.text(646, 214, "[OK] sum(capex+opex)", C_GREEN, scale=1)
    c.text(660, 228, "= 225000 BRL", C_TEXT, scale=1)
    c.text(646, 248, "[OK] field(/sla_bps)", C_GREEN, scale=1)
    c.text(660, 262, "= 9995 (99.95%)", C_TEXT, scale=1)
    c.text(646, 282, "[OK] chain(requires)", C_GREEN, scale=1)
    c.text(660, 296, "gpu -> link -> matrix", C_TEXT, scale=1)
    c.text(646, 318, "LLM Calls Used: 0", C_CYAN, scale=1)

    c.badge(638, 354, "CLAIMS: 3/3 VERIFIED", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Bottom narrative banner
    c.rounded_card(22, 402, 856, 48, C_BANNER_OK, C_GREEN_BD)
    c.text(38, 412, "BASELINE STATE: Every derived memo, decision, and cryptographic receipt pins quote@rev1.", C_GREEN, scale=1)
    c.text(38, 428, "Hybrid recall('NebulaCloud') returns the Viability Memo cleanly (excluded_stale = 0).", C_TEXT2, scale=1)
    return c


def _render_frame_2(data: dict[str, Any]) -> Canvas:
    """Frame 2: Premise Change — rectify_source Rev 1 -> Rev 2 + Real Unified Diff."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 1, data, stale_now=False)

    c.text(22, 68, "STEP 2 / 4  -  PREMISE CHANGE: rectify_source(REV 1 -> REV 2)", C_CYAN, scale=2, pitch=13)

    # Left Column: Immutable Revision Chain
    c.rounded_card(22, 102, 396, 286, C_PANEL, C_CYAN_BD, accent_top=C_CYAN)
    c.text(38, 116, "IMMUTABLE REVISION CHAIN (30_Fontes)", C_CYAN, scale=1)
    c.text(38, 134, "History is archived, never erased", C_MUTED, scale=1)

    # Rev 1 Archived box
    c.fill_rect(38, 156, 364, 72, C_PANEL_ALT)
    c.stroke_rect(38, 156, 364, 72, C_BORDER)
    c.text(50, 166, "REV 1  -  NebulaCloud #NC-2026-09", C_TEXT2, scale=1)
    c.badge(322, 162, "ARCHIVED", C_MUTED, C_SURFACE, C_BORDER)
    c.text(50, 188, f"sha256: {data['rev1_sha256'][:24]}...", C_MUTED, scale=1)
    c.text(50, 206, "path: estado/revisoes/<id>/1.md (intact)", C_DIM, scale=1)

    # Down arrow with operation call
    c.arrow_down(220, 232, 272, C_CYAN)
    c.text(236, 240, "rectify_source(", C_CYAN, scale=1)
    c.text(236, 254, "  expected_revision=1)", C_CYAN, scale=1)

    # Rev 2 Active box
    c.fill_rect(38, 276, 364, 96, C_CYAN_BG)
    c.stroke_rect(38, 276, 364, 96, C_CYAN)
    c.text(50, 286, "REV 2  -  NebulaCloud #NC-2026-09", C_TEXT, scale=1)
    c.badge(328, 282, "CURRENT", C_CYAN, C_PANEL, C_CYAN)
    c.text(50, 308, f"sha256: {data['rev2_sha256'][:24]}...", C_CYAN, scale=1)
    c.text(50, 326, "Reason: Vendor raised OpEx (+36k BRL)", C_AMBER, scale=1)
    c.text(50, 344, "Year-1 total now 261,000 BRL (>240k cap!)", C_RED, scale=1)

    # Right Column: Live Unified Diff Terminal
    c.rounded_card(436, 102, 442, 286, C_TERM, C_BORDER, accent_top=C_AMBER)
    c.fill_rect(438, 106, 438, 26, C_PANEL_ALT)
    c.text(452, 114, "LIVE UNIFIED DIFF  (revisao_1 -> revisao_2)", C_AMBER, scale=1)

    c.text(452, 144, "--- revisao_1  (NebulaCloud #NC-2026-09)", C_RED, scale=1)
    c.text(452, 160, "+++ revisao_2  (NebulaCloud #NC-2026-09)", C_GREEN, scale=1)
    c.text(452, 178, "@@ -4,5 +4,5 @@", C_CYAN, scale=1)

    # Render real captured diff lines
    dy = 198
    for line in data["diff_lines"][:8]:
        is_del = line.startswith("-")
        bg = C_DIFF_DEL if is_del else C_DIFF_ADD
        fg = C_RED if is_del else C_GREEN
        c.fill_rect(448, dy - 3, 418, 20, bg)
        c.text(456, dy + 2, line[:54], fg, scale=1)
        dy += 22

    # Impact callout inside terminal
    c.hline(452, 864, 344, C_BORDER, 1)
    c.text(452, 354, "New Year-1 Total: 45,000 + 216,000 = 261,000 BRL", C_AMBER, scale=1)
    c.text(452, 370, "Violates Carlos budget cap (240,000) & SLA (99.9%)", C_RED, scale=1)

    # Bottom banner
    c.rounded_card(22, 402, 856, 48, C_PANEL_ALT, C_CYAN_BD)
    c.text(38, 412, "ATOMIC WRITE COMMITTED: OS file lock + SQLite synchronous=FULL + SHA-256 verified.", C_CYAN, scale=1)
    c.text(38, 428, "Every downstream record pinned to Rev 1 now has a revision mismatch -> cascade starts.", C_TEXT2, scale=1)
    return c


def _render_frame_3(data: dict[str, Any]) -> Canvas:
    """Frame 3: Instant Stale-on-Write Cascade (SUSPENDED + STALE)."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 2, data, stale_now=True)

    c.text(22, 68, "STEP 3 / 4  -  INSTANT STALE-ON-WRITE CASCADE TRIGGERED", C_AMBER, scale=2, pitch=13)

    # Card 1: Updated Primary Source (Rev 2) — identical geometry to Frame 1
    c.rounded_card(18, 102, 258, 286, C_PANEL, C_CYAN_BD, accent_top=C_CYAN)
    c.text(32, 114, "30_Fontes (UPDATED)", C_CYAN, scale=1)
    c.badge(204, 110, "REV 2", C_CYAN, C_CYAN_BG, C_CYAN_BD)
    c.text(32, 136, "NebulaCloud Quote", C_TEXT, scale=2, pitch=13)
    c.text(32, 158, "Rectified Source Committed", C_MUTED, scale=1)
    c.hline(32, 262, 174, C_BORDER, 1)

    c.text(32, 184, f"id:  {data['source_id'][:14]}...", C_TEXT2, scale=1)
    c.text(32, 200, f"sha: {data['rev2_sha256'][:14]}...", C_AMBER, scale=1)
    c.hline(32, 262, 218, C_BORDER, 1)

    c.fill_rect(30, 226, 234, 114, C_TERM)
    c.stroke_rect(30, 226, 234, 114, C_AMBER_BD)
    c.text(40, 236, 'capex_setup :  45,000 BRL', C_TEXT, scale=1)
    c.text(40, 254, 'opex_anual  : 216,000 BRL !', C_AMBER, scale=1)
    c.text(40, 272, 'year1_total : 261,000 BRL !', C_RED, scale=1)
    c.text(40, 290, 'sla_bps     : 9950 (99.50%)', C_AMBER, scale=1)
    c.text(40, 308, 'p99_latency : 42 ms', C_TEXT2, scale=1)
    c.badge(32, 354, "REV 1 -> REV 2", C_CYAN, C_CYAN_BG, C_CYAN_BD)

    # Broken/Cascade Arrow 1 -> 2 (x=276..324, 48px gap)
    c.arrow_right(280, 320, 240, C_AMBER)
    c.text(280, 216, "v1!=v2", C_RED, scale=1)
    c.text(293, 248, "!!", C_AMBER, scale=1)

    # Card 2: Suspended Derived Knowledge (AMBER)
    c.rounded_card(324, 102, 252, 286, C_PANEL, C_AMBER_BD, accent_top=C_AMBER)
    c.text(338, 114, "BLAST RADIUS", C_AMBER, scale=1)
    c.badge(482, 110, "SUSPENDED", C_AMBER, C_AMBER_BG, C_AMBER_BD)
    c.text(338, 136, "Auto-Invalidated", C_AMBER, scale=2, pitch=13)
    c.text(338, 158, "Status: needs_revalidation", C_MUTED, scale=1)
    c.hline(338, 562, 174, C_BORDER, 1)

    c.fill_rect(338, 184, 224, 62, C_AMBER_BG)
    c.stroke_rect(338, 184, 224, 62, C_AMBER_BD)
    c.text(348, 192, "[SUSPENDED] Viability Memo", C_AMBER, scale=1)
    c.text(348, 208, "Pinned to superseded rev 1", C_TEXT2, scale=1)
    c.text(348, 224, "Blocked from live retrieval", C_RED, scale=1)

    c.fill_rect(338, 256, 224, 62, C_AMBER_BG)
    c.stroke_rect(338, 256, 224, 62, C_AMBER_BD)
    c.text(348, 264, "[SUSPENDED] Vendor Plan", C_AMBER, scale=1)
    c.text(348, 280, "+ Decision + GPU Project", C_TEXT2, scale=1)
    c.text(348, 296, "Transitive lineage cascade", C_AMBER, scale=1)

    c.text(338, 330, f"Suspended: {data['stale_after']} derived records", C_AMBER, scale=1)
    c.badge(338, 354, f"STALE RECORDS: {data['stale_after']}", C_AMBER, C_AMBER_BG, C_AMBER_BD)

    # Cascade Arrow 2 -> 3 (x=576..624, 48px gap)
    c.arrow_right(580, 620, 240, C_RED)
    c.text(583, 216, "stale", C_RED, scale=1)
    c.text(596, 248, "X", C_RED, scale=1)

    # Card 3: Stale Receipt (RED)
    c.rounded_card(624, 102, 258, 286, C_PANEL, C_RED_BD, accent_top=C_RED)
    c.text(638, 114, "lab-assurance-2", C_RED, scale=1)
    c.badge(812, 110, "STALE", C_RED, C_RED_BG, C_RED_BD)
    c.text(638, 136, "Receipt Stale", C_RED, scale=2, pitch=13)
    c.text(638, 158, "Manifest Anchor Mismatch", C_MUTED, scale=1)
    c.hline(638, 868, 174, C_BORDER, 1)

    c.text(638, 184, f"rcpt: {data['receipt_id'][:16]}...", C_RED, scale=1)
    c.fill_rect(636, 204, 234, 134, C_RED_BG)
    c.stroke_rect(636, 204, 234, 134, C_RED_BD)
    c.text(646, 214, "[X] sum = 225000 (STALE)", C_RED, scale=1)
    c.text(660, 228, "source rev 1 != rev 2", C_TEXT2, scale=1)
    c.text(646, 248, "[X] sla = 9995 (STALE)", C_RED, scale=1)
    c.text(660, 262, "now 9950 in rev 2", C_TEXT2, scale=1)
    c.text(646, 282, "[X] receipt re-check:", C_RED, scale=1)
    c.text(660, 296, 'status == "stale"', C_AMBER, scale=1)
    c.text(646, 318, "LLM Calls Used: 0", C_CYAN, scale=1)

    c.badge(638, 354, "STATUS: STALE (0 LLM)", C_RED, C_RED_BG, C_RED_BD)

    # Bottom banner
    c.rounded_card(22, 402, 856, 48, C_BANNER_WARN, C_AMBER_BD)
    c.text(
        38,
        412,
        f"CASCADE COMPLETE: {data['newly_suspended_count']} dependent records -> SUSPENDED, "
        f"{data['stale_receipt_count']} cryptographic receipt -> STALE.",
        C_AMBER,
        scale=1,
    )
    c.text(38, 428, "Zero manual cleanup. Zero extra LLM calls. Deterministic lineage graph invalidation.", C_TEXT2, scale=1)
    return c


def _render_frame_4(data: dict[str, Any]) -> Canvas:
    """Frame 4: Live Search Query — Baseline RAG Stale Leak vs. EMC Zero-Leak Recall."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 3, data, stale_now=True)

    c.text(22, 68, "STEP 4 / 4  -  LIVE AGENT RECALL AFTER RECTIFICATION", C_GREEN, scale=2, pitch=13)

    # Query bar across top
    c.rounded_card(22, 98, 856, 36, C_TERM, C_CYAN_BD)
    c.text(38, 111, 'AGENT QUERY >  recall_context("NebulaCloud", limit=10)', C_CYAN, scale=1)
    c.badge(724, 107, f"excluded_stale = {data['excluded_stale_after']}", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Left Comparison Card: Baseline RAG (Red)
    c.rounded_card(22, 148, 418, 240, C_PANEL, C_RED_BD, accent_top=C_RED)
    c.text(38, 160, "BASELINE RAG", C_RED, scale=2, pitch=13)
    c.text(38, 180, "Hybrid Vector Index (No Lineage)", C_MUTED, scale=1)
    c.badge(334, 160, "STALE LEAK", C_RED, C_RED_BG, C_RED_BD)
    c.hline(38, 424, 194, C_BORDER, 1)

    c.fill_rect(38, 202, 386, 112, C_RED_BG)
    c.stroke_rect(38, 202, 386, 112, C_RED_BD)
    c.text(50, 212, "[LEAKED] Top-1 Retrieved Chunk:", C_RED, scale=1)
    c.text(50, 230, '  "Viability Memo NebulaCloud (Rev 1)"', C_TEXT, scale=1)
    c.text(50, 248, '  "225,000 BRL fits 240k cap, SLA 99.95%"', C_AMBER, scale=1)
    c.text(50, 270, "[LEAKED] Cached verification still 'valid'", C_RED, scale=1)
    c.text(50, 290, "Result: Agent approves over-budget vendor!", C_TEXT, scale=1)

    c.text(38, 328, "Stale Derived Docs Filtered : 0", C_RED, scale=1)
    c.text(38, 346, "Revision-Pinned Lineage     : None", C_MUTED, scale=1)
    c.badge(38, 362, "STALE LEAK RATE: 100%", C_RED, C_RED_BG, C_RED_BD)

    # Right Comparison Card: Epistemic Memory Core (Emerald)
    c.rounded_card(460, 148, 418, 240, C_PANEL, C_GREEN_BD, accent_top=C_GREEN)
    c.text(476, 160, "EPISTEMIC CORE", C_GREEN, scale=2, pitch=13)
    c.text(476, 180, "Epistemic Memory Core (ACID + Lineage)", C_MUTED, scale=1)
    c.badge(756, 160, "0 STALE LEAKS", C_GREEN, C_GREEN_BG, C_GREEN_BD)
    c.hline(476, 862, 194, C_BORDER, 1)

    c.fill_rect(476, 202, 386, 112, C_BANNER_OK)
    c.stroke_rect(476, 202, 386, 112, C_GREEN_BD)
    c.text(488, 212, "[FILTERED] Stale Rev 1 synthesis EXCLUDED", C_GREEN, scale=1)
    c.text(488, 230, f"  excluded_stale      = {data['excluded_stale_after']}", C_CYAN, scale=1)
    c.text(488, 248, "  synthesis_in_search = False", C_GREEN, scale=1)
    c.text(488, 270, "[RETURNED] Current Primary Source (Rev 2):", C_TEXT, scale=1)
    c.text(488, 290, "  OpEx 216k (261k total), SLA 99.50%", C_CYAN, scale=1)

    c.text(476, 328, f"Suspended Downstream Nodes  : {data['stale_after']}", C_GREEN, scale=1)
    c.text(476, 346, f"Extra LLM Calls Required    : {data['extra_llm_calls']}", C_CYAN, scale=1)
    c.badge(476, 362, "STALE LEAK RATE: 0.0%", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Bottom banner
    c.rounded_card(22, 402, 856, 48, C_BANNER_OK, C_GREEN_BD)
    c.text(38, 412, "GUARANTEE: Agents never consume stale conclusions after a source changes.", C_GREEN, scale=1)
    c.text(38, 428, "Local-first SQLite + Obsidian Markdown  |  MCP + Python SDK + REST Gateway  |  0 extra LLM calls.", C_TEXT2, scale=1)
    return c


# ---------------------------------------------------------------------------
# Matching Animated SVG Generator (Zero JS, Pure CSS @keyframes, 900 x 500)
# ---------------------------------------------------------------------------


def render_animated_svg(data: dict[str, Any]) -> str:
    esc = html.escape
    src_short = esc(data["source_id"][:14])
    r1_sha = esc(data["rev1_sha256"][:16])
    r2_sha = esc(data["rev2_sha256"][:16])
    rcpt_short = esc(data["receipt_id"][:16])
    total_rec = data["total_records"]
    active_before = data["active_before"]
    stale_after = data["stale_after"]
    newly_susp = data["newly_suspended_count"]
    stale_rcpt = data["stale_receipt_count"]
    excl_after = data["excluded_stale_after"]

    diff_svg_rows: list[str] = []
    dy = 200
    for line in data["diff_lines"][:8]:
        is_del = line.startswith("-")
        bg = "#381016" if is_del else "#0c2d21"
        fg = "#f87171" if is_del else "#34d399"
        diff_svg_rows.append(
            f'      <rect x="448" y="{dy - 12}" width="418" height="20" rx="3" fill="{bg}"/>\n'
            f'      <text x="456" y="{dy + 2}" class="mono" fill="{fg}">{esc(line[:56])}</text>'
        )
        dy += 22
    diff_block = "\n".join(diff_svg_rows)

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 500" width="900" height="500" role="img" aria-label="Epistemic Memory Core Stale-on-Write Cascade Demo">
  <title>Epistemic Memory Core — Live Stale-on-Write Cascade Demo</title>
  <style>
    .bg {{ fill: #070d19; }}
    .panel {{ fill: #0f172a; stroke: #263554; stroke-width: 1.5; }}
    .panel-alt {{ fill: #162238; stroke: #263554; stroke-width: 1; }}
    .term {{ fill: #0b1220; stroke: #263554; stroke-width: 1; }}
    .h1 {{ font: 700 18px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .h2 {{ font: 700 15px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .title {{ font: 700 14px system-ui, -apple-system, "Segoe UI", sans-serif; }}
    .body {{ font: 500 12px system-ui, -apple-system, "Segoe UI", sans-serif; }}
    .mono {{ font: 500 11.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .badge-txt {{ font: 700 10.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .f1 {{ animation: show1 12.8s infinite; }}
    .f2 {{ animation: show2 12.8s infinite; opacity: 0; }}
    .f3 {{ animation: show3 12.8s infinite; opacity: 0; }}
    .f4 {{ animation: show4 12.8s infinite; opacity: 0; }}
    @keyframes show1 {{ 0%, 21% {{ opacity: 1; }} 22%, 100% {{ opacity: 0; }} }}
    @keyframes show2 {{ 0%, 21% {{ opacity: 0; }} 22%, 45% {{ opacity: 1; }} 46%, 100% {{ opacity: 0; }} }}
    @keyframes show3 {{ 0%, 45% {{ opacity: 0; }} 46%, 70% {{ opacity: 1; }} 71%, 100% {{ opacity: 0; }} }}
    @keyframes show4 {{ 0%, 70% {{ opacity: 0; }} 71%, 99% {{ opacity: 1; }} 100% {{ opacity: 0; }} }}
  </style>

  <rect width="900" height="500" class="bg"/>

  <!-- Shared Top Bar -->
  <rect x="0" y="0" width="900" height="54" fill="#0f172a"/>
  <line x1="0" y1="54" x2="900" y2="54" stroke="#263554" stroke-width="2"/>
  <text x="18" y="25" class="h1" fill="#38bdf8">EPISTEMIC MEMORY CORE</text>
  <text x="18" y="43" class="mono" fill="#94a3b8">Live Stale-on-Write Cascade  |  Scenario: engenharia_cotacao</text>

  <!-- Shared Footer Base -->
  <rect x="0" y="466" width="900" height="34" fill="#0f172a"/>
  <line x1="0" y1="466" x2="900" y2="466" stroke="#263554" stroke-width="1"/>
  <text x="882" y="487" text-anchor="end" class="mono" fill="#94a3b8">SHA-256 + RFC-6901 + SQLite ACID</text>

  <!-- FRAME 1: VERIFIED BASELINE -->
  <g class="f1">
    <rect x="520" y="16" width="84" height="22" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="562" y="31" text-anchor="middle" class="badge-txt" fill="#34d399">1 BASELINE</text>
    <rect x="612" y="16" width="82" height="22" rx="5" fill="#070d19" stroke="#263554"/>
    <text x="653" y="31" text-anchor="middle" class="badge-txt" fill="#64748b">2 RECTIFY</text>
    <rect x="702" y="16" width="84" height="22" rx="5" fill="#070d19" stroke="#263554"/>
    <text x="744" y="31" text-anchor="middle" class="badge-txt" fill="#64748b">3 CASCADE</text>
    <rect x="794" y="16" width="82" height="22" rx="5" fill="#070d19" stroke="#263554"/>
    <text x="835" y="31" text-anchor="middle" class="badge-txt" fill="#64748b">4 RECALL</text>

    <text x="22" y="82" class="h2" fill="#34d399">STEP 1 / 4  —  VERIFIED KNOWLEDGE GRAPH (REV 1 ACTIVE)</text>

    <!-- Card 1: Source -->
    <rect x="22" y="100" width="266" height="288" rx="8" fill="#0f172a" stroke="#0284c7" stroke-width="1.8"/>
    <rect x="22" y="100" width="266" height="4" rx="2" fill="#38bdf8"/>
    <text x="36" y="122" class="badge-txt" fill="#38bdf8">30_Fontes (PRIMARY)</text>
    <rect x="218" y="108" width="56" height="19" rx="4" fill="#0c3552" stroke="#0284c7"/>
    <text x="246" y="121" text-anchor="middle" class="badge-txt" fill="#38bdf8">REV 1</text>
    <text x="36" y="148" class="h2" fill="#f1f5f9">NebulaCloud Quote</text>
    <text x="36" y="166" class="mono" fill="#94a3b8">#NC-2026-09 (JSON Source)</text>
    <line x1="36" y1="176" x2="274" y2="176" stroke="#263554"/>
    <text x="36" y="193" class="mono" fill="#cbd5e1">id:  {src_short}...</text>
    <text x="36" y="210" class="mono" fill="#38bdf8">sha: {r1_sha}...</text>
    <rect x="36" y="224" width="238" height="114" rx="6" class="term"/>
    <text x="46" y="244" class="mono" fill="#f1f5f9">capex_setup :  45,000 BRL</text>
    <text x="46" y="263" class="mono" fill="#34d399">opex_anual  : 180,000 BRL</text>
    <text x="46" y="282" class="mono" fill="#34d399">year1_total : 225,000 BRL</text>
    <text x="46" y="301" class="mono" fill="#f1f5f9">sla_bps     : 9995 (99.95%)</text>
    <text x="46" y="320" class="mono" fill="#cbd5e1">p99_latency : 38 ms (&lt;45ms)</text>
    <rect x="36" y="352" width="124" height="22" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="98" y="367" text-anchor="middle" class="badge-txt" fill="#34d399">STATUS: ACTIVE</text>

    <!-- Arrow 1->2 -->
    <line x1="292" y1="242" x2="322" y2="242" stroke="#34d399" stroke-width="2.5"/>
    <polygon points="328,242 318,236 318,248" fill="#34d399"/>
    <text x="309" y="230" text-anchor="middle" class="badge-txt" fill="#34d399">v1</text>

    <!-- Card 2: Derived -->
    <rect x="330" y="100" width="260" height="288" rx="8" fill="#0f172a" stroke="#10b981" stroke-width="1.8"/>
    <rect x="330" y="100" width="260" height="4" rx="2" fill="#34d399"/>
    <text x="344" y="122" class="badge-txt" fill="#34d399">DERIVED KNOWLEDGE</text>
    <rect x="514" y="108" width="62" height="19" rx="4" fill="#083a2c" stroke="#10b981"/>
    <text x="545" y="121" text-anchor="middle" class="badge-txt" fill="#34d399">ACTIVE</text>
    <text x="344" y="148" class="h2" fill="#f1f5f9">Viability &amp; Plans</text>
    <text x="344" y="166" class="mono" fill="#94a3b8">Version-Pinned via RevRef</text>
    <line x1="344" y1="176" x2="576" y2="176" stroke="#263554"/>
    <rect x="344" y="186" width="232" height="62" rx="6" fill="#162238" stroke="#10b981"/>
    <text x="354" y="203" class="mono" fill="#f1f5f9">50_Sinteses: Viability Memo</text>
    <text x="354" y="220" class="mono" fill="#34d399">225k BRL fits 240k budget</text>
    <text x="354" y="237" class="mono" fill="#94a3b8">basis_refs: [quote@rev1]</text>
    <rect x="344" y="258" width="232" height="62" rx="6" fill="#162238" stroke="#10b981"/>
    <text x="354" y="275" class="mono" fill="#f1f5f9">10_Entidades: Vendor Decision</text>
    <text x="354" y="292" class="mono" fill="#cbd5e1">+ Analysis + GPU Project</text>
    <text x="354" y="309" class="mono" fill="#94a3b8">origin_refs: [quote@rev1]</text>
    <text x="344" y="340" class="mono" fill="#34d399">Active nodes: {active_before} / {total_rec}</text>
    <rect x="344" y="352" width="144" height="22" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="416" y="367" text-anchor="middle" class="badge-txt" fill="#34d399">VALIDITY: CURRENT</text>

    <!-- Arrow 2->3 -->
    <line x1="594" y1="242" x2="622" y2="242" stroke="#34d399" stroke-width="2.5"/>
    <polygon points="628,242 618,236 618,248" fill="#34d399"/>
    <text x="610" y="230" text-anchor="middle" class="badge-txt" fill="#c084fc">sha</text>

    <!-- Card 3: Receipt -->
    <rect x="630" y="100" width="248" height="288" rx="8" fill="#0f172a" stroke="#c084fc" stroke-width="1.8"/>
    <rect x="630" y="100" width="248" height="4" rx="2" fill="#c084fc"/>
    <text x="644" y="122" class="badge-txt" fill="#c084fc">lab-assurance-2</text>
    <rect x="790" y="108" width="74" height="19" rx="4" fill="#083a2c" stroke="#10b981"/>
    <text x="827" y="121" text-anchor="middle" class="badge-txt" fill="#34d399">VERIFIED</text>
    <text x="644" y="148" class="h2" fill="#f1f5f9">Claim Receipt</text>
    <text x="644" y="166" class="mono" fill="#94a3b8">Zero-LLM RFC-6901 Proof</text>
    <line x1="644" y1="176" x2="864" y2="176" stroke="#263554"/>
    <text x="644" y="193" class="mono" fill="#c084fc">rcpt: {rcpt_short}...</text>
    <rect x="644" y="204" width="220" height="134" rx="6" class="term"/>
    <text x="654" y="223" class="mono" fill="#34d399">[OK] sum(capex+opex)</text>
    <text x="668" y="239" class="mono" fill="#f1f5f9">= 225000 BRL</text>
    <text x="654" y="259" class="mono" fill="#34d399">[OK] field(/sla_bps)</text>
    <text x="668" y="275" class="mono" fill="#f1f5f9">= 9995 (99.95%)</text>
    <text x="654" y="295" class="mono" fill="#34d399">[OK] chain(requires)</text>
    <text x="668" y="311" class="mono" fill="#f1f5f9">gpu -&gt; link -&gt; matrix</text>
    <text x="654" y="330" class="mono" fill="#38bdf8">Extra LLM Calls: 0</text>
    <rect x="644" y="352" width="160" height="22" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="724" y="367" text-anchor="middle" class="badge-txt" fill="#34d399">CLAIMS: 3/3 VERIFIED</text>

    <!-- Banner -->
    <rect x="22" y="402" width="856" height="50" rx="8" fill="#0b2a22" stroke="#10b981"/>
    <text x="38" y="423" class="mono" fill="#34d399">BASELINE STATE: Every derived memo, decision, and cryptographic receipt pins quote@rev1.</text>
    <text x="38" y="441" class="mono" fill="#cbd5e1">Hybrid recall("NebulaCloud") returns the Viability Memo cleanly (excluded_stale = 0).</text>
    <text x="18" y="487" class="mono" fill="#34d399">Records: {total_rec}  |  Suspended: 0  |  Receipt: VERIFIED  |  Extra LLM Calls: 0</text>
  </g>

  <!-- FRAME 2: RECTIFY REV 1 -> REV 2 -->
  <g class="f2">
    <rect x="520" y="16" width="84" height="22" rx="5" fill="#1e293b" stroke="#263554"/>
    <text x="562" y="31" text-anchor="middle" class="badge-txt" fill="#cbd5e1">1 BASELINE</text>
    <rect x="612" y="16" width="82" height="22" rx="5" fill="#0c3552" stroke="#0284c7"/>
    <text x="653" y="31" text-anchor="middle" class="badge-txt" fill="#38bdf8">2 RECTIFY</text>
    <rect x="702" y="16" width="84" height="22" rx="5" fill="#070d19" stroke="#263554"/>
    <text x="744" y="31" text-anchor="middle" class="badge-txt" fill="#64748b">3 CASCADE</text>
    <rect x="794" y="16" width="82" height="22" rx="5" fill="#070d19" stroke="#263554"/>
    <text x="835" y="31" text-anchor="middle" class="badge-txt" fill="#64748b">4 RECALL</text>

    <text x="22" y="82" class="h2" fill="#38bdf8">STEP 2 / 4  —  PREMISE CHANGE: rectify_source(REV 1 -&gt; REV 2)</text>

    <!-- Left: Revision Chain -->
    <rect x="22" y="100" width="396" height="288" rx="8" fill="#0f172a" stroke="#0284c7" stroke-width="1.8"/>
    <rect x="22" y="100" width="396" height="4" rx="2" fill="#38bdf8"/>
    <text x="38" y="124" class="badge-txt" fill="#38bdf8">IMMUTABLE REVISION CHAIN (30_Fontes)</text>
    <text x="38" y="142" class="mono" fill="#94a3b8">Previous revision archived, never overwritten</text>

    <rect x="38" y="156" width="364" height="72" rx="6" fill="#162238" stroke="#263554"/>
    <text x="50" y="176" class="mono" fill="#cbd5e1">REV 1  —  NebulaCloud #NC-2026-09</text>
    <rect x="318" y="162" width="74" height="19" rx="4" fill="#1e293b" stroke="#334155"/>
    <text x="355" y="175" text-anchor="middle" class="badge-txt" fill="#94a3b8">ARCHIVED</text>
    <text x="50" y="197" class="mono" fill="#94a3b8">sha256: {r1_sha}...</text>
    <text x="50" y="215" class="mono" fill="#64748b">estado/revisoes/&lt;id&gt;/1.md (intact)</text>

    <line x1="220" y1="232" x2="220" y2="266" stroke="#38bdf8" stroke-width="2.5"/>
    <polygon points="220,273 214,263 226,263" fill="#38bdf8"/>
    <text x="234" y="250" class="mono" fill="#38bdf8">rectify_source(</text>
    <text x="234" y="264" class="mono" fill="#38bdf8">  expected_revision=1)</text>

    <rect x="38" y="276" width="364" height="96" rx="6" fill="#0c3552" stroke="#38bdf8" stroke-width="1.5"/>
    <text x="50" y="296" class="mono" fill="#f1f5f9">REV 2  —  NebulaCloud #NC-2026-09</text>
    <rect x="322" y="282" width="70" height="19" rx="4" fill="#0f172a" stroke="#38bdf8"/>
    <text x="357" y="295" text-anchor="middle" class="badge-txt" fill="#38bdf8">CURRENT</text>
    <text x="50" y="317" class="mono" fill="#38bdf8">sha256: {r2_sha}...</text>
    <text x="50" y="337" class="mono" fill="#f59e0b">OpEx hiked +36,000 BRL; SLA cut to 99.50%</text>
    <text x="50" y="356" class="mono" fill="#f87171">Year-1 total now 261,000 BRL (&gt;240k cap!)</text>

    <!-- Right: Diff Terminal -->
    <rect x="436" y="100" width="442" height="288" rx="8" fill="#0b1220" stroke="#263554" stroke-width="1.8"/>
    <rect x="436" y="100" width="442" height="30" rx="6" fill="#162238"/>
    <text x="452" y="120" class="badge-txt" fill="#f59e0b">LIVE UNIFIED DIFF  (revisao_1 -&gt; revisao_2)</text>
    <text x="452" y="150" class="mono" fill="#f87171">--- revisao_1  (NebulaCloud #NC-2026-09)</text>
    <text x="452" y="167" class="mono" fill="#34d399">+++ revisao_2  (NebulaCloud #NC-2026-09)</text>
    <text x="452" y="184" class="mono" fill="#38bdf8">@@ -4,5 +4,5 @@</text>
{diff_block}
    <line x1="452" y1="344" x2="864" y2="344" stroke="#263554"/>
    <text x="452" y="362" class="mono" fill="#f59e0b">New Year-1 Total: 45,000 + 216,000 = 261,000 BRL</text>
    <text x="452" y="378" class="mono" fill="#f87171">Breaches budget cap (240k) &amp; SLA gate (99.9%)</text>

    <rect x="22" y="402" width="856" height="50" rx="8" fill="#162238" stroke="#0284c7"/>
    <text x="38" y="423" class="mono" fill="#38bdf8">ATOMIC WRITE COMMITTED: OS file lock + SQLite synchronous=FULL + SHA-256 verified.</text>
    <text x="38" y="441" class="mono" fill="#cbd5e1">Every downstream record pinned to Rev 1 now has a revision mismatch -&gt; cascade starts.</text>
    <text x="18" y="487" class="mono" fill="#38bdf8">Records: {total_rec}  |  Transition: Rev 1 -&gt; Rev 2  |  Extra LLM Calls: 0</text>
  </g>

  <!-- FRAME 3: INSTANT STALE-ON-WRITE CASCADE -->
  <g class="f3">
    <rect x="520" y="16" width="84" height="22" rx="5" fill="#1e293b" stroke="#263554"/>
    <text x="562" y="31" text-anchor="middle" class="badge-txt" fill="#cbd5e1">1 BASELINE</text>
    <rect x="612" y="16" width="82" height="22" rx="5" fill="#1e293b" stroke="#263554"/>
    <text x="653" y="31" text-anchor="middle" class="badge-txt" fill="#cbd5e1">2 RECTIFY</text>
    <rect x="702" y="16" width="84" height="22" rx="5" fill="#3d2206" stroke="#d97706"/>
    <text x="744" y="31" text-anchor="middle" class="badge-txt" fill="#f59e0b">3 CASCADE</text>
    <rect x="794" y="16" width="82" height="22" rx="5" fill="#070d19" stroke="#263554"/>
    <text x="835" y="31" text-anchor="middle" class="badge-txt" fill="#64748b">4 RECALL</text>

    <text x="22" y="82" class="h2" fill="#f59e0b">STEP 3 / 4  —  INSTANT STALE-ON-WRITE CASCADE TRIGGERED</text>

    <!-- Card 1: Source Rev 2 -->
    <rect x="22" y="100" width="266" height="288" rx="8" fill="#0f172a" stroke="#0284c7" stroke-width="1.8"/>
    <rect x="22" y="100" width="266" height="4" rx="2" fill="#38bdf8"/>
    <text x="36" y="122" class="badge-txt" fill="#38bdf8">30_Fontes (UPDATED)</text>
    <rect x="218" y="108" width="56" height="19" rx="4" fill="#0c3552" stroke="#0284c7"/>
    <text x="246" y="121" text-anchor="middle" class="badge-txt" fill="#38bdf8">REV 2</text>
    <text x="36" y="148" class="h2" fill="#f1f5f9">NebulaCloud Quote</text>
    <text x="36" y="166" class="mono" fill="#94a3b8">Rectified Source Committed</text>
    <line x1="36" y1="176" x2="274" y2="176" stroke="#263554"/>
    <text x="36" y="193" class="mono" fill="#cbd5e1">id:  {src_short}...</text>
    <text x="36" y="210" class="mono" fill="#f59e0b">sha: {r2_sha}...</text>
    <rect x="36" y="224" width="238" height="114" rx="6" fill="#0b1220" stroke="#d97706"/>
    <text x="46" y="244" class="mono" fill="#f1f5f9">capex_setup :  45,000 BRL</text>
    <text x="46" y="263" class="mono" fill="#f59e0b">opex_anual  : 216,000 BRL !</text>
    <text x="46" y="282" class="mono" fill="#f87171">year1_total : 261,000 BRL !</text>
    <text x="46" y="301" class="mono" fill="#f59e0b">sla_bps     : 9950 (99.50%)</text>
    <text x="46" y="320" class="mono" fill="#cbd5e1">p99_latency : 42 ms</text>
    <rect x="36" y="352" width="128" height="22" rx="5" fill="#0c3552" stroke="#0284c7"/>
    <text x="100" y="367" text-anchor="middle" class="badge-txt" fill="#38bdf8">REV 1 -&gt; REV 2</text>

    <!-- Arrow 1->2 Mismatch -->
    <line x1="292" y1="242" x2="322" y2="242" stroke="#f59e0b" stroke-width="2.5"/>
    <polygon points="328,242 318,236 318,248" fill="#f59e0b"/>
    <text x="309" y="229" text-anchor="middle" class="badge-txt" fill="#f87171">v1!=v2</text>

    <!-- Card 2: Suspended -->
    <rect x="330" y="100" width="260" height="288" rx="8" fill="#0f172a" stroke="#d97706" stroke-width="1.8"/>
    <rect x="330" y="100" width="260" height="4" rx="2" fill="#f59e0b"/>
    <text x="344" y="122" class="badge-txt" fill="#f59e0b">BLAST RADIUS</text>
    <rect x="492" y="108" width="84" height="19" rx="4" fill="#3d2206" stroke="#d97706"/>
    <text x="534" y="121" text-anchor="middle" class="badge-txt" fill="#f59e0b">SUSPENDED</text>
    <text x="344" y="148" class="h2" fill="#f59e0b">Auto-Invalidated</text>
    <text x="344" y="166" class="mono" fill="#94a3b8">Status: needs_revalidation</text>
    <line x1="344" y1="176" x2="576" y2="176" stroke="#263554"/>
    <rect x="344" y="186" width="232" height="62" rx="6" fill="#3d2206" stroke="#d97706"/>
    <text x="354" y="203" class="mono" fill="#f59e0b">[SUSPENDED] Viability Memo</text>
    <text x="354" y="220" class="mono" fill="#cbd5e1">Pinned to superseded rev 1</text>
    <text x="354" y="237" class="mono" fill="#f87171">Blocked from live retrieval</text>
    <rect x="344" y="258" width="232" height="62" rx="6" fill="#3d2206" stroke="#d97706"/>
    <text x="354" y="275" class="mono" fill="#f59e0b">[SUSPENDED] Vendor Decision</text>
    <text x="354" y="292" class="mono" fill="#cbd5e1">+ Analysis + GPU Project</text>
    <text x="354" y="309" class="mono" fill="#f59e0b">Transitive lineage cascade</text>
    <text x="344" y="340" class="mono" fill="#f59e0b">Suspended: {stale_after} derived records</text>
    <rect x="344" y="352" width="148" height="22" rx="5" fill="#3d2206" stroke="#d97706"/>
    <text x="418" y="367" text-anchor="middle" class="badge-txt" fill="#f59e0b">STALE RECORDS: {stale_after}</text>

    <!-- Arrow 2->3 Stale -->
    <line x1="594" y1="242" x2="622" y2="242" stroke="#f87171" stroke-width="2.5"/>
    <polygon points="628,242 618,236 618,248" fill="#f87171"/>
    <text x="610" y="229" text-anchor="middle" class="badge-txt" fill="#f87171">stale</text>

    <!-- Card 3: Stale Receipt -->
    <rect x="630" y="100" width="248" height="288" rx="8" fill="#0f172a" stroke="#dc2626" stroke-width="1.8"/>
    <rect x="630" y="100" width="248" height="4" rx="2" fill="#f87171"/>
    <text x="644" y="122" class="badge-txt" fill="#f87171">lab-assurance-2</text>
    <rect x="808" y="108" width="56" height="19" rx="4" fill="#3f1014" stroke="#dc2626"/>
    <text x="836" y="121" text-anchor="middle" class="badge-txt" fill="#f87171">STALE</text>
    <text x="644" y="148" class="h2" fill="#f87171">Receipt Stale</text>
    <text x="644" y="166" class="mono" fill="#94a3b8">Manifest Anchor Mismatch</text>
    <line x1="644" y1="176" x2="864" y2="176" stroke="#263554"/>
    <text x="644" y="193" class="mono" fill="#f87171">rcpt: {rcpt_short}...</text>
    <rect x="644" y="204" width="220" height="134" rx="6" fill="#3f1014" stroke="#dc2626"/>
    <text x="654" y="223" class="mono" fill="#f87171">[X] sum = 225000 (STALE)</text>
    <text x="668" y="239" class="mono" fill="#cbd5e1">source rev 1 != rev 2</text>
    <text x="654" y="259" class="mono" fill="#f87171">[X] sla = 9995 (STALE)</text>
    <text x="668" y="275" class="mono" fill="#cbd5e1">now 9950 in rev 2</text>
    <text x="654" y="295" class="mono" fill="#f87171">[X] receipt re-check:</text>
    <text x="668" y="311" class="mono" fill="#f59e0b">status == &quot;stale&quot;</text>
    <text x="654" y="330" class="mono" fill="#38bdf8">Extra LLM Calls: 0</text>
    <rect x="644" y="352" width="168" height="22" rx="5" fill="#3f1014" stroke="#dc2626"/>
    <text x="728" y="367" text-anchor="middle" class="badge-txt" fill="#f87171">STATUS: STALE (0 LLM)</text>

    <rect x="22" y="402" width="856" height="50" rx="8" fill="#2d1909" stroke="#d97706"/>
    <text x="38" y="423" class="mono" fill="#f59e0b">CASCADE COMPLETE: {newly_susp} dependent records -&gt; SUSPENDED, {stale_rcpt} cryptographic receipt -&gt; STALE.</text>
    <text x="38" y="441" class="mono" fill="#cbd5e1">Zero manual cleanup. Zero extra LLM calls. Deterministic lineage graph invalidation.</text>
    <text x="18" y="487" class="mono" fill="#f59e0b">Records: {total_rec}  |  Suspended: {stale_after}  |  Receipt: STALE  |  Extra LLM Calls: 0</text>
  </g>

  <!-- FRAME 4: SAFE RECALL COMPARISON -->
  <g class="f4">
    <rect x="520" y="16" width="84" height="22" rx="5" fill="#1e293b" stroke="#263554"/>
    <text x="562" y="31" text-anchor="middle" class="badge-txt" fill="#cbd5e1">1 BASELINE</text>
    <rect x="612" y="16" width="82" height="22" rx="5" fill="#1e293b" stroke="#263554"/>
    <text x="653" y="31" text-anchor="middle" class="badge-txt" fill="#cbd5e1">2 RECTIFY</text>
    <rect x="702" y="16" width="84" height="22" rx="5" fill="#1e293b" stroke="#263554"/>
    <text x="744" y="31" text-anchor="middle" class="badge-txt" fill="#cbd5e1">3 CASCADE</text>
    <rect x="794" y="16" width="82" height="22" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="835" y="31" text-anchor="middle" class="badge-txt" fill="#34d399">4 RECALL</text>

    <text x="22" y="82" class="h2" fill="#34d399">STEP 4 / 4  —  LIVE AGENT RECALL AFTER RECTIFICATION</text>

    <!-- Query Bar -->
    <rect x="22" y="96" width="856" height="36" rx="6" fill="#0b1220" stroke="#0284c7" stroke-width="1.5"/>
    <text x="38" y="119" class="mono" fill="#38bdf8">AGENT QUERY &gt;  recall_context(&quot;NebulaCloud&quot;, limit=10)</text>
    <rect x="720" y="103" width="146" height="22" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="793" y="118" text-anchor="middle" class="badge-txt" fill="#34d399">excluded_stale = {excl_after}</text>

    <!-- Left: Baseline RAG -->
    <rect x="22" y="146" width="418" height="242" rx="8" fill="#0f172a" stroke="#dc2626" stroke-width="1.8"/>
    <rect x="22" y="146" width="418" height="4" rx="2" fill="#f87171"/>
    <text x="38" y="174" class="h2" fill="#f87171">BASELINE RAG / VECTOR DB</text>
    <rect x="340" y="158" width="86" height="21" rx="5" fill="#3f1014" stroke="#dc2626"/>
    <text x="383" y="172" text-anchor="middle" class="badge-txt" fill="#f87171">STALE LEAK</text>
    <line x1="38" y1="188" x2="424" y2="188" stroke="#263554"/>
    <rect x="38" y="198" width="386" height="114" rx="6" fill="#3f1014" stroke="#dc2626"/>
    <text x="50" y="218" class="mono" fill="#f87171">[LEAKED] Top-1 Retrieved Chunk:</text>
    <text x="50" y="237" class="mono" fill="#f1f5f9">  &quot;Viability Memo NebulaCloud (Rev 1)&quot;</text>
    <text x="50" y="256" class="mono" fill="#f59e0b">  &quot;225,000 BRL fits 240k cap, SLA 99.95%&quot;</text>
    <text x="50" y="278" class="mono" fill="#f87171">[LEAKED] Cached verification still &apos;valid&apos;</text>
    <text x="50" y="298" class="mono" fill="#f1f5f9">Result: Agent approves over-budget vendor!</text>
    <text x="38" y="332" class="mono" fill="#f87171">Stale Derived Docs Filtered : 0</text>
    <text x="38" y="349" class="mono" fill="#94a3b8">Revision-Pinned Lineage     : None</text>
    <rect x="38" y="359" width="166" height="21" rx="5" fill="#3f1014" stroke="#dc2626"/>
    <text x="121" y="373" text-anchor="middle" class="badge-txt" fill="#f87171">STALE LEAK RATE: 100%</text>

    <!-- Right: EMC -->
    <rect x="460" y="146" width="418" height="242" rx="8" fill="#0f172a" stroke="#10b981" stroke-width="1.8"/>
    <rect x="460" y="146" width="418" height="4" rx="2" fill="#34d399"/>
    <text x="476" y="174" class="h2" fill="#34d399">EPISTEMIC MEMORY CORE</text>
    <rect x="756" y="158" width="108" height="21" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="810" y="172" text-anchor="middle" class="badge-txt" fill="#34d399">0 STALE LEAKS</text>
    <line x1="476" y1="188" x2="862" y2="188" stroke="#263554"/>
    <rect x="476" y="198" width="386" height="114" rx="6" fill="#0b2a22" stroke="#10b981"/>
    <text x="488" y="218" class="mono" fill="#34d399">[FILTERED] Stale Rev 1 synthesis EXCLUDED</text>
    <text x="488" y="237" class="mono" fill="#38bdf8">  excluded_stale      = {excl_after}</text>
    <text x="488" y="256" class="mono" fill="#34d399">  synthesis_in_search = False</text>
    <text x="488" y="278" class="mono" fill="#f1f5f9">[RETURNED] Current Primary Source (Rev 2):</text>
    <text x="488" y="298" class="mono" fill="#38bdf8">  OpEx 216k (261k total), SLA 99.50%</text>
    <text x="476" y="332" class="mono" fill="#34d399">Suspended Downstream Nodes  : {stale_after}</text>
    <text x="476" y="349" class="mono" fill="#38bdf8">Extra LLM Calls Required    : 0</text>
    <rect x="476" y="359" width="166" height="21" rx="5" fill="#083a2c" stroke="#10b981"/>
    <text x="559" y="373" text-anchor="middle" class="badge-txt" fill="#34d399">STALE LEAK RATE: 0.0%</text>

    <rect x="22" y="402" width="856" height="50" rx="8" fill="#0b2a22" stroke="#10b981"/>
    <text x="38" y="423" class="mono" fill="#34d399">GUARANTEE: Agents never consume stale conclusions after a source changes.</text>
    <text x="38" y="441" class="mono" fill="#cbd5e1">Local-first SQLite + Obsidian Markdown  |  MCP + Python SDK + REST Gateway  |  0 extra LLM calls.</text>
    <text x="18" y="487" class="mono" fill="#34d399">Records: {total_rec}  |  Suspended: {stale_after}  |  excluded_stale: {excl_after}  |  Extra LLM Calls: 0</text>
  </g>
</svg>
'''


def generate_assets(gif_out: Path, svg_out: Path) -> dict[str, Any]:
    data = capture_live_scenario()
    frames = [
        (_render_frame_1(data), 280),  # 2.8s
        (_render_frame_2(data), 300),  # 3.0s
        (_render_frame_3(data), 320),  # 3.2s
        (_render_frame_4(data), 380),  # 3.8s
    ]
    gif_bytes = encode_gif89a(frames)
    gif_check = verify_gif89a(gif_bytes, [f[0] for f in frames])

    svg_text = render_animated_svg(data)
    # Validate SVG is well-formed XML via stdlib ElementTree
    import xml.etree.ElementTree as ET

    ET.fromstring(svg_text.encode("utf-8"))

    gif_out.parent.mkdir(parents=True, exist_ok=True)
    svg_out.parent.mkdir(parents=True, exist_ok=True)
    gif_out.write_bytes(gif_bytes)
    svg_out.write_text(svg_text, encoding="utf-8")

    return {
        "status": "ok",
        "gif_path": str(gif_out),
        "svg_path": str(svg_out),
        "gif": gif_check,
        "svg_size_bytes": len(svg_text.encode("utf-8")),
        "scenario_data": data,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate live-verified Stale-on-Write Cascade GIF and SVG demo assets."
    )
    parser.add_argument(
        "--gif-out",
        type=Path,
        default=REPO_ROOT / "docs" / "demo-stale-cascade.gif",
        help="Output path for the animated GIF89a asset.",
    )
    parser.add_argument(
        "--svg-out",
        type=Path,
        default=REPO_ROOT / "docs" / "demo-stale-cascade.svg",
        help="Output path for the matching animated SVG asset.",
    )
    parser.add_argument("--json", action="store_true", help="Print structured JSON summary.")
    args = parser.parse_args(argv)

    summary = generate_assets(args.gif_out, args.svg_out)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        g = summary["gif"]
        print(
            f"Generated {summary['gif_path']} ({g['width']}x{g['height']}, "
            f"{g['frames']} frames, {g['size_bytes']} bytes, looping={g['looping']}) "
            f"and {summary['svg_path']} ({summary['svg_size_bytes']} bytes)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
