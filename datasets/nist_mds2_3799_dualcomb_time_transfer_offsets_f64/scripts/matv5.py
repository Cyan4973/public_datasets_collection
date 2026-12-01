#!/usr/bin/env python3
"""Minimal pure-stdlib MATLAB MAT-file v5 reader for real double column vectors.

Scope (deliberately narrow, everything else is rejected):
  * 128-byte header, text starting with "MATLAB 5.0 MAT-file", version 0x0100,
    little-endian indicator "IM";
  * top-level elements miCOMPRESSED (15, one zlib stream holding a miMATRIX)
    or miMATRIX (14);
  * miMATRIX of class mxDOUBLE_CLASS (6), not complex/global/logical, with a
    miDOUBLE (9) real part of exactly prod(dims) values.
Sub-element tags handle the small-data-element packing (type in the low 16
bits, byte count in the high 16 bits, payload in the next 4 bytes).

Subcommands:
  inspect <file.mat>      print the top-level element table (no data copy)
  selftest                build synthetic MAT v5 files and check the reader
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import struct
import sys
import tempfile
import zlib

HEADER_LEN = 128
MI_INT8 = 1
MI_INT32 = 5
MI_UINT32 = 6
MI_DOUBLE = 9
MI_MATRIX = 14
MI_COMPRESSED = 15
MX_DOUBLE_CLASS = 6
FLAG_COMPLEX = 0x0800
FLAG_GLOBAL = 0x0400
FLAG_LOGICAL = 0x0200
READ_CHUNK = 1 << 20


class MatError(ValueError):
    pass


def read_header(fh) -> str:
    header = fh.read(HEADER_LEN)
    if len(header) != HEADER_LEN:
        raise MatError("file shorter than the 128-byte MAT header")
    text = header[:116]
    if not text.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatError(f"not a MAT v5 file: {text[:40]!r}")
    if header[126:128] != b"IM":
        raise MatError(f"unsupported endian indicator {header[126:128]!r} (need little-endian 'IM')")
    (version,) = struct.unpack_from("<H", header, 124)
    if version != 0x0100:
        raise MatError(f"unsupported MAT version 0x{version:04x}")
    return text.rstrip(b" \x00").decode("ascii", "replace")


class _Source:
    """Sequential reader over the bytes of one miMATRIX (incl. its own tag)."""

    def __init__(self, fh, data_offset: int, nbytes: int, compressed: bool):
        self.fh = fh
        self.remaining_in = nbytes
        self.compressed = compressed
        self.decomp = zlib.decompressobj() if compressed else None
        self.buf = bytearray()
        self.consumed = 0
        fh.seek(data_offset)

    def _fill(self, need: int) -> None:
        while len(self.buf) < need:
            if self.remaining_in <= 0:
                if self.compressed and not self.decomp.eof:
                    tail = self.decomp.flush()
                    if tail:
                        self.buf += tail
                        continue
                raise MatError("element ended before the expected matrix bytes")
            block = self.fh.read(min(READ_CHUNK, self.remaining_in))
            if not block:
                raise MatError("file truncated inside an element")
            self.remaining_in -= len(block)
            if self.compressed:
                if self.decomp.eof:
                    raise MatError("compressed data continues after the zlib stream end")
                self.buf += self.decomp.decompress(block)
            else:
                self.buf += block

    def read(self, n: int) -> bytes:
        self._fill(n)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        self.consumed += n
        return out

    def copy(self, n: int, sink) -> None:
        """Stream n bytes to sink(bytes) without holding them all in memory."""
        left = n
        while left:
            if not self.buf:
                self._fill(1)
            take = min(left, len(self.buf), READ_CHUNK * 8)
            sink(bytes(self.buf[:take]))
            del self.buf[:take]
            left -= take
            self.consumed += take

    def skip_rest(self) -> None:
        self.fh.seek(self.remaining_in, os.SEEK_CUR)
        self.remaining_in = 0

    def finish(self) -> None:
        """Require the element to be consumed exactly (zlib stream at EOF, no slack)."""
        if self.compressed:
            while self.remaining_in > 0:
                block = self.fh.read(min(READ_CHUNK, self.remaining_in))
                if not block:
                    raise MatError("file truncated inside an element")
                self.remaining_in -= len(block)
                self.buf += self.decomp.decompress(block)
            self.buf += self.decomp.flush()
            if not self.decomp.eof:
                raise MatError("zlib stream did not terminate at the element boundary")
            if self.decomp.unused_data:
                raise MatError("bytes left after the zlib stream inside the element")
        elif self.remaining_in:
            raise MatError("uncompressed element not fully consumed")
        if self.buf:
            raise MatError(f"{len(self.buf)} decoded bytes left after the matrix")


def _read_tag(src: _Source) -> tuple[int, int, bytes | None]:
    """Return (type, nbytes, small_payload_or_None)."""
    raw = src.read(8)
    word, second = struct.unpack("<II", raw)
    if word >> 16:
        return word & 0xFFFF, word >> 16, raw[4 : 4 + (word >> 16)]
    return word, second, None


def _read_sub(src: _Source, want_type: int, what: str) -> bytes:
    dtype, n, small = _read_tag(src)
    if dtype != want_type:
        raise MatError(f"{what}: expected data type {want_type}, found {dtype}")
    if small is not None:
        return small
    data = src.read(n)
    pad = (-n) % 8
    if pad:
        src.read(pad)
    return data


def open_matrix(fh, element: dict) -> tuple[dict, _Source]:
    """Parse a top-level element up to the start of its real data."""
    src = _Source(fh, element["data_offset"], element["nbytes"], element["type"] == MI_COMPRESSED)
    if element["type"] == MI_COMPRESSED:
        mtype, mlen, small = _read_tag(src)
        if mtype != MI_MATRIX or small is not None:
            raise MatError(f"compressed element does not hold a miMATRIX (type {mtype})")
        matrix_end = 8 + mlen
    else:
        src.consumed = 0
        matrix_end = element["nbytes"]
    flags_raw = _read_sub(src, MI_UINT32, "array flags")
    if len(flags_raw) != 8:
        raise MatError("array flags sub-element is not 8 bytes")
    flags, _nzmax = struct.unpack("<II", flags_raw)
    dims_raw = _read_sub(src, MI_INT32, "dimensions")
    if len(dims_raw) % 4 or len(dims_raw) < 8:
        raise MatError("bad dimensions sub-element")
    dims = struct.unpack(f"<{len(dims_raw) // 4}i", dims_raw)
    name = _read_sub(src, MI_INT8, "array name").decode("ascii")
    info = {
        "name": name,
        "class": flags & 0xFF,
        "flags": flags,
        "dims": list(dims),
        "matrix_end": matrix_end,
    }
    if info["class"] != MX_DOUBLE_CLASS:
        return info, src
    if flags & (FLAG_COMPLEX | FLAG_GLOBAL | FLAG_LOGICAL):
        raise MatError(f"{name}: complex/global/logical double arrays are not supported (flags 0x{flags:x})")
    count = 1
    for d in dims:
        if d < 0:
            raise MatError(f"{name}: negative dimension")
        count *= d
    rtype, rlen, small = _read_tag(src)
    if rtype != MI_DOUBLE:
        raise MatError(f"{name}: real part stored as type {rtype}, not miDOUBLE")
    if rlen != 8 * count:
        raise MatError(f"{name}: real part has {rlen} bytes, expected {8 * count}")
    info["value_count"] = count
    info["real_bytes"] = rlen
    info["real_small"] = small
    return info, src


def finish_matrix(info: dict, src: _Source) -> None:
    pad = (-info["real_bytes"]) % 8
    if pad and info.get("real_small") is None:
        src.read(pad)
    if src.consumed != info["matrix_end"]:
        raise MatError(
            f"{info['name']}: matrix consumed {src.consumed} bytes, declared {info['matrix_end']}"
        )
    src.finish()


def copy_real(info: dict, src: _Source, sink) -> None:
    if info.get("real_small") is not None:
        sink(info["real_small"])
    else:
        src.copy(info["real_bytes"], sink)
    finish_matrix(info, src)


def top_elements(fh, file_size: int) -> list[dict]:
    fh.seek(0)
    read_header(fh)
    offset = HEADER_LEN
    out = []
    while offset < file_size:
        fh.seek(offset)
        tag = fh.read(8)
        if len(tag) != 8:
            raise MatError(f"truncated element tag at offset {offset}")
        dtype, nbytes = struct.unpack("<II", tag)
        if dtype not in (MI_COMPRESSED, MI_MATRIX):
            raise MatError(f"unsupported top-level element type {dtype} at offset {offset}")
        if offset + 8 + nbytes > file_size:
            raise MatError(f"element at offset {offset} overruns the file")
        out.append({"offset": offset, "type": dtype, "nbytes": nbytes, "data_offset": offset + 8})
        offset += 8 + nbytes
        if dtype == MI_MATRIX:
            offset += (-nbytes) % 8
    if offset != file_size:
        raise MatError("element table does not end at end of file")
    return out


def describe(path: str) -> list[dict]:
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        elements = top_elements(fh, size)
        for element in elements:
            info, src = open_matrix(fh, element)
            element.update({k: v for k, v in info.items() if k != "real_small"})
    return elements


def iter_double_chunks(path: str, variable: str):
    """Yield the raw little-endian bytes of one named double variable, in chunks."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        for element in top_elements(fh, size):
            info, src = open_matrix(fh, element)
            if info["name"] != variable:
                continue
            if info["class"] != MX_DOUBLE_CLASS:
                raise MatError(f"{variable} is class {info['class']}, not double")
            if info.get("real_small") is not None:
                yield info, info["real_small"]
                finish_matrix(info, src)
                return
            left = info["real_bytes"]
            while left:
                if not src.buf:
                    src._fill(1)
                take = min(left, len(src.buf), READ_CHUNK * 8)
                piece = bytes(src.buf[:take])
                del src.buf[:take]
                src.consumed += take
                left -= take
                yield info, piece
            finish_matrix(info, src)
            return
    raise MatError(f"variable {variable!r} not found in {path}")


# --------------------------------------------------------------------------
# self-test


def _sub(dtype: int, data: bytes, small_ok: bool = True) -> bytes:
    if small_ok and len(data) <= 4:
        return struct.pack("<HH", dtype, len(data)) + data.ljust(4, b"\x00")
    return struct.pack("<II", dtype, len(data)) + data + b"\x00" * ((-len(data)) % 8)


def _matrix(name: str, values: list[float], cls: int = MX_DOUBLE_CLASS, flags_extra: int = 0) -> bytes:
    body = _sub(MI_UINT32, struct.pack("<II", cls | flags_extra, 0), small_ok=False)
    body += _sub(MI_INT32, struct.pack("<ii", len(values), 1), small_ok=False)
    body += _sub(MI_INT8, name.encode("ascii"))
    body += _sub(MI_DOUBLE, struct.pack(f"<{len(values)}d", *values), small_ok=False)
    return struct.pack("<II", MI_MATRIX, len(body)) + body


def _mat_file(elements: list[bytes]) -> bytes:
    text = b"MATLAB 5.0 MAT-file, Platform: SELFTEST".ljust(116, b" ")
    return text + b"\x00" * 8 + struct.pack("<H", 0x0100) + b"IM" + b"".join(elements)


def selftest() -> None:
    import random

    rng = random.Random(3799)
    long_vals = [rng.gauss(0.0, 1e-15) for _ in range(300_000)] + [float("nan")] * 3 + [0.0, -0.0]
    short_vals = [1.5, -2.25, 3.0e-15]
    other = _matrix("ints", [1.0, 2.0], cls=13)  # non-double class is listed, never copied
    compressed_long = zlib.compress(_matrix("Clock_offset_4km", long_vals), 6)
    elems = [
        struct.pack("<II", MI_COMPRESSED, len(compressed_long)) + compressed_long,
        _matrix("x", short_vals),  # uncompressed, small-data-element name tag
        struct.pack("<II", MI_COMPRESSED, len(zlib.compress(other))) + zlib.compress(other),
    ]
    blob = _mat_file(elems)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "synthetic.mat")
        with open(path, "wb") as fh:
            fh.write(blob)
        table = describe(path)
        assert [e["name"] for e in table] == ["Clock_offset_4km", "x", "ints"], table
        assert table[0]["dims"] == [len(long_vals), 1] and table[0]["value_count"] == len(long_vals)
        assert table[2]["class"] == 13
        for name, values in (("Clock_offset_4km", long_vals), ("x", short_vals)):
            out = b"".join(piece for _info, piece in iter_double_chunks(path, name))
            expect = struct.pack(f"<{len(values)}d", *values)
            assert out == expect, f"{name}: decoded bytes differ"
            sink = io.BytesIO()
            with open(path, "rb") as fh:
                el = [e for e in top_elements(fh, len(blob)) if True]
                idx = 0 if name == "Clock_offset_4km" else 1
                info, src = open_matrix(fh, el[idx])
                copy_real(info, src, sink.write)
            assert sink.getvalue() == expect
        # corruptions must fail loudly
        bad_cases = {
            "endian": blob[:126] + b"MI" + blob[128:],
            "truncated": blob[:-7],
            "wrong_real_len": _mat_file([_matrix("x", short_vals)[:-24] + b"\x00" * 24]),
        }
        # wrong real length: patch the miDOUBLE byte count
        m = bytearray(_matrix("abcdefgh", short_vals))
        pos = m.find(struct.pack("<II", MI_DOUBLE, 24))
        m[pos + 4 : pos + 8] = struct.pack("<I", 16)
        bad_cases["wrong_real_len"] = _mat_file([bytes(m)])
        c = bytearray(compressed_long)
        c[len(c) // 2] ^= 0xFF
        bad_cases["corrupt_zlib"] = _mat_file([struct.pack("<II", MI_COMPRESSED, len(c)) + bytes(c)])
        for label, data in bad_cases.items():
            with open(path, "wb") as fh:
                fh.write(data)
            try:
                for name in ("Clock_offset_4km", "x", "abcdefgh"):
                    try:
                        for _ in iter_double_chunks(path, name):
                            pass
                    except MatError as exc:
                        if "not found" in str(exc):
                            continue
                        raise
                raise AssertionError(f"corruption {label!r} was not detected")
            except (MatError, zlib.error):
                pass
    digest = hashlib.sha256(blob).hexdigest()[:16]
    print(f"matv5 selftest ok (synthetic file {len(blob)} bytes, sha256 {digest}...)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("path")
    sub.add_parser("selftest")
    args = parser.parse_args()
    if args.cmd == "selftest":
        selftest()
        return
    for element in describe(args.path):
        print(
            f"offset={element['offset']} type={element['type']} nbytes={element['nbytes']} "
            f"name={element['name']} class={element['class']} dims={element['dims']} "
            f"values={element.get('value_count')}"
        )


if __name__ == "__main__":
    main()
