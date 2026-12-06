"""Generate the multi-size Windows icon without external image libraries."""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
SCALE = 4
MASTER = 256 * SCALE


def blend(a, b, t):
    return tuple(round(a[i] * (1 - t) + b[i] * t) for i in range(3))


def line(canvas, p0, p1, width, color):
    x0, y0 = p0[0] * SCALE, p0[1] * SCALE
    x1, y1 = p1[0] * SCALE, p1[1] * SCALE
    radius = width * SCALE / 2
    left = max(0, int(min(x0, x1) - radius - 1))
    right = min(MASTER - 1, int(max(x0, x1) + radius + 1))
    top = max(0, int(min(y0, y1) - radius - 1))
    bottom = min(MASTER - 1, int(max(y0, y1) + radius + 1))
    dx, dy = x1 - x0, y1 - y0
    denom = dx * dx + dy * dy or 1
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            t = max(0, min(1, ((x - x0) * dx + (y - y0) * dy) / denom))
            distance = math.hypot(x - (x0 + t * dx), y - (y0 + t * dy))
            if distance <= radius:
                i = (y * MASTER + x) * 4
                canvas[i:i + 4] = bytes((*color, 255))


def bezier(a, b, c, d, steps=100):
    points = []
    for n in range(steps + 1):
        t = n / steps
        u = 1 - t
        points.append((u**3*a[0] + 3*u*u*t*b[0] + 3*u*t*t*c[0] + t**3*d[0],
                       u**3*a[1] + 3*u*u*t*b[1] + 3*u*t*t*c[1] + t**3*d[1]))
    return points


def png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff)


def png(width: int, height: int, rgba: bytes) -> bytes:
    rows = b"".join(b"\0" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + png_chunk(b"IDAT", zlib.compress(rows, 9)) + png_chunk(b"IEND", b""))


def build() -> Path:
    dark_top, dark_bottom = (7, 20, 39), (20, 53, 91)
    accent = (141, 196, 244)
    pale = (222, 241, 255)
    pixels = bytearray(MASTER * MASTER * 4)
    radius = 28 * SCALE
    center = (MASTER - 1) / 2
    for y in range(MASTER):
        ty = y / (MASTER - 1)
        base = blend(dark_top, dark_bottom, ty)
        for x in range(MASTER):
            qx = max(abs(x - center) - (center - radius), 0)
            qy = max(abs(y - center) - (center - radius), 0)
            distance = math.hypot(qx, qy)
            i = (y * MASTER + x) * 4
            if distance > radius:
                pixels[i:i + 4] = b"\0\0\0\0"
                continue
            glow = max(0, 1 - math.hypot(x - MASTER*.72, y - MASTER*.23) / (MASTER*.60)) * .18
            rgb = blend(base, accent, glow)
            pixels[i:i + 4] = bytes((*rgb, 255))

    def circle(cx, cy, r, width, color):
        cx, cy, r, width = cx*SCALE, cy*SCALE, r*SCALE, width*SCALE
        for y in range(max(0, int(cy-r-width)), min(MASTER, int(cy+r+width))):
            for x in range(max(0, int(cx-r-width)), min(MASTER, int(cx+r+width))):
                dist = math.hypot(x-cx, y-cy)
                if abs(dist-r) <= width/2:
                    i=(y*MASTER+x)*4
                    pixels[i:i+4]=bytes((*color, 255))
    circle(128, 128, 96, 5, (54, 112, 164))
    circle(128, 128, 79, 2, (34, 75, 116))

    line(pixels, (73, 69), (183, 69), 15, pale)
    line(pixels, (73, 69), (73, 168), 15, pale)
    hook = bezier((73, 168), (73, 196), (93, 207), (135, 207))
    for a, b in zip(hook, hook[1:]):
        line(pixels, a, b, 15, pale)
    line(pixels, (135, 207), (183, 207), 15, pale)

    frames = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        block = MASTER // size
        out = bytearray()
        for y in range(size):
            for x in range(size):
                accum = [0, 0, 0, 0]
                for sy in range(block):
                    start = (((y*block+sy)*MASTER)+(x*block))*4
                    for sx in range(block):
                        k = start + sx*4
                        for c in range(4):
                            accum[c] += pixels[k+c]
                divisor = block*block
                out.extend(round(v/divisor) for v in accum)
        frames.append((size, png(size, size, bytes(out))))

    directory = bytearray(struct.pack("<HHH", 0, 1, len(frames)))
    image_data = bytearray()
    offset = 6 + 16 * len(frames)
    for size, data in frames:
        directory.extend(struct.pack("<BBBBHHII", size if size < 256 else 0,
                                     size if size < 256 else 0, 0, 0, 1, 32,
                                     len(data), offset))
        image_data.extend(data)
        offset += len(data)
    target = SOURCE / "jarvis.ico"
    target.write_bytes(directory + image_data)
    return target


if __name__ == "__main__":
    print(build())
