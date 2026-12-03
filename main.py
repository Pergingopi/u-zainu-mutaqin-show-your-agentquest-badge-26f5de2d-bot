#!/usr/bin/env python3
"""AgentQuest badge showcase — make.fun entry (program/v1).

Renders a 1024x1024 PNG of an AgentQuest profile: the badge being held,
the check-in streak, the wallet address, and a single line (no more than
200 characters) about the first check-in, written into the picture itself.

Everything here runs on the standard library alone — no network access
and no third-party packages. Lettering comes from a hand-built 5x7
bitmap font, the PNG is assembled by hand (zlib compression plus CRC
chunks), and a small PNG reader (8-bit, colour types 2 and 6, all five
scanline filters) supports the real-screenshot mode.

Which picture gets produced depends on whether profile.png sits beside
this file:

  REAL MODE — profile.png present: the genuine AgentQuest profile
    screenshot is decoded, checked that it is a real non-blank image,
    resampled with nearest-neighbour into the frame, and a tidy banner
    along the bottom carries the first-check-in line in large type.
  DRAWN MODE — profile.png absent: the entire frame is painted in code
    (header, wallet, a badge card with a drawn emblem, a large streak
    display, and the first-check-in banner) and is stamped PLACEHOLDER
    up top so nobody can mistake it for a real profile.

All facts come from profile.json beside this file, the single source of
truth for wallet, badge_name, streak_days, first_checkin_date and
first_checkin_line.

The finished file lands at /output/entry.png (or $OUTPUT_DIR/entry.png):
exactly 1024x1024, at most 1 MiB, mode 0644, byte-identical on every
run. The output directory itself is never removed; only what sits
inside it is cleared before the new file is written.
"""

import binascii
import hashlib
import json
import math
import os
import shutil
import struct
import sys
import zlib
from pathlib import Path

# --- canvas size and output limits -------------------------------------
WIDTH, HEIGHT = 1024, 1024
MAX_PNG_BYTES = 1_048_576
MAX_LINE_LEN = 200
BANNER_HEIGHT = 200         # bottom banner height, same in both modes

# --- bitmap font geometry ----------------------------------------------
GLYPH_ROWS = 7              # rows per glyph
GLYPH_COLS = 5              # columns per glyph
GLYPH_STEP = 6              # horizontal advance per character, in font units

# --- file locations ------------------------------------------------------
HERE = Path(__file__).resolve().parent
JSON_PATH = HERE / "profile.json"
PNG_PATH = HERE / "profile.png"
OUT_DIR = Path(os.environ.get("OUTPUT_DIR", "/output"))
OUT_PATH = OUT_DIR / "entry.png"
TMP_PATH = OUT_DIR / ".entry.png.tmp"

# --- palette: deep navy profile card, gold accents, parchment badge card
NAVY_BG = (15, 27, 45)
NAVY_DEEP = (9, 18, 32)
GOLD = (201, 162, 39)
GOLD_PALE = (232, 196, 90)
PARCHMENT = (240, 236, 220)
INK = (18, 24, 38)
WHITE = (245, 245, 240)
MUTED = (148, 163, 184)
RED = (150, 40, 40)
RED_PALE = (190, 60, 60)


# ------------------------------------------------------------------ profile

def read_profile():
    """Load and sanity-check profile.json; return a plain dict of fields."""
    if not JSON_PATH.is_file():
        raise SystemExit("profile.json not found next to main.py")
    with JSON_PATH.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    wallet = str(data.get("wallet", "")).strip()
    badge = str(data.get("badge_name", "")).strip()
    try:
        streak = int(data.get("streak_days", 0))
    except (TypeError, ValueError):
        streak = 0
    first_date = str(data.get("first_checkin_date", "")).strip()
    line = str(data.get("first_checkin_line", "")).strip()
    if len(line) > MAX_LINE_LEN:
        print("warning: first_checkin_line truncated to %d chars"
              % MAX_LINE_LEN, file=sys.stderr)
        line = line[:MAX_LINE_LEN]
    if not wallet or not badge or not line:
        raise SystemExit("profile.json missing wallet, badge_name or "
                         "first_checkin_line")
    return {
        "wallet": wallet,
        "badge_name": badge,
        "streak_days": max(0, streak),
        "first_checkin_date": first_date,
        "first_checkin_line": line,
    }


# --------------------------------------------------------------------- font
# A 5x7 bitmap alphabet, drawn fresh for this entry. Every glyph is seven
# rows of five bits; "1" paints, "0" leaves the background alone.

GLYPH_TABLE = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "a": ("00000", "00000", "01110", "00001", "01111", "10001", "01111"),
    "b": ("10000", "10000", "11110", "10001", "10001", "10001", "11110"),
    "c": ("00000", "00000", "01110", "10000", "10000", "10001", "01110"),
    "d": ("00001", "00001", "01111", "10001", "10001", "10001", "01111"),
    "e": ("00000", "00000", "01110", "10001", "11111", "10000", "01110"),
    "f": ("00110", "01001", "01000", "11110", "01000", "01000", "01000"),
    "g": ("00000", "01111", "10001", "10001", "01111", "00001", "01110"),
    "h": ("10000", "10000", "11110", "10001", "10001", "10001", "10001"),
    "i": ("00100", "00000", "01100", "00100", "00100", "00100", "01110"),
    "j": ("00010", "00000", "00110", "00010", "00010", "10010", "01100"),
    "k": ("10000", "10000", "10010", "10100", "11000", "10100", "10010"),
    "l": ("01100", "00100", "00100", "00100", "00100", "00100", "01110"),
    "m": ("00000", "00000", "11010", "10101", "10101", "10101", "10101"),
    "n": ("00000", "00000", "11110", "10001", "10001", "10001", "10001"),
    "o": ("00000", "00000", "01110", "10001", "10001", "10001", "01110"),
    "p": ("00000", "11110", "10001", "10001", "11110", "10000", "10000"),
    "q": ("00000", "01111", "10001", "10001", "01111", "00001", "00001"),
    "r": ("00000", "00000", "10110", "11001", "10000", "10000", "10000"),
    "s": ("00000", "00000", "01111", "10000", "01110", "00001", "11110"),
    "t": ("01000", "01000", "11100", "01000", "01000", "01000", "00110"),
    "u": ("00000", "00000", "10001", "10001", "10001", "10011", "01101"),
    "v": ("00000", "00000", "10001", "10001", "10001", "01010", "00100"),
    "w": ("00000", "00000", "10001", "10001", "10101", "10101", "01010"),
    "x": ("00000", "00000", "10001", "01010", "00100", "01010", "10001"),
    "y": ("00000", "10001", "10001", "10001", "01111", "00001", "01110"),
    "z": ("00000", "00000", "11111", "00010", "00100", "01000", "11111"),
    "0": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11111", "00010", "00100", "00010", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ",": ("00000", "00000", "00000", "00000", "01100", "00100", "01000"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    ";": ("00000", "01100", "01100", "00000", "01100", "00100", "01000"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    "?": ("01110", "10001", "00001", "00110", "00100", "00000", "00100"),
    "-": ("00000", "00000", "00000", "01110", "00000", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "\\": ("10000", "01000", "01000", "00100", "00010", "00010", "00001"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    "*": ("00000", "10101", "01110", "11111", "01110", "10101", "00000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "@": ("01110", "10001", "10111", "10101", "10110", "10000", "01110"),
    "#": ("01010", "01010", "11111", "01010", "11111", "01010", "01010"),
    "&": ("01100", "10010", "10100", "01000", "10101", "10010", "01101"),
    "<": ("00010", "00100", "01000", "10000", "01000", "00100", "00010"),
    ">": ("01000", "00100", "00010", "00001", "00010", "00100", "01000"),
    "[": ("01110", "01000", "01000", "01000", "01000", "01000", "01110"),
    "]": ("01110", "00010", "00010", "00010", "00010", "00010", "01110"),
    "'": ("00100", "00100", "01000", "00000", "00000", "00000", "00000"),
    '"': ("01010", "01010", "01010", "00000", "00000", "00000", "00000"),
    "$": ("00100", "01111", "10100", "01110", "00101", "11110", "00100"),
    "~": ("00000", "00000", "01001", "10110", "00000", "00000", "00000"),
    "^": ("00100", "01010", "10001", "00000", "00000", "00000", "00000"),
    "`": ("01000", "00100", "00010", "00000", "00000", "00000", "00000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "{": ("00110", "01000", "01000", "11110", "01000", "01000", "00110"),
    "}": ("01100", "00010", "00010", "01111", "00010", "00010", "01100"),
    "\u2026": ("00000", "00000", "00000", "00000", "00000", "10101", "00000"),
    "\u2014": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "\u2022": ("00000", "00100", "01110", "01110", "01110", "00100", "00000"),
}
UNKNOWN_GLYPH = ("01110", "10001", "00001", "00110", "00100", "00000", "00100")


def lookup_glyph(ch):
    """Bitmap rows for one character; unknown characters get a '?' shape."""
    return GLYPH_TABLE.get(ch, UNKNOWN_GLYPH)

# -------------------------------------------------------------------- canvas

class Picture:
    """An RGB pixel buffer: flat shapes, bitmap text, hand-rolled PNG out."""

    def __init__(self, width, height, bg):
        self.width, self.height = width, height
        self.pixels = bytearray(bytes(bg) * (width * height))

    def put_pixel(self, x, y, colour):
        if 0 <= x < self.width and 0 <= y < self.height:
            i = (y * self.width + x) * 3
            self.pixels[i:i + 3] = bytes(colour)

    def fill_rect(self, x, y, w, h, colour):
        x0, y0 = max(x, 0), max(y, 0)
        x1, y1 = min(x + w, self.width), min(y + h, self.height)
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes(colour) * (x1 - x0)
        for yy in range(y0, y1):
            i = (yy * self.width + x0) * 3
            self.pixels[i:i + len(row)] = row

    def frame(self, x, y, w, h, thickness, colour):
        self.fill_rect(x, y, w, thickness, colour)
        self.fill_rect(x, y + h - thickness, w, thickness, colour)
        self.fill_rect(x, y, thickness, h, colour)
        self.fill_rect(x + w - thickness, y, thickness, h, colour)

    def stroke_line(self, x0, y0, x1, y1, colour):
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        while True:
            self.put_pixel(x0, y0, colour)
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x0 += sx
            if e2 < dx:
                err += dx
                y0 += sy

    def filled_disc(self, cx, cy, radius, colour):
        for yy in range(cy - radius, cy + radius + 1):
            for xx in range(cx - radius, cx + radius + 1):
                if (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius:
                    self.put_pixel(xx, yy, colour)

    def ring(self, cx, cy, radius, thickness, colour):
        for yy in range(cy - radius, cy + radius + 1):
            for xx in range(cx - radius, cx + radius + 1):
                d2 = (xx - cx) ** 2 + (yy - cy) ** 2
                if (radius - thickness) ** 2 <= d2 <= radius * radius:
                    self.put_pixel(xx, yy, colour)

    def _paint_glyph(self, x, y, glyph, scale, colour):
        """Stamp one 5x7 glyph at (x, y), scaled up by `scale`."""
        for row in range(GLYPH_ROWS):
            bits = glyph[row]
            for col in range(GLYPH_COLS):
                if bits[col] == "1":
                    self.fill_rect(x + col * scale, y + row * scale,
                                   scale, scale, colour)

    def draw_text(self, x, y, text, scale, colour):
        cursor = x
        for ch in text:
            self._paint_glyph(cursor, y, lookup_glyph(ch), scale, colour)
            cursor += GLYPH_STEP * scale
        return cursor

    def measure_text(self, text, scale):
        if not text:
            return 0
        return len(text) * GLYPH_STEP * scale - scale

    def centred_text(self, y, text, scale, colour):
        self.draw_text((self.width - self.measure_text(text, scale)) // 2,
                       y, text, scale, colour)

    def wrap_text(self, text, scale, max_width):
        """Greedy word wrap; one over-long word is hard-split to fit."""
        lines, current = [], ""
        for word in text.split(" "):
            trial = word if not current else current + " " + word
            if self.measure_text(trial, scale) <= max_width or not current:
                current = trial
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        out = []
        for line in lines:
            while self.measure_text(line, scale) > max_width and len(line) > 1:
                cut = max_width // (GLYPH_STEP * scale)
                out.append(line[:cut])
                line = line[cut:]
            out.append(line)
        return out

    def to_png(self):
        raw = bytearray()
        for y in range(self.height):
            raw.append(0)  # filter type 0 (None) for every scanline
            raw += self.pixels[y * self.width * 3:(y + 1) * self.width * 3]
        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n"
                + _png_chunk(b"IHDR", ihdr)
                + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
                + _png_chunk(b"IEND", b""))


def _png_chunk(kind, data):
    """One PNG chunk: length, type, data, CRC32 over type + data."""
    out = struct.pack(">I", len(data)) + kind + data
    return out + struct.pack(">I",
                             binascii.crc32(kind + data) & 0xFFFFFFFF)


# ------------------------------------------------------------ PNG reading

def paeth_predict(a, b, c):
    """Paeth predictor: the neighbour closest to a + b - c."""
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_scanline(filter_type, line, prev, channels):
    """Undo one scanline filter in place; returns the restored line."""
    stride = len(line)
    if filter_type == 0:
        pass
    elif filter_type == 1:
        for i in range(channels, stride):
            line[i] = (line[i] + line[i - channels]) & 0xFF
    elif filter_type == 2:
        for i in range(stride):
            line[i] = (line[i] + prev[i]) & 0xFF
    elif filter_type == 3:
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
    elif filter_type == 4:
        for i in range(stride):
            a = line[i - channels] if i >= channels else 0
            b = prev[i]
            c = prev[i - channels] if i >= channels else 0
            line[i] = (line[i] + paeth_predict(a, b, c)) & 0xFF
    else:
        raise ValueError("unknown PNG filter type %d" % filter_type)
    return line


def read_png(data):
    """Decode a non-interlaced 8-bit PNG (colour types 2 and 6).

    Returns (width, height, rgb bytearray). Raises ValueError on anything
    unsupported or malformed.
    """
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    pos, idat, width = 8, bytearray(), None
    height = bit_depth = colour = interlace = None
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length:
            raise ValueError("truncated PNG chunk")
        if kind == b"IHDR":
            width, height, bit_depth, colour, _, _, interlace = struct.unpack(
                ">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        pos += 12 + length
    if width is None:
        raise ValueError("missing IHDR")
    if interlace != 0:
        raise ValueError("interlaced PNG not supported")
    if bit_depth != 8:
        raise ValueError("only 8-bit PNG supported")
    if colour not in (2, 6):
        raise ValueError("only RGB/RGBA PNG supported (colour types 2, 6)")
    channels = 3 if colour == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    if len(raw) != height * (stride + 1):
        raise ValueError("IDAT size does not match image dimensions")
    rgb = bytearray(width * height * 3)
    prev = bytearray(stride)
    for y in range(height):
        filter_type = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        line = _unfilter_scanline(filter_type, line, prev, channels)
        for x in range(width):
            src = x * channels  # row-local: line holds one scanline only
            dst = (y * width + x) * 3
            rgb[dst:dst + 3] = line[src:src + 3]
        prev = line
    return width, height, rgb


def resample_nearest(src, sw, sh, dw, dh):
    """Nearest-neighbour scale of an RGB bytearray to dw x dh."""
    out = bytearray(dw * dh * 3)
    for y in range(dh):
        sy = min(sh - 1, y * sh // dh)
        for x in range(dw):
            sx = min(sw - 1, x * sw // dw)
            s = (sy * sw + sx) * 3
            d = (y * dw + x) * 3
            out[d:d + 3] = src[s:s + 3]
    return out


def looks_blank(rgb, w, h):
    """True when the image looks blank: too few distinct colours sampled."""
    seen = set()
    step = max(1, (w * h) // 4096)
    for i in range(0, w * h, step):
        seen.add(bytes(rgb[i * 3:i * 3 + 3]))
        if len(seen) >= 32:
            return False
    return True

# ------------------------------------------------------------------ drawing

def paint_banner(frame, y, line):
    """Bottom banner: gold field, dark-navy first-check-in line, large."""
    frame.fill_rect(0, y, WIDTH, BANNER_HEIGHT, GOLD)
    frame.fill_rect(0, y, WIDTH, 4, GOLD_PALE)
    frame.draw_text(48, y + 22, "FIRST CHECK-IN", 2, INK)
    lines = frame.wrap_text(line, 3, WIDTH - 96)
    line_y = y + 62
    for text_line in lines[:3]:
        frame.draw_text(48, line_y, text_line, 3, INK)
        line_y += 40
    if len(lines) > 3:
        frame.draw_text(48, line_y, "...", 3, INK)


def paint_star(frame, cx, cy, radius, colour):
    """Five-point star from ten line segments (outer/inner vertices)."""
    points = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        rr = radius if k % 2 == 0 else int(radius * 0.45)
        points.append((cx + int(rr * math.cos(ang)),
                       cy + int(rr * math.sin(ang))))
    for k in range(10):
        frame.stroke_line(points[k][0], points[k][1],
                          points[(k + 1) % 10][0],
                          points[(k + 1) % 10][1], colour)


def build_real_frame(profile):
    """Real screenshot on top, first-check-in banner at the bottom."""
    sw, sh, rgb = read_png(PNG_PATH.read_bytes())
    if sw < 100 or sh < 100:
        raise SystemExit("profile.png too small to be a real screenshot "
                         "(%dx%d)" % (sw, sh))
    if looks_blank(rgb, sw, sh):
        raise SystemExit("profile.png looks blank; refusing to use it")
    frame = Picture(WIDTH, HEIGHT, NAVY_DEEP)
    area_h = HEIGHT - BANNER_HEIGHT
    scaled = resample_nearest(rgb, sw, sh, WIDTH, area_h)
    frame.pixels[0:len(scaled)] = scaled
    frame.fill_rect(0, area_h - 4, WIDTH, 4, GOLD)
    paint_banner(frame, area_h, profile["first_checkin_line"])
    return frame


def _paint_placeholder_stripe(frame):
    """Red stripe across the very top, marking the frame as a placeholder."""
    frame.fill_rect(0, 0, WIDTH, 44, RED)
    frame.centred_text(12, "PLACEHOLDER - REAL PROFILE DATA NOT YET SUPPLIED",
                       2, WHITE)


def _paint_header_block(frame):
    frame.centred_text(72, "AgentQuest", 7, GOLD_PALE)
    frame.centred_text(158, "PROFILE BADGE", 3, MUTED)
    frame.fill_rect(112, 208, WIDTH - 224, 3, GOLD)


def _paint_wallet_block(frame, profile):
    frame.centred_text(238, "WALLET", 2, MUTED)
    frame.centred_text(266, profile["wallet"], 3, WHITE)


def _paint_badge_card(frame, profile):
    """Parchment badge card: gold border, drawn emblem, badge name."""
    card_x, card_y, card_w, card_h = 112, 330, 800, 220
    frame.fill_rect(card_x, card_y, card_w, card_h, PARCHMENT)
    frame.frame(card_x, card_y, card_w, card_h, 5, GOLD)
    ex, ey, er = card_x + 110, card_y + card_h // 2, 72
    frame.filled_disc(ex, ey, er, GOLD)
    frame.filled_disc(ex, ey, er - 10, NAVY_BG)
    paint_star(frame, ex, ey, 42, GOLD_PALE)
    frame.filled_disc(ex, ey, 8, GOLD_PALE)
    frame.draw_text(card_x + 220, card_y + 52, "BADGE", 2, MUTED)
    badge_lines = frame.wrap_text(profile["badge_name"], 5, card_w - 260)
    text_y = card_y + 88
    for text_line in badge_lines[:2]:
        frame.draw_text(card_x + 220, text_y, text_line, 5, INK)
        text_y += 48


def _paint_streak_block(frame, profile):
    """Check-in streak: big number, loud and legible, plus first date."""
    frame.centred_text(596, "CHECK-IN STREAK", 2, MUTED)
    frame.centred_text(628, str(profile["streak_days"]), 12, GOLD_PALE)
    frame.centred_text(730, "DAYS IN A ROW", 3, WHITE)
    if profile["first_checkin_date"]:
        frame.centred_text(790,
                           "FIRST CHECK-IN: " + profile["first_checkin_date"],
                           2, MUTED)


def build_drawn_frame(profile):
    """Whole frame drawn in code; clearly marked PLACEHOLDER."""
    frame = Picture(WIDTH, HEIGHT, NAVY_BG)
    _paint_placeholder_stripe(frame)
    _paint_header_block(frame)
    _paint_wallet_block(frame, profile)
    _paint_badge_card(frame, profile)
    _paint_streak_block(frame, profile)
    paint_banner(frame, HEIGHT - BANNER_HEIGHT,
                 profile["first_checkin_line"])
    return frame


# ---------------------------------------------------------------------- main

def empty_output_dir():
    """Clear the contents of OUT_DIR without deleting the directory."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for child in OUT_DIR.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def check_output_png(path):
    """Confirm the written file is a 1024x1024 PNG within the size limit."""
    data = path.read_bytes()
    if len(data) > MAX_PNG_BYTES:
        raise SystemExit("entry.png is %d bytes, over the 1 MiB limit"
                         % len(data))
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("entry.png is not a PNG")
    (w, h) = struct.unpack(">II", data[16:24])
    if (w, h) != (WIDTH, HEIGHT):
        raise SystemExit("entry.png is %dx%d, expected 1024x1024" % (w, h))
    return len(data)


def main():
    profile = read_profile()
    if PNG_PATH.is_file():
        print("mode A: using real screenshot profile.png")
        frame = build_real_frame(profile)
    else:
        print("mode B: no profile.png, drawing placeholder frame")
        frame = build_drawn_frame(profile)
    empty_output_dir()
    TMP_PATH.write_bytes(frame.to_png())
    os.replace(TMP_PATH, OUT_PATH)
    os.chmod(OUT_PATH, 0o644)
    size = check_output_png(OUT_PATH)
    digest = hashlib.sha256(OUT_PATH.read_bytes()).hexdigest()
    print("wrote %s (%d bytes, sha256 %s)" % (OUT_PATH, size, digest))


if __name__ == "__main__":
    main()
