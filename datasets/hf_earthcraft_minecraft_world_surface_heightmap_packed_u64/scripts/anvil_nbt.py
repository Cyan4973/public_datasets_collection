#!/usr/bin/env python3
"""Pure-stdlib Minecraft Java Anvil region + NBT reader used by build.sh.

Only the standard library is used. The NBT reader understands every tag type
0..12 (End, Byte, Short, Int, Long, Float, Double, Byte_Array, String, List,
Compound, Int_Array, Long_Array), big-endian as in the Java format.

`python3 anvil_nbt.py selftest` round-trips a synthetic compound that contains
every tag type 1..12 (plus nested lists/compounds) and a synthetic two-chunk
region file through the reader.
"""

from __future__ import annotations

import struct
import sys
import zlib
from array import array

TAG_END, TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG, TAG_FLOAT, TAG_DOUBLE = 0, 1, 2, 3, 4, 5, 6
TAG_BYTE_ARRAY, TAG_STRING, TAG_LIST, TAG_COMPOUND, TAG_INT_ARRAY, TAG_LONG_ARRAY = 7, 8, 9, 10, 11, 12

REGION_HEADER_BYTES = 8192
SECTOR_BYTES = 4096
CHUNKS_PER_REGION = 1024


class NBTError(ValueError):
    pass


class LongArray(list):
    """Marker type so the writer can distinguish TAG_Long_Array from lists."""


class IntArray(list):
    pass


class _Reader:
    __slots__ = ("buf", "pos")

    def __init__(self, buf: bytes):
        self.buf = buf
        self.pos = 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.buf):
            raise NBTError(f"truncated NBT at {self.pos} (+{n}) of {len(self.buf)}")
        start = self.pos
        self.pos += n
        return self.buf[start : self.pos]

    def unpack(self, fmt: str, size: int):
        if self.pos + size > len(self.buf):
            raise NBTError(f"truncated NBT at {self.pos}")
        value = struct.unpack_from(fmt, self.buf, self.pos)[0]
        self.pos += size
        return value

    def string(self) -> str:
        n = self.unpack(">H", 2)
        # Java "modified UTF-8"; plain UTF-8 decoding with surrogatepass is
        # adequate for identifiers and keys.
        return self.take(n).decode("utf-8", "surrogatepass")

    def payload(self, tag: int, depth: int):
        if depth > 512:
            raise NBTError("NBT nesting too deep")
        if tag == TAG_BYTE:
            return self.unpack(">b", 1)
        if tag == TAG_SHORT:
            return self.unpack(">h", 2)
        if tag == TAG_INT:
            return self.unpack(">i", 4)
        if tag == TAG_LONG:
            return self.unpack(">q", 8)
        if tag == TAG_FLOAT:
            return self.unpack(">f", 4)
        if tag == TAG_DOUBLE:
            return self.unpack(">d", 8)
        if tag == TAG_BYTE_ARRAY:
            n = self.unpack(">i", 4)
            return bytes(self.take(n))
        if tag == TAG_STRING:
            return self.string()
        if tag == TAG_LIST:
            elem = self.unpack(">b", 1)
            n = self.unpack(">i", 4)
            if n < 0:
                raise NBTError("negative list length")
            if n and not (1 <= elem <= 12):
                raise NBTError(f"bad list element tag {elem}")
            return [self.payload(elem, depth + 1) for _ in range(n)]
        if tag == TAG_COMPOUND:
            out: dict = {}
            while True:
                child = self.unpack(">b", 1)
                if child == TAG_END:
                    return out
                if not (1 <= child <= 12):
                    raise NBTError(f"bad tag type {child} at {self.pos - 1}")
                name = self.string()
                out[name] = self.payload(child, depth + 1)
        if tag in (TAG_INT_ARRAY, TAG_LONG_ARRAY):
            n = self.unpack(">i", 4)
            if n < 0:
                raise NBTError("negative array length")
            width = 4 if tag == TAG_INT_ARRAY else 8
            raw = self.take(n * width)
            arr = array("i" if width == 4 else "q")
            if arr.itemsize != width:
                arr = array("l" if width == 4 else "q")
            arr.frombytes(raw)
            if sys.byteorder == "little":
                arr.byteswap()
            return (IntArray if width == 4 else LongArray)(arr)
        raise NBTError(f"unknown tag {tag}")


def parse_nbt(buf: bytes) -> tuple[str, dict]:
    """Parse an uncompressed NBT blob whose root is a named TAG_Compound."""
    r = _Reader(buf)
    tag = r.unpack(">b", 1)
    if tag != TAG_COMPOUND:
        raise NBTError(f"root tag is {tag}, expected compound")
    name = r.string()
    root = r.payload(TAG_COMPOUND, 0)
    if r.pos != len(buf):
        raise NBTError(f"{len(buf) - r.pos} trailing bytes after root compound")
    return name, root


def read_region_locations(header: bytes) -> list[tuple[int, int]]:
    if len(header) < REGION_HEADER_BYTES:
        raise NBTError("region header shorter than 8 KiB")
    out = []
    for i in range(CHUNKS_PER_REGION):
        (entry,) = struct.unpack_from(">I", header, 4 * i)
        out.append((entry >> 8, entry & 0xFF))
    return out


def iter_region_chunks(data: bytes):
    """Yield (chunk_index, compression_type, compressed_payload) in table order.

    chunk_index = x + 32 * z (local chunk coordinates). Absent chunks
    (location entry 0) are skipped.
    """
    locs = read_region_locations(data)
    for idx, (sector, count) in enumerate(locs):
        if sector == 0 and count == 0:
            continue
        if sector < 2 or count == 0:
            raise NBTError(f"chunk {idx}: bad location sector={sector} count={count}")
        start = sector * SECTOR_BYTES
        end = start + count * SECTOR_BYTES
        if end > len(data):
            raise NBTError(f"chunk {idx}: sectors past end of file")
        (length,) = struct.unpack_from(">I", data, start)
        if length < 1 or 4 + length > count * SECTOR_BYTES:
            raise NBTError(f"chunk {idx}: bad length {length} for {count} sectors")
        ctype = data[start + 4]
        payload = data[start + 5 : start + 4 + length]
        yield idx, ctype, payload


# ---------------------------------------------------------------- writer
# (used only by the self-test to build synthetic inputs)

def _w_payload(tag: int, value) -> bytes:
    if tag == TAG_BYTE:
        return struct.pack(">b", value)
    if tag == TAG_SHORT:
        return struct.pack(">h", value)
    if tag == TAG_INT:
        return struct.pack(">i", value)
    if tag == TAG_LONG:
        return struct.pack(">q", value)
    if tag == TAG_FLOAT:
        return struct.pack(">f", value)
    if tag == TAG_DOUBLE:
        return struct.pack(">d", value)
    if tag == TAG_BYTE_ARRAY:
        return struct.pack(">i", len(value)) + bytes(value)
    if tag == TAG_STRING:
        b = value.encode("utf-8")
        return struct.pack(">H", len(b)) + b
    if tag == TAG_LIST:
        elem, items = value
        return struct.pack(">bi", elem if items else elem, len(items)) + b"".join(
            _w_payload(elem, it) for it in items
        )
    if tag == TAG_COMPOUND:
        return b"".join(
            struct.pack(">b", t) + _w_payload(TAG_STRING, k) + _w_payload(t, v)
            for k, (t, v) in value.items()
        ) + b"\x00"
    if tag == TAG_INT_ARRAY:
        return struct.pack(">i", len(value)) + struct.pack(f">{len(value)}i", *value)
    if tag == TAG_LONG_ARRAY:
        return struct.pack(">i", len(value)) + struct.pack(f">{len(value)}q", *value)
    raise ValueError(tag)


def write_root(name: str, typed_compound: dict) -> bytes:
    return b"\x0a" + _w_payload(TAG_STRING, name) + _w_payload(TAG_COMPOUND, typed_compound)


def build_region(chunks: dict[int, bytes], ctype: int = 2) -> bytes:
    """chunks: index -> uncompressed NBT; returns a region file image."""
    header = bytearray(REGION_HEADER_BYTES)
    body = bytearray()
    sector = 2
    for idx in sorted(chunks):
        comp = zlib.compress(chunks[idx]) if ctype == 2 else chunks[idx]
        blob = struct.pack(">IB", len(comp) + 1, ctype) + comp
        count = (len(blob) + SECTOR_BYTES - 1) // SECTOR_BYTES
        blob += b"\x00" * (count * SECTOR_BYTES - len(blob))
        struct.pack_into(">I", header, 4 * idx, (sector << 8) | count)
        body += blob
        sector += count
    return bytes(header) + bytes(body)


def pack_heights(heights: list[int], bits: int = 11) -> list[int]:
    per = 64 // bits
    words = []
    for w in range((len(heights) + per - 1) // per):
        v = 0
        for j, h in enumerate(heights[w * per : (w + 1) * per]):
            v |= h << (bits * j)
        words.append(v - (1 << 64) if v >= 1 << 63 else v)
    return words


def selftest() -> None:
    import random

    rng = random.Random(4556)
    heights = [rng.randrange(0, 1025) for _ in range(256)]
    surface = pack_heights(heights)
    assert len(surface) == 52
    typed = {
        "b": (TAG_BYTE, -7),
        "s": (TAG_SHORT, -12345),
        "i": (TAG_INT, -(2**31)),
        "l": (TAG_LONG, -(2**63)),
        "f": (TAG_FLOAT, 1.5),
        "d": (TAG_DOUBLE, -2.25e300),
        "ba": (TAG_BYTE_ARRAY, bytes(range(256))),
        "str": (TAG_STRING, "minecraft:full é"),
        "lst": (TAG_LIST, (TAG_COMPOUND, [{"n": (TAG_INT, 1)}, {"n": (TAG_INT, 2)}])),
        "empty": (TAG_LIST, (TAG_END, [])),
        "lol": (TAG_LIST, (TAG_LIST, [(TAG_SHORT, [1, 2]), (TAG_STRING, ["x"])])),
        "ia": (TAG_INT_ARRAY, [0, -1, 2**31 - 1, -(2**31)]),
        "la": (TAG_LONG_ARRAY, [0, -1, 2**63 - 1, -(2**63)]),
        "DataVersion": (TAG_INT, 4556),
        "Status": (TAG_STRING, "minecraft:full"),
        "Heightmaps": (
            TAG_COMPOUND,
            {
                "WORLD_SURFACE": (TAG_LONG_ARRAY, surface),
                "OCEAN_FLOOR": (TAG_LONG_ARRAY, surface[::-1]),
            },
        ),
    }
    blob = write_root("", typed)
    name, root = parse_nbt(blob)
    assert name == ""
    assert root["b"] == -7 and root["s"] == -12345 and root["i"] == -(2**31)
    assert root["l"] == -(2**63)
    assert root["f"] == 1.5 and root["d"] == -2.25e300
    assert root["ba"] == bytes(range(256))
    assert root["str"] == "minecraft:full é"
    assert root["lst"] == [{"n": 1}, {"n": 2}] and root["empty"] == []
    assert root["lol"] == [[1, 2], ["x"]]
    assert isinstance(root["ia"], IntArray) and list(root["ia"]) == [0, -1, 2**31 - 1, -(2**31)]
    assert isinstance(root["la"], LongArray) and list(root["la"]) == [0, -1, 2**63 - 1, -(2**63)]
    ws = root["Heightmaps"]["WORLD_SURFACE"]
    assert list(ws) == surface
    # Unpack and compare the 11-bit fields.
    got = []
    for w in ws:
        u = w & 0xFFFFFFFFFFFFFFFF
        for j in range(5):
            got.append((u >> (11 * j)) & 0x7FF)
    assert got[:256] == heights, "11-bit unpack mismatch"
    # Truncation must fail.
    for cut in (1, 5, len(blob) // 2, len(blob) - 1):
        try:
            parse_nbt(blob[:cut])
        except NBTError:
            pass
        else:
            raise AssertionError(f"truncated NBT at {cut} accepted")
    # Region round trip.
    region = build_region({0: blob, 33: blob, 1023: write_root("", {"DataVersion": (TAG_INT, 1)})})
    got_idx = []
    for idx, ctype, payload in iter_region_chunks(region):
        assert ctype == 2
        parse_nbt(zlib.decompress(payload))
        got_idx.append(idx)
    assert got_idx == [0, 33, 1023], got_idx
    print("anvil_nbt selftest ok: tag types 1-12, nested lists, truncation, region table")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
    else:
        raise SystemExit("usage: anvil_nbt.py selftest")
