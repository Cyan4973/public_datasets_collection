#!/usr/bin/env python3
"""Minimal pure-stdlib reader for the two VED Dynamic Data 7z archives.

Each archive (VED_DynamicData_Part1.7z / Part2.7z, gsoh/VED commit 6baa496)
is one solid folder compressed with a single LZMA2 coder (no BCJ or other
filters, no encryption) and an end header that is itself LZMA-compressed
(kEncodedHeader). This module parses exactly that shape (a plain end header is
accepted too, for the synthetic self-test) and refuses anything else.

Uses:
- download.sh: header-only validation (start-header CRC, end-header CRC,
  member names, unpacked sizes and CRC32s against scripts/members.tsv).
- verify.py: an independent full decoder. build.py streams through
  bsdtar/libarchive; verify.py decodes the raw LZMA2 stream with Python's
  lzma module and splits it into members by the header's unpacked sizes,
  checking each member CRC32.
"""
from __future__ import annotations

import lzma
import struct
import zlib
from pathlib import Path

SIGNATURE = b"7z\xbc\xaf\x27\x1c"
K_END, K_HEADER, K_ARCHIVE_PROPS, K_ADD_STREAMS = 0x00, 0x01, 0x02, 0x03
K_MAIN_STREAMS, K_FILES_INFO, K_PACK_INFO, K_UNPACK_INFO = 0x04, 0x05, 0x06, 0x07
K_SUBSTREAMS, K_SIZE, K_CRC, K_FOLDER = 0x08, 0x09, 0x0A, 0x0B
K_UNPACK_SIZE, K_NUM_UNPACK_STREAM, K_EMPTY_STREAM, K_NAME = 0x0C, 0x0D, 0x0E, 0x11
K_ENCODED_HEADER = 0x17
LZMA1_ID = b"\x03\x01\x01"
LZMA2_ID = b"\x21"


class SevenZipError(ValueError):
    pass


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def byte(self) -> int:
        if self.pos >= len(self.data):
            raise SevenZipError("truncated 7z header")
        value = self.data[self.pos]
        self.pos += 1
        return value

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise SevenZipError("truncated 7z header")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def number(self) -> int:
        first = self.byte()
        mask = 0x80
        value = 0
        for i in range(8):
            if first & mask == 0:
                return value | ((first & (mask - 1)) << (8 * i))
            value |= self.byte() << (8 * i)
            mask >>= 1
        return value

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def expect(self, value: int, what: str) -> None:
        got = self.byte()
        if got != value:
            raise SevenZipError(f"unsupported 7z layout at {what}: got 0x{got:02x}, want 0x{value:02x}")


def _streams_info(r: _Reader) -> dict:
    """Parse PackInfo + UnpackInfo (+ SubStreamsInfo) for a one-folder, one-coder layout."""
    info: dict = {}
    r.expect(K_PACK_INFO, "PackInfo")
    info["pack_pos"] = r.number()
    num_pack = r.number()
    if num_pack != 1:
        raise SevenZipError(f"expected one pack stream, got {num_pack}")
    r.expect(K_SIZE, "PackInfo sizes")
    info["pack_size"] = r.number()
    t = r.byte()
    if t == K_CRC:
        if r.byte() != 1:
            raise SevenZipError("partial pack CRC vector")
        info["pack_crc"] = r.u32()
        t = r.byte()
    if t != K_END:
        raise SevenZipError("unexpected PackInfo property")
    r.expect(K_UNPACK_INFO, "UnpackInfo")
    r.expect(K_FOLDER, "Folder")
    if r.number() != 1:
        raise SevenZipError("expected exactly one folder")
    r.expect(0, "folder external flag")
    if r.number() != 1:
        raise SevenZipError("expected exactly one coder (no filters)")
    flags = r.byte()
    if flags & 0x10:
        raise SevenZipError("complex coder unsupported")
    if flags & 0x80:
        raise SevenZipError("alternative coder methods unsupported")
    coder_id = r.take(flags & 0x0F)
    props = r.take(r.number()) if flags & 0x20 else b""
    info["coder_id"] = coder_id
    info["coder_props"] = props
    r.expect(K_UNPACK_SIZE, "CodersUnpackSize")
    info["unpack_size"] = r.number()
    t = r.byte()
    if t == K_CRC:
        if r.byte() != 1:
            raise SevenZipError("partial folder CRC vector")
        info["folder_crc"] = r.u32()
        t = r.byte()
    if t != K_END:
        raise SevenZipError("unexpected UnpackInfo property")
    t = r.byte()
    sizes = [info["unpack_size"]]
    crcs: list[int] | None = [info["folder_crc"]] if "folder_crc" in info else None
    if t == K_SUBSTREAMS:
        t = r.byte()
        n = 1
        if t == K_NUM_UNPACK_STREAM:
            n = r.number()
            t = r.byte()
        if t == K_SIZE:
            sizes = [r.number() for _ in range(n - 1)]
            sizes.append(info["unpack_size"] - sum(sizes))
            t = r.byte()
        elif n != 1:
            raise SevenZipError("substream sizes missing")
        if t == K_CRC:
            if r.byte() != 1:
                raise SevenZipError("partial substream CRC vector")
            crcs = [r.u32() for _ in range(n)]
            t = r.byte()
        if t != K_END:
            raise SevenZipError("unexpected SubStreamsInfo property")
        t = r.byte()
    if t != K_END:
        raise SevenZipError("unexpected StreamsInfo property")
    if any(s < 0 for s in sizes):
        raise SevenZipError("negative substream size")
    info["sizes"] = sizes
    info["crcs"] = crcs
    return info


def _lzma_filters(coder_id: bytes, props: bytes) -> list[dict]:
    if coder_id == LZMA2_ID:
        if len(props) != 1 or props[0] > 40:
            raise SevenZipError("bad LZMA2 properties")
        p = props[0]
        dict_size = 0xFFFFFFFF if p == 40 else (2 | (p & 1)) << (p // 2 + 11)
        return [{"id": lzma.FILTER_LZMA2, "dict_size": dict_size}]
    if coder_id == LZMA1_ID:
        if len(props) != 5:
            raise SevenZipError("bad LZMA properties")
        d = props[0]
        return [{"id": lzma.FILTER_LZMA1, "dict_size": struct.unpack("<I", props[1:5])[0],
                 "lc": d % 9, "lp": (d // 9) % 5, "pb": d // 45}]
    raise SevenZipError(f"unsupported coder {coder_id.hex()}")


def _files_info(r: _Reader, n_streams: int) -> list[str]:
    r.expect(K_FILES_INFO, "FilesInfo")
    n_files = r.number()
    names: list[str] = []
    while True:
        prop = r.byte()
        if prop == K_END:
            break
        size = r.number()
        body = r.take(size)
        if prop == K_NAME:
            if body[:1] != b"\x00":
                raise SevenZipError("external names unsupported")
            names = body[1:].decode("utf-16-le").split("\x00")[:-1]
        elif prop in (K_EMPTY_STREAM, 0x0F, 0x10):
            raise SevenZipError("empty streams/files/anti items unsupported")
        # other properties (times, attributes, dummy padding) are ignored
    if len(names) != n_files or n_files != n_streams:
        raise SevenZipError(f"file count mismatch: names={len(names)} files={n_files} streams={n_streams}")
    return names


def read_layout(path: Path | str) -> dict:
    """Parse the start header and end header without decompressing the payload."""
    path = Path(path)
    total = path.stat().st_size
    with path.open("rb") as handle:
        head = handle.read(32)
        if len(head) < 32 or head[:6] != SIGNATURE:
            raise SevenZipError("missing 7z signature")
        if zlib.crc32(head[12:32]) & 0xFFFFFFFF != struct.unpack("<I", head[8:12])[0]:
            raise SevenZipError("7z start-header CRC mismatch")
        off, size, crc = struct.unpack("<QQI", head[12:32])
        if 32 + off + size != total:
            raise SevenZipError(f"end header does not end the file ({32 + off + size} != {total})")
        handle.seek(32 + off)
        blob = handle.read(size)
        if zlib.crc32(blob) & 0xFFFFFFFF != crc:
            raise SevenZipError("7z end-header CRC mismatch")
        r = _Reader(blob)
        kind = r.byte()
        encoded = False
        if kind == K_ENCODED_HEADER:
            encoded = True
            hinfo = _streams_info(r)
            handle.seek(32 + hinfo["pack_pos"])
            packed = handle.read(hinfo["pack_size"])
            dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW,
                                        filters=_lzma_filters(hinfo["coder_id"], hinfo["coder_props"]))
            header = dec.decompress(packed, hinfo["unpack_size"])
            if len(header) != hinfo["unpack_size"]:
                raise SevenZipError("encoded header decompressed to the wrong size")
            if hinfo["crcs"] is not None and zlib.crc32(header) & 0xFFFFFFFF != hinfo["crcs"][0]:
                raise SevenZipError("encoded header CRC mismatch")
            r = _Reader(header)
            kind = r.byte()
        if kind != K_HEADER:
            raise SevenZipError(f"expected Header, got 0x{kind:02x}")
        t = r.byte()
        if t in (K_ARCHIVE_PROPS, K_ADD_STREAMS):
            raise SevenZipError("archive properties / additional streams unsupported")
        if t != K_MAIN_STREAMS:
            raise SevenZipError("missing MainStreamsInfo")
        info = _streams_info(r)
        names = _files_info(r, len(info["sizes"]))
        r.expect(K_END, "Header end")
    if info["crcs"] is None:
        raise SevenZipError("member CRC32s missing")
    members = [{"name": n, "size": s, "crc32": c} for n, s, c in zip(names, info["sizes"], info["crcs"])]
    if 32 + info["pack_pos"] + info["pack_size"] > 32 + off:
        raise SevenZipError("packed stream overlaps the end header")
    return {
        "archive_size": total,
        "encoded_header": encoded,
        "pack_offset": 32 + info["pack_pos"],
        "pack_size": info["pack_size"],
        "coder_id": info["coder_id"].hex(),
        "coder_props": info["coder_props"].hex(),
        "filters": _lzma_filters(info["coder_id"], info["coder_props"]),
        "unpack_size": info["unpack_size"],
        "members": members,
    }


def iter_members(path: Path | str, layout: dict | None = None, chunk: int = 1 << 20):
    """Yield (member_dict, chunk_iterator) in archive order, decoding the solid stream once.

    The caller must exhaust each chunk iterator before advancing. Each member's
    CRC32 is checked when its last byte has been produced.
    """
    path = Path(path)
    layout = layout or read_layout(path)
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=layout["filters"])
    with path.open("rb") as handle:
        handle.seek(layout["pack_offset"])
        remaining_packed = layout["pack_size"]
        buffer = bytearray()

        def pull(n: int) -> bytes:
            nonlocal remaining_packed
            while len(buffer) < n:
                if dec.eof:
                    break
                if dec.needs_input:
                    if remaining_packed <= 0:
                        break
                    data = handle.read(min(chunk, remaining_packed))
                    if not data:
                        raise SevenZipError("packed stream truncated")
                    remaining_packed -= len(data)
                else:
                    data = b""
                buffer.extend(dec.decompress(data, max_length=chunk))
            out = bytes(buffer[:n])
            del buffer[:n]
            return out

        for member in layout["members"]:
            def gen(member=member):
                left = member["size"]
                crc = 0
                while left > 0:
                    piece = pull(min(chunk, left))
                    if not piece:
                        raise SevenZipError(f"{member['name']}: decoded stream ended early")
                    crc = zlib.crc32(piece, crc)
                    left -= len(piece)
                    yield piece
                if crc & 0xFFFFFFFF != member["crc32"]:
                    raise SevenZipError(f"{member['name']}: CRC32 mismatch")
            yield member, gen()
        if pull(1):
            raise SevenZipError("decoded stream longer than the declared members")


def load_pins(path: Path | str) -> dict[str, list[dict]]:
    pins: dict[str, list[dict]] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        archive, name, size, crc = line.split("\t")
        pins.setdefault(archive, []).append({"name": name, "size": int(size), "crc32": int(crc, 16)})
    return pins


def check_against_pins(layout: dict, pinned: list[dict]) -> None:
    got = [(m["name"], m["size"], m["crc32"]) for m in layout["members"]]
    want = [(m["name"], m["size"], m["crc32"]) for m in pinned]
    if got != want:
        raise SevenZipError(f"member inventory drift: got {len(got)} members, want {len(want)}; "
                            f"first difference {next((a, b) for a, b in zip(got + [None] * len(want), want + [None] * len(got)) if a != b)}")
    if layout["coder_id"] != LZMA2_ID.hex():
        raise SevenZipError(f"payload coder is {layout['coder_id']}, want LZMA2")
    if layout["unpack_size"] != sum(m["size"] for m in pinned):
        raise SevenZipError("folder unpack size differs from the sum of member sizes")


if __name__ == "__main__":
    import json
    import sys

    if len(sys.argv) < 2:
        raise SystemExit("usage: ved7z.py ARCHIVE [MEMBERS_TSV]")
    lay = read_layout(sys.argv[1])
    if len(sys.argv) > 2:
        check_against_pins(lay, load_pins(sys.argv[2])[Path(sys.argv[1]).name])
    lay = {k: v for k, v in lay.items() if k != "filters"}
    print(json.dumps({**lay, "members": len(lay["members"])}, indent=2))
