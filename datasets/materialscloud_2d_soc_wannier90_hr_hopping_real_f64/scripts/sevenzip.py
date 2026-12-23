#!/usr/bin/env python3
"""Minimal pure-stdlib 7z reader for the Materials Cloud rfcdy-wcy32 Data.7z.

Supports exactly what that archive uses, and fails loudly otherwise:
- signature header + (optionally LZMA1-encoded) header
- folders made of one LZMA1 (030101) or LZMA2 (21) coder, no filters, no
  encryption, no bind pairs
- SubStreamsInfo (kNumUnPackStream, kSize, kCRC) and FilesInfo
  (kEmptyStream, kEmptyFile, kName; other properties skipped)

`iter_members(path, wanted)` streams every folder through
`lzma.LZMADecompressor(FORMAT_RAW)` and yields (name, bytes) for members whose
name satisfies `wanted(name)`, verifying each member's CRC32 when the archive
declares one. Nothing is written to disk.
"""
from __future__ import annotations

import lzma
import struct
import zlib
from dataclasses import dataclass, field

SIGNATURE = b"7z\xbc\xaf\x27\x1c"
START_HEADER_SIZE = 32

K_END = 0x00
K_HEADER = 0x01
K_ARCHIVE_PROPERTIES = 0x02
K_ADDITIONAL_STREAMS_INFO = 0x03
K_MAIN_STREAMS_INFO = 0x04
K_FILES_INFO = 0x05
K_PACK_INFO = 0x06
K_UNPACK_INFO = 0x07
K_SUBSTREAMS_INFO = 0x08
K_SIZE = 0x09
K_CRC = 0x0A
K_FOLDER = 0x0B
K_CODERS_UNPACK_SIZE = 0x0C
K_NUM_UNPACK_STREAM = 0x0D
K_EMPTY_STREAM = 0x0E
K_EMPTY_FILE = 0x0F
K_NAME = 0x11
K_ENCODED_HEADER = 0x17
K_DUMMY = 0x19

CODER_LZMA1 = b"\x03\x01\x01"
CODER_LZMA2 = b"\x21"


class SevenZipError(ValueError):
    pass


class Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def byte(self) -> int:
        if self.pos >= len(self.data):
            raise SevenZipError("unexpected end of header")
        value = self.data[self.pos]
        self.pos += 1
        return value

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise SevenZipError("unexpected end of header")
        out = self.data[self.pos : self.pos + n]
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

    def uint32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def bits(self, n: int) -> list[bool]:
        out: list[bool] = []
        mask = 0
        cur = 0
        for _ in range(n):
            if mask == 0:
                cur = self.byte()
                mask = 0x80
            out.append(bool(cur & mask))
            mask >>= 1
        return out

    def digests(self, n: int) -> list[int | None]:
        all_defined = self.byte()
        defined = [True] * n if all_defined else self.bits(n)
        return [self.uint32() if d else None for d in defined]


@dataclass
class Folder:
    coder_id: bytes
    props: bytes
    unpack_size: int = 0
    crc: int | None = None
    num_substreams: int = 1
    substream_sizes: list[int] = field(default_factory=list)
    substream_crcs: list[int | None] = field(default_factory=list)


@dataclass
class StreamsInfo:
    pack_pos: int = 0
    pack_sizes: list[int] = field(default_factory=list)
    folders: list[Folder] = field(default_factory=list)


def read_pack_info(r: Reader, info: StreamsInfo) -> None:
    info.pack_pos = r.number()
    n = r.number()
    while True:
        prop = r.byte()
        if prop == K_END:
            break
        if prop == K_SIZE:
            info.pack_sizes = [r.number() for _ in range(n)]
        elif prop == K_CRC:
            r.digests(n)
        else:
            raise SevenZipError(f"unexpected PackInfo property {prop:#x}")
    if len(info.pack_sizes) != n:
        raise SevenZipError("PackInfo without sizes")


def read_folder(r: Reader) -> Folder:
    num_coders = r.number()
    if num_coders != 1:
        raise SevenZipError(f"unsupported folder with {num_coders} coders")
    flag = r.byte()
    if flag & 0xC0:
        raise SevenZipError("unsupported coder flag bits")
    coder_id = r.take(flag & 0x0F)
    if flag & 0x10:
        num_in, num_out = r.number(), r.number()
        if (num_in, num_out) != (1, 1):
            raise SevenZipError("unsupported complex coder")
    props = r.take(r.number()) if flag & 0x20 else b""
    if coder_id not in (CODER_LZMA1, CODER_LZMA2):
        raise SevenZipError(f"unsupported coder id {coder_id.hex()}")
    return Folder(coder_id=coder_id, props=props)


def read_unpack_info(r: Reader, info: StreamsInfo) -> None:
    if r.byte() != K_FOLDER:
        raise SevenZipError("UnpackInfo without kFolder")
    n = r.number()
    if r.byte() != 0:
        raise SevenZipError("external folders unsupported")
    info.folders = [read_folder(r) for _ in range(n)]
    if r.byte() != K_CODERS_UNPACK_SIZE:
        raise SevenZipError("UnpackInfo without kCodersUnPackSize")
    for folder in info.folders:
        folder.unpack_size = r.number()
    while True:
        prop = r.byte()
        if prop == K_END:
            break
        if prop == K_CRC:
            for folder, crc in zip(info.folders, r.digests(n)):
                folder.crc = crc
        else:
            raise SevenZipError(f"unexpected UnpackInfo property {prop:#x}")


def read_substreams_info(r: Reader, info: StreamsInfo) -> None:
    prop = r.byte()
    if prop == K_NUM_UNPACK_STREAM:
        for folder in info.folders:
            folder.num_substreams = r.number()
        prop = r.byte()
    sizes_read = False
    if prop == K_SIZE:
        for folder in info.folders:
            if folder.num_substreams == 0:
                continue
            sizes = [r.number() for _ in range(folder.num_substreams - 1)]
            last = folder.unpack_size - sum(sizes)
            if last < 0:
                raise SevenZipError("substream sizes exceed folder size")
            folder.substream_sizes = sizes + [last]
        sizes_read = True
        prop = r.byte()
    if not sizes_read:
        for folder in info.folders:
            if folder.num_substreams > 1:
                raise SevenZipError("missing substream sizes")
            folder.substream_sizes = [folder.unpack_size] if folder.num_substreams == 1 else []
    for folder in info.folders:
        folder.substream_crcs = [None] * folder.num_substreams
        if folder.num_substreams == 1 and folder.crc is not None:
            folder.substream_crcs = [folder.crc]
    if prop == K_CRC:
        unknown = sum(
            f.num_substreams for f in info.folders if not (f.num_substreams == 1 and f.crc is not None)
        )
        digests = iter(r.digests(unknown))
        for folder in info.folders:
            if folder.num_substreams == 1 and folder.crc is not None:
                continue
            folder.substream_crcs = [next(digests) for _ in range(folder.num_substreams)]
        prop = r.byte()
    if prop != K_END:
        raise SevenZipError(f"unexpected SubStreamsInfo property {prop:#x}")


def read_streams_info(r: Reader) -> StreamsInfo:
    info = StreamsInfo()
    have_substreams = False
    while True:
        prop = r.byte()
        if prop == K_END:
            break
        if prop == K_PACK_INFO:
            read_pack_info(r, info)
        elif prop == K_UNPACK_INFO:
            read_unpack_info(r, info)
        elif prop == K_SUBSTREAMS_INFO:
            read_substreams_info(r, info)
            have_substreams = True
        else:
            raise SevenZipError(f"unexpected StreamsInfo property {prop:#x}")
    if not have_substreams:
        for folder in info.folders:
            folder.num_substreams = 1
            folder.substream_sizes = [folder.unpack_size]
            folder.substream_crcs = [folder.crc]
    if len(info.pack_sizes) != len(info.folders):
        raise SevenZipError("pack stream count != folder count (unsupported layout)")
    return info


def lzma_filters(folder: Folder) -> list[dict]:
    if folder.coder_id == CODER_LZMA2:
        if len(folder.props) != 1 or folder.props[0] > 40:
            raise SevenZipError("bad LZMA2 props")
        p = folder.props[0]
        dict_size = 0xFFFFFFFF if p == 40 else (2 | (p & 1)) << (p // 2 + 11)
        return [{"id": lzma.FILTER_LZMA2, "dict_size": dict_size}]
    if len(folder.props) != 5:
        raise SevenZipError("bad LZMA1 props")
    d = folder.props[0]
    lc, rem = d % 9, d // 9
    lp, pb = rem % 5, rem // 5
    dict_size = struct.unpack("<I", folder.props[1:5])[0]
    return [{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": dict_size}]


def decode_small_folder(fh, info: StreamsInfo, index: int) -> bytes:
    offset = START_HEADER_SIZE + info.pack_pos + sum(info.pack_sizes[:index])
    fh.seek(offset)
    packed = fh.read(info.pack_sizes[index])
    folder = info.folders[index]
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=lzma_filters(folder))
    out = dec.decompress(packed, max_length=folder.unpack_size)
    if len(out) != folder.unpack_size:
        raise SevenZipError("short decoded header")
    if folder.crc is not None and zlib.crc32(out) != folder.crc:
        raise SevenZipError("decoded header CRC mismatch")
    return out


@dataclass
class Archive:
    size: int
    streams: StreamsInfo
    names: list[str]
    has_stream: list[bool]

    def members(self) -> list[tuple[str, int, int | None, int, int]]:
        """(name, size, crc, folder_index, offset_in_folder) for files with data."""
        out = []
        streams = []
        for fi, folder in enumerate(self.streams.folders):
            offset = 0
            for size, crc in zip(folder.substream_sizes, folder.substream_crcs):
                streams.append((size, crc, fi, offset))
                offset += size
        names_with_streams = [n for n, h in zip(self.names, self.has_stream) if h]
        if len(names_with_streams) != len(streams):
            raise SevenZipError(
                f"file/stream mismatch: {len(names_with_streams)} files vs {len(streams)} streams"
            )
        for name, (size, crc, fi, offset) in zip(names_with_streams, streams):
            out.append((name, size, crc, fi, offset))
        return out


def read_files_info(r: Reader) -> tuple[list[str], list[bool]]:
    n = r.number()
    empty_stream = [False] * n
    names: list[str] = []
    while True:
        prop = r.byte()
        if prop == K_END:
            break
        size = r.number()
        body = Reader(r.take(size))
        if prop == K_EMPTY_STREAM:
            empty_stream = body.bits(n)
        elif prop == K_NAME:
            if body.byte() != 0:
                raise SevenZipError("external names unsupported")
            raw = body.data[body.pos :]
            text = raw.decode("utf-16-le")
            if not text.endswith("\x00"):
                raise SevenZipError("unterminated names")
            names = text[:-1].split("\x00")
        # kEmptyFile, kMTime, kWinAttributes, kDummy, ...: skipped
    if len(names) != n:
        raise SevenZipError(f"name count {len(names)} != file count {n}")
    return names, [not e for e in empty_stream]


def open_archive(path: str) -> Archive:
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        file_size = fh.tell()
        fh.seek(0)
        start = fh.read(START_HEADER_SIZE)
        if len(start) != START_HEADER_SIZE or start[:6] != SIGNATURE:
            raise SevenZipError("not a 7z archive")
        if zlib.crc32(start[12:32]) != struct.unpack("<I", start[8:12])[0]:
            raise SevenZipError("start header CRC mismatch")
        next_offset, next_size, next_crc = struct.unpack("<QQI", start[12:32])
        if START_HEADER_SIZE + next_offset + next_size != file_size:
            raise SevenZipError("next header does not end at end of file")
        fh.seek(START_HEADER_SIZE + next_offset)
        header = fh.read(next_size)
        if zlib.crc32(header) != next_crc:
            raise SevenZipError("next header CRC mismatch")
        while header[0] == K_ENCODED_HEADER:
            r = Reader(header)
            r.byte()
            enc = read_streams_info(r)
            if len(enc.folders) != 1:
                raise SevenZipError("encoded header with multiple folders")
            header = decode_small_folder(fh, enc, 0)
    r = Reader(header)
    if r.byte() != K_HEADER:
        raise SevenZipError("missing kHeader")
    streams = StreamsInfo()
    names: list[str] = []
    has_stream: list[bool] = []
    while True:
        prop = r.byte()
        if prop == K_END:
            break
        if prop == K_MAIN_STREAMS_INFO:
            streams = read_streams_info(r)
        elif prop == K_FILES_INFO:
            names, has_stream = read_files_info(r)
        else:
            raise SevenZipError(f"unsupported header property {prop:#x}")
    return Archive(size=file_size, streams=streams, names=names, has_stream=has_stream)


def iter_members(path: str, archive: Archive, wanted, chunk: int = 1 << 20):
    """Stream-decode all folders; yield (name, data) for wanted members (CRC-checked)."""
    members = archive.members()
    by_folder: dict[int, list] = {}
    for m in members:
        by_folder.setdefault(m[3], []).append(m)
    with open(path, "rb") as fh:
        for fi, folder in enumerate(archive.streams.folders):
            plan = by_folder.get(fi, [])
            if not any(wanted(m[0]) for m in plan):
                continue
            offset = START_HEADER_SIZE + archive.streams.pack_pos + sum(archive.streams.pack_sizes[:fi])
            remaining_packed = archive.streams.pack_sizes[fi]
            fh.seek(offset)
            dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=lzma_filters(folder))
            plan_iter = iter(plan)
            current = next(plan_iter, None)
            need = current[1] if current else 0
            keep = wanted(current[0]) if current else False
            buf = bytearray()
            while current is not None:
                if dec.eof:
                    raise SevenZipError("decoder ended before all members were read")
                if dec.needs_input:
                    if remaining_packed <= 0:
                        raise SevenZipError("packed stream exhausted early")
                    data = fh.read(min(chunk, remaining_packed))
                    if not data:
                        raise SevenZipError("archive truncated")
                    remaining_packed -= len(data)
                else:
                    data = b""
                piece = memoryview(dec.decompress(data, max_length=8 * chunk))
                pos = 0
                while current is not None:
                    if need == 0:
                        if keep:
                            blob = bytes(buf)
                            if current[2] is not None and zlib.crc32(blob) != current[2]:
                                raise SevenZipError(f"CRC mismatch for {current[0]}")
                            yield current[0], blob
                        buf = bytearray()
                        current = next(plan_iter, None)
                        if current is not None:
                            need = current[1]
                            keep = wanted(current[0])
                        continue
                    if pos >= len(piece):
                        break
                    take = min(need, len(piece) - pos)
                    if keep:
                        buf += piece[pos : pos + take]
                    pos += take
                    need -= take
