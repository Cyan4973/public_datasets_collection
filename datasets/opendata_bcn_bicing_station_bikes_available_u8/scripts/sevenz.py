#!/usr/bin/env python3
"""Minimal pure-stdlib reader for single-member, single-folder LZMA2 7z archives.

Open Data BCN publishes each monthly Bicing station_status CSV as a 7z archive
holding exactly one CSV member compressed with one LZMA2 coder and a plain
(unencoded) end header. This module parses exactly that shape and refuses any
other one (encoded headers, multiple folders or coders, filters, encryption).

It is used by discover.sh (header-only probing), download.sh (payload
validation) and verify.sh (an independent decoder: build.sh streams through
bsdtar/libarchive, verify.sh through Python's lzma module).
"""
from __future__ import annotations

import lzma
import struct
import zlib

SIGNATURE = b"7z\xbc\xaf\x27\x1c"
K_END, K_HEADER, K_MAIN_STREAMS, K_FILES_INFO = 0x00, 0x01, 0x04, 0x05
K_PACK_INFO, K_UNPACK_INFO, K_SUBSTREAMS, K_SIZE, K_CRC = 0x06, 0x07, 0x08, 0x09, 0x0A
K_FOLDER, K_UNPACK_SIZE, K_NUM_UNPACK_STREAM, K_NAME = 0x0B, 0x0C, 0x0D, 0x11
K_ENCODED_HEADER = 0x17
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
        b = self.data[self.pos]
        self.pos += 1
        return b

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
                high = first & (mask - 1)
                return value | (high << (8 * i))
            value |= self.byte() << (8 * i)
            mask >>= 1
        return value

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def expect(self, value: int, what: str) -> None:
        got = self.byte()
        if got != value:
            raise SevenZipError(f"unsupported 7z layout at {what}: got 0x{got:02x}, want 0x{value:02x}")


def parse_start_header(head: bytes) -> dict:
    if len(head) < 32 or head[:6] != SIGNATURE:
        raise SevenZipError("missing 7z signature")
    start_crc = struct.unpack("<I", head[8:12])[0]
    if zlib.crc32(head[12:32]) & 0xFFFFFFFF != start_crc:
        raise SevenZipError("7z start-header CRC mismatch")
    off, size, crc = struct.unpack("<QQI", head[12:32])
    return {"version": (head[6], head[7]), "next_header_offset": off,
            "next_header_size": size, "next_header_crc": crc}


def parse_next_header(blob: bytes, expected_crc: int) -> dict:
    if zlib.crc32(blob) & 0xFFFFFFFF != expected_crc:
        raise SevenZipError("7z next-header CRC mismatch")
    r = _Reader(blob)
    first = r.byte()
    if first == K_ENCODED_HEADER:
        raise SevenZipError("encoded (compressed) 7z header is not supported")
    if first != K_HEADER:
        raise SevenZipError(f"unexpected 7z header id 0x{first:02x}")
    r.expect(K_MAIN_STREAMS, "MainStreamsInfo")
    # PackInfo
    r.expect(K_PACK_INFO, "PackInfo")
    pack_pos = r.number()
    num_pack = r.number()
    if num_pack != 1:
        raise SevenZipError(f"expected one pack stream, got {num_pack}")
    pack_size = None
    while True:
        t = r.byte()
        if t == K_END:
            break
        if t == K_SIZE:
            pack_size = r.number()
        elif t == K_CRC:
            if r.byte() != 1:
                raise SevenZipError("partial pack CRC vector unsupported")
            r.u32()
        else:
            raise SevenZipError(f"unexpected PackInfo property 0x{t:02x}")
    if pack_size is None:
        raise SevenZipError("missing pack size")
    # UnPackInfo (folders)
    r.expect(K_UNPACK_INFO, "UnPackInfo")
    r.expect(K_FOLDER, "Folder")
    if r.number() != 1:
        raise SevenZipError("expected exactly one folder")
    if r.byte() != 0:
        raise SevenZipError("external folder definitions unsupported")
    if r.number() != 1:
        raise SevenZipError("expected exactly one coder")
    flag = r.byte()
    if flag & 0x10 or flag & 0x80:
        raise SevenZipError("complex coder or alternative methods unsupported")
    coder_id = r.take(flag & 0x0F)
    props = r.take(r.number()) if flag & 0x20 else b""
    if coder_id != LZMA2_ID or len(props) != 1:
        raise SevenZipError(f"expected an LZMA2 coder, got id {coder_id.hex()}")
    r.expect(K_UNPACK_SIZE, "CodersUnPackSize")
    unpack_size = r.number()
    crc = None
    t = r.byte()
    if t == K_CRC:
        if r.byte() != 1:
            raise SevenZipError("partial folder CRC vector unsupported")
        crc = r.u32()
        t = r.byte()
    if t != K_END:
        raise SevenZipError("unexpected UnPackInfo trailer")
    # SubStreamsInfo (optional)
    t = r.byte()
    if t == K_SUBSTREAMS:
        while True:
            s = r.byte()
            if s == K_END:
                break
            if s == K_NUM_UNPACK_STREAM:
                if r.number() != 1:
                    raise SevenZipError("expected one stream in the folder")
            elif s == K_CRC:
                if r.byte() != 1:
                    raise SevenZipError("partial substream CRC vector unsupported")
                sub_crc = r.u32()
                if crc is not None and crc != sub_crc:
                    raise SevenZipError("conflicting folder/substream CRC")
                crc = sub_crc
            else:
                raise SevenZipError(f"unexpected SubStreamsInfo property 0x{s:02x}")
        t = r.byte()
    if t != K_END:
        raise SevenZipError("unexpected MainStreamsInfo trailer")
    if crc is None:
        raise SevenZipError("member CRC missing from header")
    # FilesInfo
    r.expect(K_FILES_INFO, "FilesInfo")
    num_files = r.number()
    if num_files != 1:
        raise SevenZipError(f"expected one file, got {num_files}")
    names = None
    while True:
        ptype = r.byte()
        if ptype == K_END:
            break
        psize = r.number()
        pdata = r.take(psize)
        if ptype == K_NAME:
            if pdata[:1] != b"\x00":
                raise SevenZipError("external name table unsupported")
            names = pdata[1:].decode("utf-16-le").rstrip("\x00").split("\x00")
    if not names or len(names) != 1:
        raise SevenZipError("member name missing")
    p = props[0]
    if p > 40:
        raise SevenZipError("invalid LZMA2 dictionary property")
    dict_size = 0xFFFFFFFF if p == 40 else (2 | (p & 1)) << (p // 2 + 11)
    return {"pack_pos": pack_pos, "pack_size": pack_size, "unpack_size": unpack_size,
            "crc32": crc, "member_name": names[0], "lzma2_dict_size": dict_size}


def parse_archive(path) -> dict:
    with open(path, "rb") as fh:
        head = fh.read(32)
        sh = parse_start_header(head)
        fh.seek(32 + sh["next_header_offset"])
        blob = fh.read(sh["next_header_size"])
        fh.seek(0, 2)
        file_size = fh.tell()
    if 32 + sh["next_header_offset"] + sh["next_header_size"] != file_size:
        raise SevenZipError("7z next header does not end at end of file")
    info = parse_next_header(blob, sh["next_header_crc"])
    if 32 + info["pack_pos"] + info["pack_size"] != 32 + sh["next_header_offset"]:
        raise SevenZipError("pack stream does not abut the end header")
    info["file_size"] = file_size
    return info


def iter_member(path, info: dict | None = None, chunk: int = 1 << 20):
    """Yield decompressed member bytes; check unpacked size and CRC32 at the end."""
    if info is None:
        info = parse_archive(path)
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[
        {"id": lzma.FILTER_LZMA2, "dict_size": info["lzma2_dict_size"]}])
    crc = 0
    total = 0
    remaining = info["pack_size"]
    with open(path, "rb") as fh:
        fh.seek(32 + info["pack_pos"])
        while remaining > 0:
            buf = fh.read(min(chunk, remaining))
            if not buf:
                raise SevenZipError("truncated pack stream")
            remaining -= len(buf)
            out = dec.decompress(buf)
            if out:
                crc = zlib.crc32(out, crc)
                total += len(out)
                yield out
    if not dec.eof:
        raise SevenZipError("LZMA2 stream did not reach its end marker")
    if total != info["unpack_size"]:
        raise SevenZipError(f"unpacked size {total} != header {info['unpack_size']}")
    if crc & 0xFFFFFFFF != info["crc32"]:
        raise SevenZipError("member CRC32 mismatch")


def iter_lines(path, info: dict | None = None):
    """Yield decoded text lines (without newline) of the single member."""
    tail = b""
    for block in iter_member(path, info):
        block = tail + block
        lines = block.split(b"\n")
        tail = lines.pop()
        for line in lines:
            yield line.rstrip(b"\r").decode("utf-8")
    if tail:
        yield tail.rstrip(b"\r").decode("utf-8")


if __name__ == "__main__":
    import json
    import sys
    for p in sys.argv[1:]:
        print(json.dumps({"path": p, **parse_archive(p)}))
