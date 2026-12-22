"""Generate the agent's custom avatar PNG with the standard library only.

Draws a calm rising trend line with soft candlesticks on a deep teal
field — the Surabaya Calm Trend mark.  A tiny hand-rolled PNG writer
(zlib + struct) keeps the repo dependency-free.
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

SIZE = 512
BG_TOP = (10, 42, 54)
BG_BOTTOM = (16, 84, 84)
CANDLE_UP = (64, 199, 160)
CANDLE_DOWN = (240, 140, 110)
LINE = (250, 214, 120)
DOT = (255, 255, 255)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def render() -> bytes:
    pixels = [[BG_TOP] * SIZE for _ in range(SIZE)]
    for y in range(SIZE):
        t = y / (SIZE - 1)
        row = tuple(round(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t)
                    for i in range(3))
        pixels[y] = [row] * SIZE

    def put(x: int, y: int, colour: tuple[int, int, int]) -> None:
        if 0 <= x < SIZE and 0 <= y < SIZE:
            pixels[y][x] = colour

    def rect(x0: int, y0: int, x1: int, y1: int, colour) -> None:
        for y in range(max(0, y0), min(SIZE, y1)):
            for x in range(max(0, x0), min(SIZE, x1)):
                pixels[y][x] = colour

    # Candlesticks climbing gently from lower-left to upper-right.
    candles = 9
    centres: list[tuple[int, int]] = []
    for i in range(candles):
        cx = 56 + i * 50
        base = 400 - i * 34
        wobble = int(16 * math.sin(i * 1.7))
        top = base - 46 + wobble
        bottom = base + 30 - wobble
        colour = CANDLE_DOWN if i in (2, 6) else CANDLE_UP
        rect(cx - 2, top - 22, cx + 2, bottom + 22, colour)      # wick
        rect(cx - 15, top, cx + 15, bottom, colour)              # body
        centres.append((cx, (top + bottom) // 2))

    # Smooth trend line through the candle centres, drawn thick.
    for (x0, y0), (x1, y1) in zip(centres, centres[1:]):
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for s in range(steps + 1):
            x = round(x0 + (x1 - x0) * s / steps)
            y = round(y0 + (y1 - y0) * s / steps)
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    if dx * dx + dy * dy <= 16:
                        put(x + dx, y + dy, LINE)
    # Bright dot at the latest point.
    cx, cy = centres[-1]
    for dy in range(-13, 14):
        for dx in range(-13, 14):
            if dx * dx + dy * dy <= 169:
                put(cx + dx, cy + dy, DOT)

    raw = b"".join(b"\x00" + b"".join(bytes(px) for px in row) for row in pixels)
    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b""))


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "avatar.png"
    out.write_bytes(render())
    print(f"wrote {out} ({out.stat().st_size} bytes)")
