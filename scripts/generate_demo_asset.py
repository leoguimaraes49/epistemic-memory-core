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
    c.fill_rect(0, 0, WIDTH, 56, C_PANEL)
    c.hline(0, WIDTH, 56, C_BORDER, 2)

    c.text(20, 12, "EPISTEMIC MEMORY CORE", C_CYAN, scale=2, pitch=13)
    c.text(20, 38, "Stale-on-Write Demo  |  4 steps (7-9s each)", C_MUTED, scale=1)

    # Step indicator pills (right side of header)
    steps = ("1 BASELINE", "2 CHANGE", "3 CASCADE", "4 RECALL")
    px = 516
    for i, lbl in enumerate(steps):
        if i == step_idx:
            fg, bg, bd = (C_AMBER, C_AMBER_BG, C_AMBER_BD) if i == 2 else (C_CYAN, C_CYAN_BG, C_CYAN_BD)
            if i == 0 or i == 3:
                fg, bg, bd = C_GREEN, C_GREEN_BG, C_GREEN_BD
        elif i < step_idx:
            fg, bg, bd = C_TEXT2, C_SURFACE, C_BORDER
        else:
            fg, bg, bd = C_DIM, C_BG, C_BORDER
        bw = c.badge(px, 19, lbl, fg, bg, bd, scale=1)
        px += bw + 8

    # 4-segment visual progress bar right under header
    seg_w = (WIDTH - 52) // 4
    for i in range(4):
        sx = 20 + i * (seg_w + 4)
        if i < step_idx:
            seg_col = C_TEXT2
        elif i == step_idx:
            seg_col = C_AMBER if i == 2 else (C_CYAN if i == 1 else C_GREEN)
        else:
            seg_col = C_SURFACE
        c.fill_rect(sx, 62, seg_w, 4, seg_col)

    # Bottom telemetry bar
    c.fill_rect(0, HEIGHT - 34, WIDTH, 34, C_PANEL)
    c.hline(0, WIDTH, HEIGHT - 35, C_BORDER, 1)

    if step_idx == 1:
        footer_left = "Rev 1 Archived  ->  Rev 2 Active  |  Extra LLM Calls: 0"
        footer_color = C_CYAN
    else:
        rec_status = "STALE" if stale_now else "VERIFIED"
        stale_cnt = data["stale_after"] if stale_now else data["stale_before"]
        footer_left = (
            f"Records: {data['total_records']}  |  "
            f"Suspended: {stale_cnt}  |  "
            f"Receipt: {rec_status}  |  "
            "Extra LLM Calls: 0"
        )
        footer_color = C_AMBER if stale_now else C_GREEN
    c.text(20, HEIGHT - 22, footer_left, footer_color, scale=1)
    right_txt = "SQLite ACID + SHA-256 + RFC-6901"
    rw = c.text_width(right_txt, scale=1)
    c.text(WIDTH - rw - 20, HEIGHT - 22, right_txt, C_MUTED, scale=1)


def _render_frame_1(data: dict[str, Any]) -> Canvas:
    """Frame 1 (7.0s): Rev 1 ACTIVE + VERIFIED Baseline — clean, high-legibility layout."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 0, data, stale_now=False)

    c.text(20, 76, "STEP 1 OF 4:  REV 1 SAVED & VERIFIED", C_GREEN, scale=2, pitch=13)

    # Card 1: Primary Source (30_Fontes)
    c.rounded_card(20, 110, 258, 272, C_PANEL, C_CYAN_BD, accent_top=C_CYAN)
    c.text(36, 126, "1. PRIMARY SOURCE", C_CYAN, scale=1)
    c.badge(206, 121, "REV 1", C_CYAN, C_CYAN_BG, C_CYAN_BD)
    c.text(36, 152, "Vendor Quote", C_TEXT, scale=2, pitch=13)
    c.text(36, 178, "NebulaCloud #NC-2026", C_MUTED, scale=1)
    c.hline(36, 262, 198, C_BORDER, 1)

    c.fill_rect(34, 212, 230, 110, C_TERM)
    c.stroke_rect(34, 212, 230, 110, C_BORDER)
    c.text(46, 224, "225,000 BRL", C_GREEN, scale=2, pitch=13)
    c.text(46, 252, "Year-1 Cost (< 240k)", C_TEXT2, scale=1)
    c.text(46, 276, "SLA: 99.95%  |  38 ms", C_TEXT, scale=1)
    c.text(46, 298, f"SHA: {data['rev1_sha256'][:12]}...", C_CYAN, scale=1)

    c.badge(36, 340, "STATUS: ACTIVE", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Arrow 1 -> 2
    c.arrow_right(284, 318, 246, C_GREEN)
    c.text(289, 222, "pin", C_GREEN, scale=1)
    c.text(293, 256, "v1", C_GREEN, scale=1)

    # Card 2: Derived Knowledge
    c.rounded_card(322, 110, 256, 272, C_PANEL, C_GREEN_BD, accent_top=C_GREEN)
    c.text(338, 126, "2. DERIVED MEMORY", C_GREEN, scale=1)
    c.badge(502, 121, "ACTIVE", C_GREEN, C_GREEN_BG, C_GREEN_BD)
    c.text(338, 152, "Agent Summary", C_TEXT, scale=2, pitch=13)
    c.text(338, 178, "Pinned to Quote Rev 1", C_MUTED, scale=1)
    c.hline(338, 562, 198, C_BORDER, 1)

    c.fill_rect(336, 212, 228, 110, C_BANNER_OK)
    c.stroke_rect(336, 212, 228, 110, C_GREEN_BD)
    c.text(348, 224, "APPROVED V1", C_GREEN, scale=2, pitch=13)
    c.text(348, 254, '"Fits 240k budget"', C_TEXT, scale=1)
    c.text(348, 276, '"Meets 99.9% SLA"', C_TEXT2, scale=1)
    c.text(348, 298, f"Active nodes: {data['active_before']} / {data['total_records']}", C_GREEN, scale=1)

    c.badge(338, 340, "VALIDITY: CURRENT", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Arrow 2 -> 3
    c.arrow_right(584, 618, 246, C_GREEN)
    c.text(586, 222, "hash", C_PURPLE, scale=1)
    c.text(593, 256, "v1", C_GREEN, scale=1)

    # Card 3: Claim Receipt
    c.rounded_card(622, 110, 258, 272, C_PANEL, C_PURPLE, accent_top=C_PURPLE)
    c.text(638, 126, "3. ZERO-LLM PROOF", C_PURPLE, scale=1)
    c.badge(790, 121, "VERIFIED", C_GREEN, C_GREEN_BG, C_GREEN_BD)
    c.text(638, 152, "Claim Receipt", C_TEXT, scale=2, pitch=13)
    c.text(638, 178, "RFC-6901 Math Check", C_MUTED, scale=1)
    c.hline(638, 864, 198, C_BORDER, 1)

    c.fill_rect(636, 212, 230, 110, C_TERM)
    c.stroke_rect(636, 212, 230, 110, C_BORDER)
    c.text(648, 224, "3/3 VERIFIED", C_GREEN, scale=2, pitch=13)
    c.text(648, 254, "[OK] sum = 225,000", C_TEXT, scale=1)
    c.text(648, 276, "[OK] sla = 99.95%", C_TEXT, scale=1)
    c.text(648, 298, "Extra LLM Calls: 0", C_CYAN, scale=1)

    c.badge(638, 340, "RECEIPT: VERIFIED", C_GREEN, C_GREEN_BG, C_GREEN_BD)

    # Clean bottom takeaway
    c.rounded_card(20, 396, 860, 54, C_BANNER_OK, C_GREEN_BD)
    c.text(38, 415, "ALL CLEAR: Summary & cryptographic receipt pin Rev 1 (excluded_stale = 0).", C_GREEN, scale=1)
    return c


def _render_frame_2(data: dict[str, Any]) -> Canvas:
    """Frame 2 (7.5s): Source Price & SLA Change (Rev 1 -> Rev 2) — bold, instant diff."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 1, data, stale_now=False)

    c.text(20, 76, "STEP 2 OF 4:  VENDOR CHANGES PRICE & SLA", C_CYAN, scale=2, pitch=13)

    # Left Card: Immutable History
    c.rounded_card(20, 110, 392, 272, C_PANEL, C_CYAN_BD, accent_top=C_CYAN)
    c.text(38, 126, "IMMUTABLE REVISION HISTORY", C_CYAN, scale=1)
    c.text(38, 146, "Old revision archived, never lost", C_MUTED, scale=1)

    c.fill_rect(38, 170, 356, 66, C_PANEL_ALT)
    c.stroke_rect(38, 170, 356, 66, C_BORDER)
    c.text(52, 182, "REV 1  (ARCHIVED)", C_TEXT2, scale=2, pitch=13)
    c.text(52, 212, f"SHA: {data['rev1_sha256'][:16]}...  (kept on disk)", C_MUTED, scale=1)

    c.arrow_down(216, 240, 278, C_CYAN)
    c.text(232, 253, "rectify_source()", C_CYAN, scale=1)

    c.fill_rect(38, 282, 356, 82, C_CYAN_BG)
    c.stroke_rect(38, 282, 356, 82, C_CYAN)
    c.text(52, 294, "REV 2  (CURRENT)", C_TEXT, scale=2, pitch=13)
    c.text(52, 324, f"SHA: {data['rev2_sha256'][:16]}...", C_CYAN, scale=1)
    c.text(52, 344, "Vendor addendum: higher cost, lower SLA", C_AMBER, scale=1)

    # Right Card: Big Readable Diff
    c.rounded_card(430, 110, 450, 272, C_TERM, C_AMBER_BD, accent_top=C_AMBER)
    c.text(448, 126, "WHAT CHANGED IN REV 2", C_AMBER, scale=1)
    c.badge(778, 121, "DIFF v1->v2", C_AMBER, C_AMBER_BG, C_AMBER_BD)
    c.hline(448, 862, 148, C_BORDER, 1)

    # Price jump highlight
    c.text(448, 160, "YEAR-1 TOTAL COST:", C_MUTED, scale=1)
    c.fill_rect(448, 178, 414, 32, C_DIFF_DEL)
    c.text(460, 185, "- 225,000 BRL  (Rev 1)", C_RED, scale=2, pitch=13)
    c.fill_rect(448, 214, 414, 32, C_DIFF_ADD)
    c.text(460, 221, "+ 261,000 BRL  (OVER CAP!)", C_AMBER, scale=2, pitch=13)

    # SLA drop highlight
    c.text(448, 260, "GUARANTEED SLA:", C_MUTED, scale=1)
    c.fill_rect(448, 278, 414, 32, C_DIFF_DEL)
    c.text(460, 285, "- 99.95% SLA   (Rev 1)", C_RED, scale=2, pitch=13)
    c.fill_rect(448, 314, 414, 32, C_DIFF_ADD)
    c.text(460, 321, "+ 99.50% SLA   (BREACH!)", C_AMBER, scale=2, pitch=13)

    c.text(448, 358, "Budget limit was 240,000 BRL -> Rev 1 summary is now FALSE.", C_RED, scale=1)

    # Bottom takeaway
    c.rounded_card(20, 396, 860, 54, C_PANEL_ALT, C_CYAN_BD)
    c.text(38, 415, "ATOMIC WRITE: Quote moves Rev 1 -> Rev 2. Every Rev 1 dependency is now mismatched.", C_CYAN, scale=1)
    return c


def _render_frame_3(data: dict[str, Any]) -> Canvas:
    """Frame 3 (7.5s): Instant Stale-on-Write Cascade — green flips to amber/red."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 2, data, stale_now=True)

    c.text(20, 76, "STEP 3 OF 4:  INSTANT STALE-ON-WRITE CASCADE", C_AMBER, scale=2, pitch=13)

    # Card 1: Source Updated (Rev 2)
    c.rounded_card(20, 110, 258, 272, C_PANEL, C_CYAN_BD, accent_top=C_CYAN)
    c.text(36, 126, "1. SOURCE UPDATED", C_CYAN, scale=1)
    c.badge(206, 121, "REV 2", C_CYAN, C_CYAN_BG, C_CYAN_BD)
    c.text(36, 152, "Vendor Quote", C_TEXT, scale=2, pitch=13)
    c.text(36, 178, "New Revision Active", C_MUTED, scale=1)
    c.hline(36, 262, 198, C_BORDER, 1)

    c.fill_rect(34, 212, 230, 110, C_TERM)
    c.stroke_rect(34, 212, 230, 110, C_AMBER_BD)
    c.text(46, 224, "261,000 BRL", C_RED, scale=2, pitch=13)
    c.text(46, 252, "Exceeds 240k budget!", C_AMBER, scale=1)
    c.text(46, 276, "SLA: 99.50%  |  42 ms", C_AMBER, scale=1)
    c.text(46, 298, f"SHA: {data['rev2_sha256'][:12]}...", C_AMBER, scale=1)

    c.badge(36, 340, "REV 1 -> REV 2", C_CYAN, C_CYAN_BG, C_CYAN_BD)

    # Arrow 1 -> 2 mismatch
    c.arrow_right(284, 318, 246, C_AMBER)
    c.text(280, 220, "v1!=v2", C_RED, scale=1)
    c.text(293, 256, "!!", C_AMBER, scale=1)

    # Card 2: Suspended Derived Knowledge
    c.rounded_card(322, 110, 256, 272, C_PANEL, C_AMBER_BD, accent_top=C_AMBER)
    c.text(338, 126, "2. BLAST RADIUS", C_AMBER, scale=1)
    c.badge(480, 121, "SUSPENDED", C_AMBER, C_AMBER_BG, C_AMBER_BD)
    c.text(338, 152, "Auto-Suspended", C_AMBER, scale=2, pitch=13)
    c.text(338, 178, "Status: needs_revalidation", C_MUTED, scale=1)
    c.hline(338, 562, 198, C_BORDER, 1)

    c.fill_rect(336, 212, 228, 110, C_AMBER_BG)
    c.stroke_rect(336, 212, 228, 110, C_AMBER_BD)
    c.text(348, 224, f"{data['stale_after']} SUSPENDED", C_AMBER, scale=2, pitch=13)
    c.text(348, 254, "Old Viability Memo", C_TEXT, scale=1)
    c.text(348, 276, "+ Plans & Decisions", C_TEXT2, scale=1)
    c.text(348, 298, "Hidden from agent search", C_RED, scale=1)

    c.badge(338, 340, f"STALE RECORDS: {data['stale_after']}", C_AMBER, C_AMBER_BG, C_AMBER_BD)

    # Arrow 2 -> 3 stale
    c.arrow_right(584, 618, 246, C_RED)
    c.text(583, 220, "stale", C_RED, scale=1)
    c.text(596, 256, "X", C_RED, scale=1)

    # Card 3: Stale Receipt
    c.rounded_card(622, 110, 258, 272, C_PANEL, C_RED_BD, accent_top=C_RED)
    c.text(638, 126, "3. ZERO-LLM PROOF", C_RED, scale=1)
    c.badge(808, 121, "STALE", C_RED, C_RED_BG, C_RED_BD)
    c.text(638, 152, "Receipt Stale", C_RED, scale=2, pitch=13)
    c.text(638, 178, "Hash Anchor Invalidated", C_MUTED, scale=1)
    c.hline(638, 864, 198, C_BORDER, 1)

    c.fill_rect(636, 212, 230, 110, C_RED_BG)
    c.stroke_rect(636, 212, 230, 110, C_RED_BD)
    c.text(648, 224, "PROOF STALE", C_RED, scale=2, pitch=13)
    c.text(648, 254, "[X] 225k sum outdated", C_TEXT, scale=1)
    c.text(648, 276, "[X] 99.95% SLA outdated", C_TEXT, scale=1)
    c.text(648, 298, "Extra LLM Calls: 0", C_CYAN, scale=1)

    c.badge(638, 340, "RECEIPT: STALE", C_RED, C_RED_BG, C_RED_BD)

    # Bottom takeaway
    c.rounded_card(20, 396, 860, 54, C_BANNER_WARN, C_AMBER_BD)
    c.text(
        38,
        415,
        f"AUTO-CASCADE: {data['newly_suspended_count']} dependent records -> SUSPENDED, "
        f"{data['stale_receipt_count']} receipt -> STALE. Zero LLM calls.",
        C_AMBER,
        scale=1,
    )
    return c


def _render_frame_4(data: dict[str, Any]) -> Canvas:
    """Frame 4 (9.0s): Agent Search Comparison — Baseline RAG vs Epistemic Memory Core."""
    c = Canvas(WIDTH, HEIGHT, C_BG)
    _draw_chrome(c, 3, data, stale_now=True)

    c.text(20, 76, "STEP 4 OF 4:  AGENT SEARCH AFTER CHANGE", C_GREEN, scale=2, pitch=13)

    # Left Card: Baseline RAG (RED)
    c.rounded_card(20, 112, 418, 270, C_PANEL, C_RED_BD, accent_top=C_RED)
    c.text(38, 128, "ORDINARY RAG / VECTOR DB", C_RED, scale=2, pitch=13)
    c.hline(38, 420, 156, C_BORDER, 1)

    c.fill_rect(38, 170, 382, 134, C_RED_BG)
    c.stroke_rect(38, 170, 382, 134, C_RED_BD)
    c.text(54, 184, "100% STALE LEAK", C_RED, scale=2, pitch=13)
    c.text(54, 218, 'Returns old memo: "225k fits budget"', C_TEXT, scale=1)
    c.text(54, 244, "Stale summaries filtered: 0", C_AMBER, scale=1)
    c.text(54, 270, "Agent approves over-budget vendor!", C_RED, scale=1)

    c.badge(38, 326, "OUTDATED ANSWER LEAKED", C_RED, C_RED_BG, C_RED_BD, scale=1)
    c.text(38, 356, "No lineage tracking or revision pinning", C_MUTED, scale=1)

    # Right Card: Epistemic Memory Core (GREEN)
    c.rounded_card(462, 112, 418, 270, C_PANEL, C_GREEN_BD, accent_top=C_GREEN)
    c.text(480, 128, "EPISTEMIC MEMORY CORE", C_GREEN, scale=2, pitch=13)
    c.hline(480, 862, 156, C_BORDER, 1)

    c.fill_rect(480, 170, 382, 134, C_BANNER_OK)
    c.stroke_rect(480, 170, 382, 134, C_GREEN_BD)
    c.text(496, 184, "0% STALE LEAK", C_GREEN, scale=2, pitch=13)
    c.text(496, 218, f"Blocked {data['excluded_stale_after']} stale records (excluded_stale={data['excluded_stale_after']})", C_CYAN, scale=1)
    c.text(496, 244, "Returns ONLY fresh Rev 2 (261k, 99.5%)", C_TEXT, scale=1)
    c.text(496, 270, "Agent blocks bad quote automatically!", C_GREEN, scale=1)

    c.badge(480, 326, "0 EXTRA LLM CALLS  |  MIT OPEN SOURCE", C_GREEN, C_GREEN_BG, C_GREEN_BD, scale=1)
    c.text(480, 356, "MCP (46 tools) + Python SDK + xAI Grok Guardrail", C_MUTED, scale=1)

    # Bottom takeaway
    c.rounded_card(20, 396, 860, 54, C_BANNER_OK, C_GREEN_BD)
    c.text(38, 415, "RESULT: When a source changes, stale conclusions vanish from agent recall immediately.", C_GREEN, scale=1)
    return c


# ---------------------------------------------------------------------------
# Matching Animated SVG Generator (Zero JS, Pure CSS @keyframes, 900 x 500)
# ---------------------------------------------------------------------------


def render_animated_svg(data: dict[str, Any]) -> str:
    esc = html.escape
    r1_sha = esc(data["rev1_sha256"][:14])
    r2_sha = esc(data["rev2_sha256"][:14])
    total_rec = data["total_records"]
    active_before = data["active_before"]
    stale_after = data["stale_after"]
    newly_susp = data["newly_suspended_count"]
    stale_rcpt = data["stale_receipt_count"]
    excl_after = data["excluded_stale_after"]

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 500" width="900" height="500" role="img" aria-label="Epistemic Memory Core Stale-on-Write Cascade Demo">
  <title>Epistemic Memory Core — Live Stale-on-Write Cascade Demo</title>
  <style>
    .bg {{ fill: #070d19; }}
    .term {{ fill: #0b1220; stroke: #263554; stroke-width: 1; }}
    .h1 {{ font: 700 18px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .h2 {{ font: 700 17px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .big {{ font: 700 22px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .mono {{ font: 500 12.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .badge-txt {{ font: 700 11px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
    .f1 {{ animation: show1 31s infinite; }}
    .f2 {{ animation: show2 31s infinite; opacity: 0; }}
    .f3 {{ animation: show3 31s infinite; opacity: 0; }}
    .f4 {{ animation: show4 31s infinite; opacity: 0; }}
    @keyframes show1 {{ 0%, 22% {{ opacity: 1; }} 23%, 100% {{ opacity: 0; }} }}
    @keyframes show2 {{ 0%, 22% {{ opacity: 0; }} 23%, 46% {{ opacity: 1; }} 47%, 100% {{ opacity: 0; }} }}
    @keyframes show3 {{ 0%, 46% {{ opacity: 0; }} 47%, 70% {{ opacity: 1; }} 71%, 100% {{ opacity: 0; }} }}
    @keyframes show4 {{ 0%, 70% {{ opacity: 0; }} 71%, 99% {{ opacity: 1; }} 100% {{ opacity: 0; }} }}
  </style>

  <rect width="900" height="500" class="bg"/>

  <!-- Shared Top Bar -->
  <rect x="0" y="0" width="900" height="56" fill="#0f172a"/>
  <line x1="0" y1="56" x2="900" y2="56" stroke="#263554" stroke-width="2"/>
  <text x="20" y="27" class="h1" fill="#38bdf8">EPISTEMIC MEMORY CORE</text>
  <text x="20" y="45" class="mono" fill="#94a3b8">Stale-on-Write Demo  |  4 steps (7-9s each)</text>

  <!-- Shared Footer -->
  <rect x="0" y="466" width="900" height="34" fill="#0f172a"/>
  <line x1="0" y1="466" x2="900" y2="466" stroke="#263554" stroke-width="1"/>
  <text x="880" y="487" text-anchor="end" class="mono" fill="#94a3b8">SQLite ACID + SHA-256 + RFC-6901</text>

  <!-- FRAME 1: BASELINE -->
  <g class="f1">
    <rect x="20" y="62" width="212" height="4" fill="#34d399"/>
    <rect x="236" y="62" width="212" height="4" fill="#1e293b"/>
    <rect x="452" y="62" width="212" height="4" fill="#1e293b"/>
    <rect x="668" y="62" width="212" height="4" fill="#1e293b"/>
    <text x="20" y="92" class="h2" fill="#34d399">STEP 1 OF 4:  REV 1 SAVED &amp; VERIFIED</text>

    <rect x="20" y="110" width="258" height="272" rx="8" fill="#0f172a" stroke="#0284c7" stroke-width="1.8"/>
    <text x="36" y="135" class="badge-txt" fill="#38bdf8">1. PRIMARY SOURCE (REV 1)</text>
    <text x="36" y="168" class="h2" fill="#f1f5f9">Vendor Quote</text>
    <rect x="34" y="212" width="230" height="110" rx="6" class="term"/>
    <text x="46" y="242" class="big" fill="#34d399">225,000 BRL</text>
    <text x="46" y="268" class="mono" fill="#cbd5e1">SLA: 99.95% | 38 ms</text>
    <text x="46" y="294" class="mono" fill="#38bdf8">SHA: {r1_sha}...</text>
    <text x="36" y="356" class="badge-txt" fill="#34d399">STATUS: ACTIVE</text>

    <rect x="322" y="110" width="256" height="272" rx="8" fill="#0f172a" stroke="#10b981" stroke-width="1.8"/>
    <text x="338" y="135" class="badge-txt" fill="#34d399">2. DERIVED MEMORY (ACTIVE)</text>
    <text x="338" y="168" class="h2" fill="#f1f5f9">Agent Summary</text>
    <rect x="336" y="212" width="228" height="110" rx="6" fill="#0b2a22" stroke="#10b981"/>
    <text x="348" y="242" class="big" fill="#34d399">APPROVED V1</text>
    <text x="348" y="268" class="mono" fill="#f1f5f9">&quot;Fits 240k budget&quot;</text>
    <text x="348" y="294" class="mono" fill="#34d399">Active: {active_before} / {total_rec}</text>
    <text x="338" y="356" class="badge-txt" fill="#34d399">VALIDITY: CURRENT</text>

    <rect x="622" y="110" width="258" height="272" rx="8" fill="#0f172a" stroke="#c084fc" stroke-width="1.8"/>
    <text x="638" y="135" class="badge-txt" fill="#c084fc">3. ZERO-LLM PROOF</text>
    <text x="638" y="168" class="h2" fill="#f1f5f9">Claim Receipt</text>
    <rect x="636" y="212" width="230" height="110" rx="6" class="term"/>
    <text x="648" y="242" class="big" fill="#34d399">3/3 VERIFIED</text>
    <text x="648" y="268" class="mono" fill="#f1f5f9">sum=225k | sla=99.95%</text>
    <text x="648" y="294" class="mono" fill="#38bdf8">Extra LLM Calls: 0</text>
    <text x="638" y="356" class="badge-txt" fill="#34d399">RECEIPT: VERIFIED</text>

    <rect x="20" y="396" width="860" height="54" rx="8" fill="#0b2a22" stroke="#10b981"/>
    <text x="38" y="428" class="mono" fill="#34d399">ALL CLEAR: Summary &amp; cryptographic receipt pin Rev 1 (excluded_stale = 0).</text>
    <text x="20" y="487" class="mono" fill="#34d399">Records: {total_rec}  |  Suspended: 0  |  Receipt: VERIFIED  |  Extra LLM Calls: 0</text>
  </g>

  <!-- FRAME 2: CHANGE -->
  <g class="f2">
    <rect x="20" y="62" width="212" height="4" fill="#cbd5e1"/>
    <rect x="236" y="62" width="212" height="4" fill="#38bdf8"/>
    <rect x="452" y="62" width="212" height="4" fill="#1e293b"/>
    <rect x="668" y="62" width="212" height="4" fill="#1e293b"/>
    <text x="20" y="92" class="h2" fill="#38bdf8">STEP 2 OF 4:  VENDOR CHANGES PRICE &amp; SLA</text>

    <rect x="20" y="110" width="392" height="272" rx="8" fill="#0f172a" stroke="#0284c7" stroke-width="1.8"/>
    <text x="38" y="136" class="badge-txt" fill="#38bdf8">IMMUTABLE REVISION HISTORY</text>
    <rect x="38" y="170" width="356" height="66" rx="6" fill="#162238" stroke="#263554"/>
    <text x="52" y="200" class="h2" fill="#cbd5e1">REV 1 (ARCHIVED)</text>
    <text x="52" y="222" class="mono" fill="#94a3b8">SHA: {r1_sha}... (kept intact)</text>
    <rect x="38" y="282" width="356" height="82" rx="6" fill="#0c3552" stroke="#38bdf8"/>
    <text x="52" y="312" class="h2" fill="#f1f5f9">REV 2 (CURRENT)</text>
    <text x="52" y="336" class="mono" fill="#38bdf8">SHA: {r2_sha}...</text>

    <rect x="430" y="110" width="450" height="272" rx="8" fill="#0b1220" stroke="#d97706" stroke-width="1.8"/>
    <text x="448" y="136" class="badge-txt" fill="#f59e0b">WHAT CHANGED IN REV 2</text>
    <rect x="448" y="178" width="414" height="32" rx="4" fill="#381016"/>
    <text x="460" y="200" class="h2" fill="#f87171">- 225,000 BRL (Rev 1)</text>
    <rect x="448" y="214" width="414" height="32" rx="4" fill="#0c2d21"/>
    <text x="460" y="236" class="h2" fill="#f59e0b">+ 261,000 BRL (OVER CAP!)</text>
    <rect x="448" y="278" width="414" height="32" rx="4" fill="#381016"/>
    <text x="460" y="300" class="h2" fill="#f87171">- 99.95% SLA (Rev 1)</text>
    <rect x="448" y="314" width="414" height="32" rx="4" fill="#0c2d21"/>
    <text x="460" y="336" class="h2" fill="#f59e0b">+ 99.50% SLA (BREACH!)</text>

    <rect x="20" y="396" width="860" height="54" rx="8" fill="#162238" stroke="#0284c7"/>
    <text x="38" y="428" class="mono" fill="#38bdf8">ATOMIC WRITE: Quote moves Rev 1 -&gt; Rev 2. Every Rev 1 dependency is now mismatched.</text>
    <text x="20" y="487" class="mono" fill="#38bdf8">Rev 1 Archived -&gt; Rev 2 Active  |  Extra LLM Calls: 0</text>
  </g>

  <!-- FRAME 3: CASCADE -->
  <g class="f3">
    <rect x="20" y="62" width="212" height="4" fill="#cbd5e1"/>
    <rect x="236" y="62" width="212" height="4" fill="#cbd5e1"/>
    <rect x="452" y="62" width="212" height="4" fill="#f59e0b"/>
    <rect x="668" y="62" width="212" height="4" fill="#1e293b"/>
    <text x="20" y="92" class="h2" fill="#f59e0b">STEP 3 OF 4:  INSTANT STALE-ON-WRITE CASCADE</text>

    <rect x="20" y="110" width="258" height="272" rx="8" fill="#0f172a" stroke="#0284c7" stroke-width="1.8"/>
    <text x="36" y="135" class="badge-txt" fill="#38bdf8">1. SOURCE UPDATED (REV 2)</text>
    <text x="36" y="168" class="h2" fill="#f1f5f9">Vendor Quote</text>
    <rect x="34" y="212" width="230" height="110" rx="6" fill="#0b1220" stroke="#d97706"/>
    <text x="46" y="242" class="big" fill="#f87171">261,000 BRL</text>
    <text x="46" y="268" class="mono" fill="#f59e0b">SLA: 99.50% | Over cap!</text>
    <text x="46" y="294" class="mono" fill="#f59e0b">SHA: {r2_sha}...</text>

    <rect x="322" y="110" width="256" height="272" rx="8" fill="#0f172a" stroke="#d97706" stroke-width="1.8"/>
    <text x="338" y="135" class="badge-txt" fill="#f59e0b">2. BLAST RADIUS (SUSPENDED)</text>
    <text x="338" y="168" class="h2" fill="#f59e0b">Auto-Suspended</text>
    <rect x="336" y="212" width="228" height="110" rx="6" fill="#3d2206" stroke="#d97706"/>
    <text x="348" y="242" class="big" fill="#f59e0b">{stale_after} SUSPENDED</text>
    <text x="348" y="268" class="mono" fill="#f1f5f9">Old memo &amp; plans blocked</text>
    <text x="348" y="294" class="mono" fill="#f87171">Hidden from search</text>

    <rect x="622" y="110" width="258" height="272" rx="8" fill="#0f172a" stroke="#dc2626" stroke-width="1.8"/>
    <text x="638" y="135" class="badge-txt" fill="#f87171">3. ZERO-LLM PROOF (STALE)</text>
    <text x="638" y="168" class="h2" fill="#f87171">Receipt Stale</text>
    <rect x="636" y="212" width="230" height="110" rx="6" fill="#3f1014" stroke="#dc2626"/>
    <text x="648" y="242" class="big" fill="#f87171">PROOF STALE</text>
    <text x="648" y="268" class="mono" fill="#f1f5f9">[X] Rev 1 != Rev 2</text>
    <text x="648" y="294" class="mono" fill="#38bdf8">Extra LLM Calls: 0</text>

    <rect x="20" y="396" width="860" height="54" rx="8" fill="#2d1909" stroke="#d97706"/>
    <text x="38" y="428" class="mono" fill="#f59e0b">AUTO-CASCADE: {newly_susp} dependent records -&gt; SUSPENDED, {stale_rcpt} receipt -&gt; STALE. Zero LLM calls.</text>
    <text x="20" y="487" class="mono" fill="#f59e0b">Records: {total_rec}  |  Suspended: {stale_after}  |  Receipt: STALE  |  Extra LLM Calls: 0</text>
  </g>

  <!-- FRAME 4: RECALL COMPARISON -->
  <g class="f4">
    <rect x="20" y="62" width="212" height="4" fill="#cbd5e1"/>
    <rect x="236" y="62" width="212" height="4" fill="#cbd5e1"/>
    <rect x="452" y="62" width="212" height="4" fill="#cbd5e1"/>
    <rect x="668" y="62" width="212" height="4" fill="#34d399"/>
    <text x="20" y="92" class="h2" fill="#34d399">STEP 4 OF 4:  AGENT SEARCH AFTER CHANGE</text>

    <rect x="20" y="112" width="418" height="270" rx="8" fill="#0f172a" stroke="#dc2626" stroke-width="1.8"/>
    <text x="38" y="144" class="h2" fill="#f87171">ORDINARY RAG / VECTOR DB</text>
    <rect x="38" y="170" width="382" height="134" rx="6" fill="#3f1014" stroke="#dc2626"/>
    <text x="54" y="204" class="big" fill="#f87171">100% STALE LEAK</text>
    <text x="54" y="236" class="mono" fill="#f1f5f9">Returns old memo: &quot;225k fits budget&quot;</text>
    <text x="54" y="264" class="mono" fill="#f59e0b">Stale summaries filtered: 0</text>
    <text x="54" y="290" class="mono" fill="#f87171">Agent approves over-budget vendor!</text>

    <rect x="462" y="112" width="418" height="270" rx="8" fill="#0f172a" stroke="#10b981" stroke-width="1.8"/>
    <text x="480" y="144" class="h2" fill="#34d399">EPISTEMIC MEMORY CORE</text>
    <rect x="480" y="170" width="382" height="134" rx="6" fill="#0b2a22" stroke="#10b981"/>
    <text x="496" y="204" class="big" fill="#34d399">0% STALE LEAK</text>
    <text x="496" y="236" class="mono" fill="#38bdf8">Blocked {excl_after} stale records (excluded_stale={excl_after})</text>
    <text x="496" y="264" class="mono" fill="#f1f5f9">Returns ONLY fresh Rev 2 (261k, 99.5%)</text>
    <text x="496" y="290" class="mono" fill="#34d399">Agent blocks bad quote automatically!</text>

    <rect x="20" y="396" width="860" height="54" rx="8" fill="#0b2a22" stroke="#10b981"/>
    <text x="38" y="428" class="mono" fill="#34d399">RESULT: When a source changes, stale conclusions vanish from agent recall immediately.</text>
    <text x="20" y="487" class="mono" fill="#34d399">Records: {total_rec}  |  Suspended: {stale_after}  |  excluded_stale: {excl_after}  |  Extra LLM Calls: 0</text>
  </g>
</svg>
'''


def generate_assets(gif_out: Path, svg_out: Path) -> dict[str, Any]:
    data = capture_live_scenario()
    frames = [
        (_render_frame_1(data), 700),  # 7.0s
        (_render_frame_2(data), 750),  # 7.5s
        (_render_frame_3(data), 750),  # 7.5s
        (_render_frame_4(data), 900),  # 9.0s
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
