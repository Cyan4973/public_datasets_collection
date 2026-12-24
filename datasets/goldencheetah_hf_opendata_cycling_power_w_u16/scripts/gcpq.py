"""Minimal pure-stdlib Parquet column-chunk reader for the GoldenCheetah
OpenData Hugging Face mirror (GoldenCheetah/opendata-test, parquet-cpp-arrow
26.0.1 writer).

The Thrift compact reader, footer parser and RLE/bit-packed hybrid decoder
follow datasets/awsbc_btc_tx_virtual_size_vbytes_u16/scripts/btcpq.py. What is
new here is the physical-type / encoding / codec coverage this source needs.

Scope (everything else is a hard error):
  * flat schema of top-level primitive columns, max definition level 0 or 1,
    no repetition levels
  * codecs UNCOMPRESSED (0) and ZSTD (6); ZSTD through the stdlib
    `compression.zstd` module (Python >= 3.14) or, if that is missing, the
    `zstd` command-line tool
  * DICTIONARY_PAGE, DATA_PAGE (v1) and DATA_PAGE_V2
  * FLOAT (4): PLAIN (0) and BYTE_STREAM_SPLIT (9)
  * INT64 (2) and BYTE_ARRAY (6): PLAIN (0), PLAIN_DICTIONARY (2) and
    RLE_DICTIONARY (8), including a switch from dictionary to PLAIN pages
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from array import array

MAGIC = b"PAR1"
INT64 = 2
FLOAT = 4
BYTE_ARRAY = 6
LITTLE = sys.byteorder == "little"

try:  # Python 3.14+
    from compression import zstd as _zstd  # type: ignore
except ImportError:  # pragma: no cover - exercised only on older Pythons
    _zstd = None


class ParquetError(ValueError):
    pass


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


# ------------------------------------------------------------------ zstd ----


def zstd_decompress(payload, size):
    """Decompress one ZSTD frame sequence whose decoded size is known."""
    if _zstd is not None:
        try:
            out = _zstd.decompress(bytes(payload))
        except _zstd.ZstdError as e:
            raise ParquetError(f"corrupt ZSTD page: {e}") from None
    else:
        exe = shutil.which("zstd")
        if not exe:
            raise ParquetError("ZSTD needs Python >= 3.14 (compression.zstd) or the zstd CLI")
        res = subprocess.run([exe, "-d", "-c", "-q"], input=bytes(payload), stdout=subprocess.PIPE, check=False)
        if res.returncode != 0:
            raise ParquetError("zstd CLI failed to decompress a page")
        out = res.stdout
    if len(out) != size:
        raise ParquetError(f"zstd page size mismatch {len(out)} != {size}")
    return out


def decompress(codec, payload, size):
    if codec == 0:
        out = bytes(payload)
        if len(out) != size:
            raise ParquetError(f"uncompressed page size mismatch {len(out)} != {size}")
        return out
    if codec == 6:
        return zstd_decompress(payload, size)
    raise ParquetError(f"unsupported codec {codec}")


# ---------------------------------------------------------- thrift compact --


class CompactReader:
    """Generic Thrift compact protocol reader: structs become {field_id: value}."""

    def __init__(self, buf, pos=0):
        self.buf = buf
        self.pos = pos

    def byte(self):
        if self.pos >= len(self.buf):
            raise ParquetError("truncated thrift data")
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
                raise ParquetError("thrift varint too long")

    def zigzag(self):
        v = self.varint()
        return (v >> 1) ^ -(v & 1)

    def binary(self):
        n = self.varint()
        if self.pos + n > len(self.buf):
            raise ParquetError("truncated thrift binary")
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
                raise ParquetError("truncated thrift double")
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
        raise ParquetError(f"unknown thrift compact type {t}")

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


# ---------------------------------------------------------------- footer ----


def footer_length(last8: bytes) -> int:
    if len(last8) != 8 or last8[4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    return struct.unpack_from("<I", last8, 0)[0]


def read_footer(tail: bytes):
    """Parse FileMetaData from a buffer that is exactly <meta><len:u32><PAR1>."""
    meta_len = footer_length(tail[-8:])
    if meta_len + 8 != len(tail):
        raise ParquetError(f"footer tail is {len(tail)} bytes, expected {meta_len + 8}")
    reader = CompactReader(tail, 0)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta


def schema_columns(meta):
    """Ordered list of (name, physical_type, repetition) of the top-level
    primitive columns. Nested groups (list metrics of the activities table)
    are walked and skipped; they are never decoded."""
    els = meta[2]
    if not els or not els[0].get(5):
        raise ParquetError("schema root has no children")

    def skip(p):
        n = els[p].get(5, 0)
        p += 1
        for _ in range(n):
            if p >= len(els):
                raise ParquetError("schema tree truncated")
            p = skip(p)
        return p

    out = []
    seen = set()
    pos = 1
    for _ in range(els[0][5]):
        if pos >= len(els):
            raise ParquetError("schema tree truncated")
        el = els[pos]
        if el.get(5):
            pos = skip(pos)
            continue
        name = el[4].decode()
        if name in seen:
            raise ParquetError(f"duplicate top-level column {name}")
        seen.add(name)
        out.append((name, el.get(1), el.get(3, 0)))
        pos += 1
    if pos != len(els):
        raise ParquetError("schema has elements beyond the root's children")
    return out


def row_groups(meta, names):
    """Per row group: {"num_rows", "cols": {name: chunk info}} for `names`."""
    cols_schema = {c[0]: c for c in schema_columns(meta)}
    for n in names:
        if n not in cols_schema:
            raise ParquetError(f"schema lacks column {n}")
    out = []
    for rg in meta[4]:
        cols = {}
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(p.decode() for p in md[3])
            if path not in names:
                continue
            dpo = md[9]
            dico = md.get(11)
            start = min(dpo, dico) if dico else dpo
            st = md.get(12) or {}
            cols[path] = {
                "type": md[1],
                "encodings": list(md[2]),
                "codec": md[4],
                "num_values": md[5],
                "uncompressed": md[6],
                "start": start,
                "length": md[7],
                "null_count": st.get(3),
                "min": st.get(6, st.get(2)),
                "max": st.get(5, st.get(1)),
                "max_def": 1 if cols_schema[path][2] == 1 else 0,
            }
        missing = [n for n in names if n not in cols]
        if missing:
            raise ParquetError(f"row group lacks columns {missing}")
        out.append({"num_rows": rg[3], "cols": cols})
    return out


# ------------------------------------------------------------ RLE hybrid ----


def rle_hybrid(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid encoding in data[pos:end] to a list."""
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:  # bit-packed groups of 8 values
            count = (header >> 1) * 8
            nbytes = (count * bit_width + 7) // 8
            if pos + nbytes > end:
                need = ((num_values - len(out)) * bit_width + 7) // 8
                if pos + need > end:
                    raise ParquetError("bit-packed run truncated")
                nbytes = end - pos
            chunk = int.from_bytes(data[pos : pos + nbytes], "little")
            pos += nbytes
            if bit_width == 0:
                out.extend([0] * count)
            else:
                out.extend([(chunk >> (i * bit_width)) & mask for i in range(count)])
        else:  # RLE run
            run = header >> 1
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values]


# ---------------------------------------------------------- value decode ----


def _plain(ptype, data, pos, count):
    """PLAIN-decode `count` values; returns (list_or_array, end)."""
    if ptype == FLOAT:
        end = pos + 4 * count
        if end > len(data):
            raise ParquetError("PLAIN FLOAT values truncated")
        a = array("f")
        a.frombytes(data[pos:end])
        if not LITTLE:
            a.byteswap()
        return a, end
    if ptype == INT64:
        end = pos + 8 * count
        if end > len(data):
            raise ParquetError("PLAIN INT64 values truncated")
        a = array("q")
        a.frombytes(data[pos:end])
        if not LITTLE:
            a.byteswap()
        return a, end
    if ptype == BYTE_ARRAY:
        out = []
        n = len(data)
        for _ in range(count):
            if pos + 4 > n:
                raise ParquetError("PLAIN BYTE_ARRAY length truncated")
            ln = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            if pos + ln > n:
                raise ParquetError("PLAIN BYTE_ARRAY value truncated")
            out.append(bytes(data[pos : pos + ln]))
            pos += ln
        return out, pos
    raise ParquetError(f"unsupported physical type {ptype}")


def byte_stream_split_float(data, count):
    """Re-interleave BYTE_STREAM_SPLIT FLOAT data: stream k holds byte k of
    every value, so value i is data[i], data[n+i], data[2n+i], data[3n+i]."""
    if len(data) != 4 * count:
        raise ParquetError(f"BYTE_STREAM_SPLIT size {len(data)} != 4*{count}")
    out = bytearray(4 * count)
    for k in range(4):
        out[k::4] = data[k * count : (k + 1) * count]
    a = array("f")
    a.frombytes(bytes(out))
    if not LITTLE:
        a.byteswap()
    return a


def decode_chunk(buf, info, stats=None):
    """Decode one column chunk held entirely in `buf`.

    Returns (defs, values): defs is a bytearray with one 0/1 entry per row
    (all 1 when the column is required) and values holds the present values
    in row order (array('f') for FLOAT, array('q') for INT64, list of bytes
    for BYTE_ARRAY). The page walk must consume exactly len(buf) bytes and
    agree with the footer's value count and uncompressed size.
    """
    ptype = info["type"]
    max_def = info["max_def"]
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    codec = info["codec"]
    total = info["num_values"]
    defs = bytearray()
    values = array("f") if ptype == FLOAT else array("q") if ptype == INT64 else []
    dictionary = None
    pos = 0
    seen = 0
    unc_total = 0
    while seen < total:
        if pos >= len(buf):
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        hdr_len = reader.pos - pos
        ptype_page, unc, comp = ph[1], ph[2], ph[3]
        body_start = reader.pos
        body_end = body_start + comp
        if body_end > len(buf):
            raise ParquetError("page payload truncated")
        payload = buf[body_start:body_end]
        pos = body_end
        unc_total += hdr_len + unc
        if stats is not None:
            k = f"page_type_{ptype_page}"
            stats[k] = stats.get(k, 0) + 1
        if ptype_page == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one chunk")
            if ptype == FLOAT:
                raise ParquetError("dictionary page on a FLOAT column")
            data = decompress(codec, payload, unc)
            dictionary, used = _plain(ptype, data, 0, dh[1])
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if ptype_page == 0:  # v1: levels and values compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("v1 definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, 0)[0]
                if 4 + ln > len(data):
                    raise ParquetError("v1 definition levels overrun page")
                d = rle_hybrid(data, 4, 4 + ln, 1, nvals)
                p = 4 + ln
            else:
                d = None
            data = data[p:]
        elif ptype_page == 3:  # v2: levels uncompressed before the values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl:
                raise ParquetError("repetition levels are not supported")
            if dl > comp:
                raise ParquetError("v2 definition levels overrun page")
            if max_def:
                d = rle_hybrid(payload, 0, dl, 1, nvals)
            else:
                if dl:
                    raise ParquetError("definition levels on a required column")
                d = None
            body = payload[dl:]
            if dh.get(7, True):
                data = decompress(codec, body, unc - dl)
            else:
                if unc - dl != len(body):
                    raise ParquetError("v2 uncompressed body size mismatch")
                data = bytes(body)
            if d is not None and dh.get(2) is not None and dh[2] != nvals - sum(d):
                raise ParquetError("v2 num_nulls disagrees with definition levels")
        else:
            raise ParquetError(f"unsupported page type {ptype_page}")
        if d is None:
            present = nvals
            defs.extend(b"\x01" * nvals)
        else:
            present = sum(d)
            defs.extend(bytes(d))
        if enc == 0:
            vals, used = _plain(ptype, data, 0, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
            values.extend(vals)
        elif enc == 9:
            if ptype != FLOAT:
                raise ParquetError("BYTE_STREAM_SPLIT only supported for FLOAT")
            values.extend(byte_stream_split_float(data, present))
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = data[0]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(data, 1, len(data), bw, present)
                nd = len(dictionary)
                if max(idx) >= nd:
                    raise ParquetError("dictionary index out of range")
                values.extend(dictionary[i] for i in idx)
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        seen += nvals
        if stats is not None:
            k = f"encoding_{enc}"
            stats[k] = stats.get(k, 0) + 1
    if seen != total:
        raise ParquetError(f"column value count mismatch {seen} != {total}")
    if pos != len(buf):
        raise ParquetError(f"column chunk has {len(buf) - pos} trailing bytes")
    if unc_total != info["uncompressed"]:
        raise ParquetError(f"total_uncompressed_size mismatch {unc_total} != {info['uncompressed']}")
    if info.get("null_count") is not None and info["null_count"] != len(defs) - sum(defs):
        raise ParquetError("chunk null count disagrees with footer statistics")
    return defs, values


def expand(defs, values):
    """Row-aligned list with None for null rows."""
    out = [None] * len(defs)
    it = iter(values)
    n = 0
    for i, d in enumerate(defs):
        if d:
            out[i] = next(it)
            n += 1
    if n != len(values):
        raise ParquetError("definition levels and value count disagree")
    return out
