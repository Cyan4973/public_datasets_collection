"""Minimal pure-stdlib Parquet reader for one LIST<UINT32> column chunk (Yambda).

Derived from the accepted reader in
datasets/cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32/scripts/minipq.py
(Thrift compact footer, schema level derivation, RLE/bit-packed hybrid levels,
dictionary + PLAIN pages, range-only decoding), with these changes:

  * codec LZ4_RAW (7): a pure-Python LZ4 *block* decoder (no frame header), as
    written by Polars / parquet-rs / arrow for LZ4_RAW. liblz4 (ctypes) is used
    only as an optional independent cross-check in verify and the self-test.
  * snappy removed (not used by this file); codecs other than UNCOMPRESSED (0)
    and LZ4_RAW (7) are a hard error.
  * only physical INT32 (1) values, returned as their raw little-endian PLAIN
    bytes (never re-encoded).

Supported pages: DICTIONARY_PAGE (2, PLAIN / PLAIN_DICTIONARY), DATA_PAGE v1
(0) and DATA_PAGE_V2 (3); value encodings PLAIN (0), PLAIN_DICTIONARY (2) and
RLE_DICTIONARY (8). Anything else (DELTA_*, BYTE_STREAM_SPLIT, index pages,
other codecs, BIT_PACKED levels) raises ParquetError.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import struct

MAGIC = b"PAR1"
INT32 = 1
CODEC_UNCOMPRESSED = 0
CODEC_LZ4_RAW = 7
CODEC_NAMES = {0: "UNCOMPRESSED", 7: "LZ4_RAW"}


class ParquetError(ValueError):
    pass


class ThriftError(ParquetError):
    pass


class LZ4Error(ParquetError):
    pass


# ------------------------------------------------------------------ lz4 ----


def lz4_block_decode(src, expected: int) -> bytes:
    """Pure-Python LZ4 block-format decoder (LZ4_RAW parquet pages)."""
    out = bytearray()
    i = 0
    n = len(src)
    while True:
        if i >= n:
            raise LZ4Error("LZ4 stream ended before final literal run")
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                if i >= n:
                    raise LZ4Error("LZ4 truncated literal length")
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if i + lit > n:
            raise LZ4Error("LZ4 literal run overruns input")
        out += src[i : i + lit]
        i += lit
        if i == n:
            break
        if i + 2 > n:
            raise LZ4Error("LZ4 truncated match offset")
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0 or off > len(out):
            raise LZ4Error(f"LZ4 invalid match offset {off} at output {len(out)}")
        mlen = token & 15
        if mlen == 15:
            while True:
                if i >= n:
                    raise LZ4Error("LZ4 truncated match length")
                b = src[i]
                i += 1
                mlen += b
                if b != 255:
                    break
        mlen += 4
        start = len(out) - off
        if off >= mlen:
            out += out[start : start + mlen]
        else:
            pat = bytes(out[start:])
            reps, rem = divmod(mlen, off)
            out += pat * reps + pat[:rem]
        if len(out) > expected:
            raise LZ4Error("LZ4 output exceeds expected size")
    if len(out) != expected:
        raise LZ4Error(f"LZ4 decoded {len(out)} bytes, expected {expected}")
    return bytes(out)


_LIB = None


def liblz4():
    """Return the ctypes liblz4 handle or None when it is not installed."""
    global _LIB
    if _LIB is not None:
        return _LIB or None
    for name in (ctypes.util.find_library("lz4"), "/lib64/liblz4.so.1",
                 "/usr/lib64/liblz4.so.1", "/usr/lib/x86_64-linux-gnu/liblz4.so.1", "liblz4.so.1"):
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            continue
        lib.LZ4_decompress_safe.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.LZ4_decompress_safe.restype = ctypes.c_int
        lib.LZ4_compress_default.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.LZ4_compress_default.restype = ctypes.c_int
        lib.LZ4_compressBound.argtypes = [ctypes.c_int]
        lib.LZ4_compressBound.restype = ctypes.c_int
        _LIB = lib
        return lib
    _LIB = False
    return None


def lz4_block_decode_lib(src, expected: int) -> bytes:
    lib = liblz4()
    if lib is None:
        raise LZ4Error("liblz4 not available")
    src = bytes(src)
    dst = ctypes.create_string_buffer(max(expected, 1))
    n = lib.LZ4_decompress_safe(src, dst, len(src), expected)
    if n != expected:
        raise LZ4Error(f"liblz4 decode returned {n}, expected {expected}")
    return dst.raw[:expected]


def lz4_block_encode_lib(src: bytes) -> bytes:
    lib = liblz4()
    if lib is None:
        raise LZ4Error("liblz4 not available")
    bound = lib.LZ4_compressBound(len(src))
    dst = ctypes.create_string_buffer(bound)
    n = lib.LZ4_compress_default(src, dst, len(src), bound)
    if n <= 0:
        raise LZ4Error("liblz4 compression failed")
    return dst.raw[:n]


# ---------------------------------------------------------- thrift compact --


def _uvarint(buf, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise ParquetError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ParquetError("varint too long")


class CompactReader:
    """Generic Thrift compact protocol reader: structs become {field_id: value}."""

    def __init__(self, buf, pos=0):
        self.buf = buf
        self.pos = pos

    def byte(self):
        if self.pos >= len(self.buf):
            raise ThriftError("truncated thrift data")
        b = self.buf[self.pos]
        self.pos += 1
        return b

    def varint(self):
        result = 0
        shift = 0
        while True:
            b = self.byte()
            result |= (b & 0x7F) << shift
            if not b & 0x80:
                return result
            shift += 7
            if shift > 70:
                raise ThriftError("varint too long")

    def zigzag(self):
        v = self.varint()
        return (v >> 1) ^ -(v & 1)

    def binary(self):
        n = self.varint()
        if self.pos + n > len(self.buf):
            raise ThriftError("truncated binary")
        v = bytes(self.buf[self.pos : self.pos + n])
        self.pos += n
        return v

    def value(self, t):
        if t == 1:
            return True
        if t == 2:
            return False
        if t == 3:
            b = self.byte()
            return b - 256 if b > 127 else b
        if t in (4, 5, 6):
            return self.zigzag()
        if t == 7:
            if self.pos + 8 > len(self.buf):
                raise ThriftError("truncated double")
            v = struct.unpack_from("<d", self.buf, self.pos)[0]
            self.pos += 8
            return v
        if t == 8:
            return self.binary()
        if t in (9, 10):
            return self.list_()
        if t == 11:
            return self.map_()
        if t == 12:
            return self.struct()
        raise ThriftError(f"unknown compact type {t}")

    def list_(self):
        h = self.byte()
        size = h >> 4
        et = h & 0x0F
        if size == 15:
            size = self.varint()
        if et in (1, 2):
            return [self.byte() == 1 for _ in range(size)]
        return [self.value(et) for _ in range(size)]

    def map_(self):
        size = self.varint()
        if size == 0:
            return {}
        kv = self.byte()
        kt, vt = kv >> 4, kv & 0x0F
        return {self.value(kt): self.value(vt) for _ in range(size)}

    def struct(self):
        out = {}
        last = 0
        while True:
            h = self.byte()
            if h == 0:
                return out
            t = h & 0x0F
            delta = h >> 4
            fid = last + delta if delta else self.zigzag()
            out[fid] = self.value(t)
            last = fid


# ---------------------------------------------------------------- parquet --


def parse_trailer(trailer: bytes) -> int:
    """Return the footer (FileMetaData) length from the last 8 bytes of a file."""
    if len(trailer) != 8 or trailer[4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    return struct.unpack_from("<I", trailer, 0)[0]


def read_footer(tail: bytes, file_size: int):
    """Parse FileMetaData from trailing bytes (footer + 4-byte length + PAR1)."""
    if tail[-4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta, file_size - 8 - meta_len


def schema_leaves(meta):
    """{dotted_path: {type, converted, max_def, max_rep}} for every schema leaf."""
    schema = meta[2]
    leaves = {}
    pos = 1

    def walk(prefix, max_def, max_rep, count):
        nonlocal pos
        for _ in range(count):
            if pos >= len(schema):
                raise ParquetError("schema tree truncated")
            el = schema[pos]
            pos += 1
            name = el[4].decode()
            rep = el.get(3, 0)  # 0 required, 1 optional, 2 repeated
            d = max_def + (1 if rep in (1, 2) else 0)
            r = max_rep + (1 if rep == 2 else 0)
            path = prefix + [name]
            children = el.get(5, 0)
            if children:
                walk(path, d, r, children)
            else:
                leaves[".".join(path)] = {
                    "path": ".".join(path),
                    "type": el.get(1),
                    "converted": el.get(6),
                    "logical": el.get(10),
                    "max_def": d,
                    "max_rep": r,
                }

    walk([], 0, 0, schema[0].get(5, 0))
    if pos != len(schema):
        raise ParquetError("schema tree has trailing elements")
    return leaves


def row_groups(meta):
    out = []
    for rg in meta[4]:
        cols = {}
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(p.decode() for p in md[3])
            cols[path] = {
                "path": path,
                "type": md[1],
                "encodings": md[2],
                "codec": md[4],
                "num_values": md[5],
                "uncompressed": md[6],
                "compressed": md[7],
                "data_page_offset": md[9],
                "dictionary_page_offset": md.get(11),
                "statistics": md.get(12, {}),
            }
        out.append({"num_rows": rg[3], "columns": cols})
    return out


def chunk_range(col):
    """(absolute start offset, byte length) of one column chunk in its file."""
    start = col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(col["dictionary_page_offset"], start)
    return start, col["compressed"]


# ------------------------------------------------- RLE / bit-packed hybrid --

_UNPACK1 = [bytes((b >> i) & 1 for i in range(8)) for b in range(256)]
_UNPACK2 = [bytes((b >> (2 * i)) & 3 for i in range(4)) for b in range(256)]


def rle_hybrid_ints(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid in data[pos:end] to a list of ints."""
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    shifts = [i * bit_width for i in range(8)]
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            if bit_width == 0:
                out.extend([0] * (groups * 8))
                continue
            stop = pos + groups * bit_width
            if stop > end:
                raise ParquetError("bit-packed run truncated")
            for p in range(pos, stop, bit_width):
                chunk = int.from_bytes(data[p : p + bit_width], "little")
                out.extend([(chunk >> s) & mask for s in shifts])
            pos = stop
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos + byte_width > end:
                raise ParquetError("RLE value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    return out[:num_values]


def rle_hybrid_levels(data, pos, end, bit_width, num_values):
    """Decode hybrid-encoded levels to a bytearray, one byte per level."""
    if bit_width not in (1, 2):
        return bytearray(rle_hybrid_ints(data, pos, end, bit_width, num_values))
    table = _UNPACK1 if bit_width == 1 else _UNPACK2
    out = bytearray()
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            nbytes = (header >> 1) * bit_width
            if pos + nbytes > end:
                raise ParquetError("bit-packed level run truncated")
            out += b"".join([table[b] for b in data[pos : pos + nbytes]])
            pos += nbytes
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos >= end:
                raise ParquetError("RLE level value truncated")
            v = data[pos]
            pos += 1
            if v >> bit_width:
                raise ParquetError("RLE level value exceeds bit width")
            out += bytes([v]) * run
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    del out[num_values:]
    return out


# ------------------------------------------------------------ page reader --


def _page_header(chunk, rel):
    reader = CompactReader(chunk, rel)
    ph = reader.struct()
    return ph, reader.pos - rel


def decompress(codec, payload, size, lz4=lz4_block_decode):
    if codec == CODEC_UNCOMPRESSED:
        out = bytes(payload)
    elif codec == CODEC_LZ4_RAW:
        out = lz4(payload, size)
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != size:
        raise ParquetError("page uncompressed size mismatch")
    return out


def walk_pages(chunk: bytes, col):
    """Walk page headers of a complete column chunk without decoding payloads."""
    pos = 0
    pages = {}
    values = 0
    while pos < len(chunk):
        ph, hlen = _page_header(chunk, pos)
        pt, comp = ph[1], ph[3]
        pages[pt] = pages.get(pt, 0) + 1
        if pt == 0:
            values += ph[5][1]
        elif pt == 3:
            values += ph[8][1]
        elif pt != 2:
            raise ParquetError(f"unexpected page type {pt}")
        pos += hlen + comp
    if pos != len(chunk):
        raise ParquetError("pages overrun the column chunk")
    if values != col["num_values"]:
        raise ParquetError(f"page value counts {values} != column num_values {col['num_values']}")
    return {"pages": pages, "values": values}


def read_u32_list_chunk(chunk: bytes, col, leaf, lz4=lz4_block_decode, stats=None, allow_partial=False):
    """Decode one INT32 list column chunk held entirely in `chunk`.

    Returns (rep_levels, def_levels, values): levels are bytearrays with one byte
    per level slot; values are the concatenated little-endian PLAIN 4-byte values
    of the present (def == max_def) slots in order. With allow_partial (probing
    only) decoding stops at the first page that is not fully contained.
    """
    if col["type"] != INT32 or leaf["type"] != INT32:
        raise ParquetError(f"column {col['path']} is not INT32")
    max_def, max_rep = leaf["max_def"], leaf["max_rep"]
    dbw, rbw = max_def.bit_length(), max_rep.bit_length()
    codec = col["codec"]
    if codec not in CODEC_NAMES:
        raise ParquetError(f"unsupported codec {codec}")
    dictionary = None
    reps = bytearray()
    defs = bytearray()
    values = []
    seen = 0
    pos = 0
    counts = {}
    n = len(chunk)
    while seen < col["num_values"]:
        if pos >= n:
            if allow_partial:
                break
            raise ParquetError("column chunk ended before num_values")
        try:
            ph, hlen = _page_header(chunk, pos)
        except ThriftError:
            if allow_partial:
                break
            raise
        pt, unc, comp = ph[1], ph[2], ph[3]
        if pos + hlen + comp > n:
            if allow_partial:
                break
            raise ParquetError("page payload truncated")
        payload = chunk[pos + hlen : pos + hlen + comp]
        pos += hlen + comp
        if pt == 2:
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one column chunk")
            data = decompress(codec, payload, unc, lz4)
            if len(data) != dh[1] * 4:
                raise ParquetError("dictionary page size does not match its value count")
            dictionary = [data[i : i + 4] for i in range(0, len(data), 4)]
            counts["dictionary"] = counts.get("dictionary", 0) + 1
            continue
        if pt == 0:
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = decompress(codec, payload, unc, lz4)
            p = 0
            if max_rep:
                if dh.get(4, 3) != 3:
                    raise ParquetError("repetition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                r = rle_hybrid_levels(data, p + 4, p + 4 + ln, rbw, nvals)
                p += 4 + ln
            else:
                r = bytearray(nvals)
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                d = rle_hybrid_levels(data, p + 4, p + 4 + ln, dbw, nvals)
                p += 4 + ln
            else:
                d = bytearray(nvals)
            body, bp = data, p
            kind = "v1"
        elif pt == 3:
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            raw = bytes(payload)
            if rl + dl > len(raw):
                raise ParquetError("v2 level sections exceed page")
            r = rle_hybrid_levels(raw, 0, rl, rbw, nvals) if max_rep else bytearray(nvals)
            d = rle_hybrid_levels(raw, rl, rl + dl, dbw, nvals) if max_def else bytearray(nvals)
            rest = raw[rl + dl :]
            body = decompress(codec, rest, unc - rl - dl, lz4) if dh.get(7, True) else rest
            bp = 0
            kind = "v2"
        else:
            raise ParquetError(f"unsupported page type {pt}")
        if len(r) != nvals or len(d) != nvals:
            raise ParquetError("level count mismatch")
        present = d.count(max_def) if max_def else nvals
        if enc == 0:
            if len(body) - bp != present * 4:
                raise ParquetError(f"PLAIN page holds {len(body) - bp} bytes for {present} values")
            values.append(bytes(body[bp:]))
            ename = "plain"
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            bw = body[bp]
            if bw > 32:
                raise ParquetError("dictionary index bit width too large")
            idx = rle_hybrid_ints(body, bp + 1, len(body), bw, present)
            try:
                values.append(b"".join([dictionary[i] for i in idx]))
            except IndexError:
                raise ParquetError("dictionary index out of range") from None
            ename = "dict"
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        key = f"{kind}_{ename}"
        counts[key] = counts.get(key, 0) + 1
        reps += r
        defs += d
        seen += nvals
    if not allow_partial:
        if seen != col["num_values"]:
            raise ParquetError("column value count mismatch")
        if pos != n:
            raise ParquetError("column chunk has trailing bytes after the last page")
    if stats is not None:
        for k, v in counts.items():
            stats[k] = stats.get(k, 0) + v
    return reps, defs, b"".join(values)


def split_lists(reps, defs, values, max_def):
    """Split decoded levels into rows.

    Yields (row_index, kind, value_bytes) where kind is "values", "null" or
    "empty". A null element inside a list (0 < def < max_def at a non-empty
    position) is a hard error. Rows start where the repetition level is 0.
    """
    n = len(reps)
    if n != len(defs):
        raise ParquetError("level arrays differ in length")
    if n and reps[0] != 0:
        raise ParquetError("first repetition level is not 0")
    all_present = defs.count(max_def) == n
    if all_present and len(values) != 4 * n:
        raise ParquetError("value bytes do not match level count")
    row = 0
    a = 0
    vpos = 0
    while a < n:
        b = reps.find(0, a + 1)
        if b < 0:
            b = n
        if all_present:
            yield row, "values", values[4 * a : 4 * b]
        else:
            d = defs[a:b]
            k = d.count(max_def)
            if k == b - a:
                yield row, "values", values[vpos : vpos + 4 * k]
                vpos += 4 * k
            elif b - a == 1 and d[0] < max_def - 1:
                yield row, ("null" if d[0] == 0 else "empty"), b""
            else:
                raise ParquetError(f"row {row} holds null list elements (definition levels {sorted(set(d))})")
        row += 1
        a = b
    if not all_present and vpos != len(values):
        raise ParquetError("value bytes left over after splitting rows")
