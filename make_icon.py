# -*- coding: utf-8 -*-
"""
Build post_studio.ico as a 32-bit BMP-based icon without dependencies.

The icon uses an indigo background, a white request arrow, and a mint accent.
"""

import os
import struct

BLUE = (0x29, 0x37, 0x6B)
MINT = (0x65, 0xE4, 0xC0)
WHITE = (0xFF, 0xFF, 0xFF)
SIZES = (16, 24, 32, 48, 64, 128, 256)


def draw(size):
    "Return RGBA pixel rows from top to bottom."
    s = size
    px = [[BLUE + (255,) for _ in range(s)] for _ in range(s)]
    u = s / 32.0  # The drawing uses a 32 by 32 coordinate system.

    def rect(x0, y0, x1, y1, col):
        for y in range(max(0, int(y0 * u)), min(s, int(round(y1 * u)))):
            for x in range(max(0, int(x0 * u)), min(s, int(round(x1 * u)))):
                px[y][x] = col + (255,)

    # White arrow shaft and tip.
    rect(6, 14, 20, 18, WHITE)
    tip_x0, tip_x1 = 19, 26
    for i, x in enumerate(range(int(tip_x0 * u), min(s, int(tip_x1 * u)))):
        span = max(1, int(round((9 - (i / max(1.0, u)) * 1.35) * u / 2)))
        mid = int(16 * u)
        for y in range(max(0, mid - span), min(s, mid + span)):
            px[y][x] = WHITE + (255,)

    # Mint accent bar.
    rect(6, 23, 26, 26, MINT)
    return px


def bmp_dib(px):
    "Serialize the DIB header and bottom-up BGRA pixels with an AND mask."
    h = len(px)
    w = len(px[0])
    hdr = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    rows = []
    for y in range(h - 1, -1, -1):
        row = bytearray()
        for (r, g, b, a) in px[y]:
            row += bytes((b, g, r, a))
        rows.append(bytes(row))
    mask_row = b"\x00" * (((w + 31) // 32) * 4)
    return hdr + b"".join(rows) + mask_row * h


def write_ico(path, sizes=SIZES):
    images = [bmp_dib(draw(s)) for s in sizes]
    out = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    offset = 6 + 16 * len(images)
    for s, data in zip(sizes, images):
        dim = 0 if s >= 256 else s
        out += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    for data in images:
        out += data
    with open(path, "wb") as fh:
        fh.write(bytes(out))
    return path


if __name__ == "__main__":
    p = write_ico(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "post_studio.ico"))
    print("Wrote:", p, os.path.getsize(p), "bytes")
