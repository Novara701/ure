"""Writes ure/static/favicon.ico: the same half-filled square as favicon.svg, 32x32, PNG inside ICO."""
import struct
import zlib
from pathlib import Path

N = 32
ACCENT = (0x1B, 0x5F, 0xAA, 255)
CLEAR = (0, 0, 0, 0)


def pixel(x, y):
    inside = 4 <= x < 28 and 4 <= y < 28
    if not inside:
        return CLEAR
    edge = x < 7 or x >= 25 or y < 7 or y >= 25
    left_half = x < 16
    return ACCENT if (edge or left_half) else CLEAR


raw = b"".join(b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(N)) for y in range(N))


def chunk(tag, data):
    body = tag + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", N, N, 0, 0, 1, 32, len(png), 22) + png
out = Path(__file__).resolve().parent.parent / "ure" / "static" / "favicon.ico"
out.write_bytes(ico)
print("wrote", out, len(ico), "bytes")
