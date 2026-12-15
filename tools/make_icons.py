#!/usr/bin/env python3
"""Render the app icons as PNG without third-party libraries (ring + check mark on a gradient)."""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "docs" / "icons"
TOP, BOTTOM = (0x29, 0xB5, 0xE8), (0x11, 0x56, 0x7F)
SIZES = {"icon-512.png": 512, "icon-192.png": 192, "apple-touch-icon.png": 180, "icon-32.png": 32}


def _seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _coverage(distance):
    return max(0.0, min(1.0, 0.5 - distance))


def render(size: int) -> bytes:
    s = float(size)
    cx = cy = s / 2
    radius, ring = 0.30 * s, 0.065 * s
    a, b, c = (0.37 * s, 0.52 * s), (0.465 * s, 0.615 * s), (0.65 * s, 0.405 * s)
    stroke = 0.07 * s
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # PNG filter type: none
        for x in range(size):
            px, py = x + 0.5, y + 0.5
            t = (px + py) / (2 * s)
            ring_d = abs(math.hypot(px - cx, py - cy) - radius) - ring / 2
            check_d = min(_seg_dist(px, py, *a, *b), _seg_dist(px, py, *b, *c)) - stroke / 2
            alpha = max(_coverage(ring_d), _coverage(check_d))
            for i in range(3):
                bg = TOP[i] * (1 - t) + BOTTOM[i] * t
                rows.append(round(bg * (1 - alpha) + 255 * alpha))
            rows.append(255)
    return _png(size, size, bytes(rows))


def _png(width: int, height: int, raw: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size in SIZES.items():
        (OUT / name).write_bytes(render(size))
        print(f"wrote {name} ({size}px)")


if __name__ == "__main__":
    main()
