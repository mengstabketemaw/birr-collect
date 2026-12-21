"""Draws nothing fancy: a small PNG whose words are in an 'invoice' text chunk,
so the fake model can "read" it. A real photo needs LLM=gemini."""

import struct
import zlib


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def invoice_png(lines: list[str], width: int = 60, height: int = 80) -> bytes:
    rows = b"".join(b"\x00" + bytes(70 if y % 8 == 4 and 6 < x < 54 else 245 for x in range(width)) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + _chunk(b"iTXt", b"invoice\x00\x00\x00\x00\x00" + "\n".join(lines).encode()) + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b""))
