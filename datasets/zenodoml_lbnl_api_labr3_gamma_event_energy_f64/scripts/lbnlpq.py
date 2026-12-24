"""Minimal pure-stdlib Parquet column-chunk reader for the LBNL API run files.

Derived from the reader of the accepted recipe
datasets/hf_qualikiz_imas_jet_linear_growth_rate_f64/scripts/qlkpq.py (Thrift
compact footer, PLAIN dictionary page, RLE_DICTIONARY v1/v2 data pages through
the RLE/bit-packed hybrid, PLAIN fallback pages), with two additions taken
from / needed by this source:

  * codec SNAPPY (1): raw snappy block decoder copied from the accepted
    datasets/cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32/scripts/minipq.py
    (RUN-2024-08-21-00020 is written with SNAPPY; the 12 other runs use ZSTD);
  * physical type BOOLEAN (0) with PLAIN (bit-packed, LSB first) and RLE (3)
    value encodings, used only for the `LaBr[y/n]` consistency check.

ZSTD (6) is decompressed with Python 3.14 stdlib compression.zstd, falling back
to the `zstd` command-line tool when that module is unavailable.

DOUBLE PLAIN values are 8-byte little-endian IEEE 754 read with array('d'),
so bit patterns are preserved exactly. Self-test: scripts/selftest_pq.py.
"""

import shutil
import struct
import subprocess
import sys
from array import array

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover - checked at runtime
    _zstd = None

MAGIC = b"PAR1"
BOOLEAN = 0
INT64 = 2
DOUBLE = 5
LITTLE = sys.byteorder == "little"


class ParquetError(Exception):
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


# ---------------------------------------------------------------- snappy ----


def snappy_decompress(buf):
    """Decode one raw (unframed) snappy block (copied from minipq.py)."""
    buf = bytes(buf)
    expected, pos = _uvarint(buf, 0)
    out = bytearray()
    n = len(buf)
    while pos < n:
        tag = buf[pos]
        pos += 1
        kind = tag & 3
        if kind == 0:  # literal
            length = tag >> 2
            if length >= 60:
                extra = length - 59
                if pos + extra > n:
                    raise ParquetError("snappy: truncated literal length")
                length = int.from_bytes(buf[pos : pos + extra], "little")
                pos += extra
            length += 1
            end = pos + length
            if end > n:
                raise ParquetError("snappy: truncated literal")
            out += buf[pos:end]
            pos = end
            continue
        if kind == 1:  # copy, 1-byte offset
            if pos >= n:
                raise ParquetError("snappy: truncated copy-1")
            length = ((tag >> 2) & 7) + 4
            offset = ((tag >> 5) << 8) | buf[pos]
            pos += 1
        elif kind == 2:  # copy, 2-byte offset
            if pos + 2 > n:
                raise ParquetError("snappy: truncated copy-2")
            length = (tag >> 2) + 1
            offset = buf[pos] | (buf[pos + 1] << 8)
            pos += 2
        else:  # copy, 4-byte offset
            if pos + 4 > n:
                raise ParquetError("snappy: truncated copy-4")
            length = (tag >> 2) + 1
            offset = int.from_bytes(buf[pos : pos + 4], "little")
            pos += 4
        olen = len(out)
        if offset == 0 or offset > olen:
            raise ParquetError(f"snappy: bad copy offset {offset} at output {olen}")
        start = olen - offset
        if offset >= length:
            out += out[start : start + length]
        else:
            pattern = out[start:]
            reps = length // offset + 1
            out += (pattern * reps)[:length]
        if len(out) > expected:
            raise ParquetError("snappy: output exceeds header length")
    if len(out) != expected:
        raise ParquetError(f"snappy: length mismatch header {expected} decoded {len(out)}")
    return bytes(out)


def zstd_decompress(payload):
    if _zstd is not None:
        return _zstd.decompress(bytes(payload))
    exe = shutil.which("zstd")
    if exe is None:
        raise ParquetError("ZSTD needs Python >= 3.14 (compression.zstd) or the zstd CLI")
    r = subprocess.run([exe, "-d", "-c", "-q"], input=bytes(payload), capture_output=True)
    if r.returncode != 0:
        raise ParquetError(f"zstd CLI failed: {r.stderr.decode(errors='replace')[:200]}")
    return r.stdout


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


def read_footer(tail):
    """Parse FileMetaData from a buffer that ends with <meta><len:u32><PAR1>."""
    if len(tail) < 8 or tail[-4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta


def schema_leaves(meta):
    """Return [(name, physical_type, repetition_type)] for a flat schema."""
    leaves = []
    root = meta[2][0]
    if root.get(5) != len(meta[2]) - 1:
        raise ParquetError("schema root child count mismatch (nested schema?)")
    for el in meta[2][1:]:
        if el.get(5):
            raise ParquetError("nested schemas are not supported")
        leaves.append((el[4].decode(), el.get(1), el.get(3, 0)))
    return leaves


def column_chunks(meta, names):
    """Per row group: (num_rows, {name: chunk info}) for the requested columns."""
    out = []
    for rg in meta[4]:
        cols = {}
        for cc in rg[1]:
            if cc.get(1):
                raise ParquetError("external column chunk files are not supported")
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
                "stat_min": st.get(6),
                "stat_max": st.get(5),
            }
        missing = [n for n in names if n not in cols]
        if missing:
            raise ParquetError(f"row group lacks columns {missing}")
        out.append((rg[3], cols))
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
        if header & 1:  # bit-packed groups of 8 values, bit_width bytes each
            groups = header >> 1
            count = groups * 8
            nbytes = groups * bit_width
            if bit_width == 0:
                out.extend([0] * count)
                continue
            if pos + nbytes > end:
                need = ((num_values - len(out)) * bit_width + 7) // 8
                if pos + need > end:
                    raise ParquetError("bit-packed run truncated")
                raw = bytes(data[pos:end]) + bytes(pos + nbytes - end)
                pos = end
            else:
                raw = data[pos : pos + nbytes]
                pos += nbytes
            shifts = [k * bit_width for k in range(8)]
            frm = int.from_bytes
            for g in range(0, nbytes, bit_width):
                v = frm(raw[g : g + bit_width], "little")
                out.extend([(v >> s) & mask for s in shifts])
        else:  # RLE run
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values]


# ----------------------------------------------------------- page decode ----


def decompress(codec, payload, size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 1:
        out = snappy_decompress(payload)
    elif codec == 6:
        out = zstd_decompress(payload)
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != size:
        raise ParquetError(f"page uncompressed size mismatch {len(out)} != {size}")
    return out


def _plain_double(data, pos, count):
    end = pos + 8 * count
    if end > len(data):
        raise ParquetError("PLAIN DOUBLE values truncated")
    a = array("d")
    a.frombytes(data[pos:end])
    if not LITTLE:
        a.byteswap()
    return a, end


def _plain_bool(data, pos, count):
    nbytes = (count + 7) // 8
    end = pos + nbytes
    if end > len(data):
        raise ParquetError("PLAIN BOOLEAN values truncated")
    out = bytearray(count)
    for i in range(count):
        out[i] = (data[pos + (i >> 3)] >> (i & 7)) & 1
    return out, end


def decode_chunk(buf, info, max_def, stats=None):
    """Decode one DOUBLE or BOOLEAN column chunk held in `buf`.

    Returns (defs, values): defs is a bytearray with one 0/1 entry per row
    (all 1 when max_def == 0); values holds the present values in row order,
    an array('d') for DOUBLE or a bytearray of 0/1 for BOOLEAN. The page walk
    must consume exactly len(buf) bytes and reproduce the footer's
    total_uncompressed_size and num_values.
    """
    ptype_col = info["type"]
    if ptype_col == DOUBLE:
        plain = _plain_double
        values = array("d")
    elif ptype_col == BOOLEAN:
        plain = _plain_bool
        values = bytearray()
    else:
        raise ParquetError(f"unsupported physical type {ptype_col}")
    if max_def not in (0, 1):
        raise ParquetError("only flat optional/required columns are supported")
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    codec = info["codec"]
    total = info["num_values"]
    defs = bytearray()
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
        ptype, unc, comp = ph[1], ph[2], ph[3]
        body_start = reader.pos
        body_end = body_start + comp
        if body_end > len(buf):
            raise ParquetError("page payload truncated")
        payload = buf[body_start:body_end]
        pos = body_end
        unc_total += hdr_len + unc
        if stats is not None:
            key = f"page_type_{ptype}"
            stats[key] = stats.get(key, 0) + 1
        if ptype == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one chunk")
            if seen:
                raise ParquetError("dictionary page after data pages")
            data = decompress(codec, payload, unc)
            dictionary, used = plain(data, 0, dh[1])
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            if stats is not None:
                stats["dictionary_size"] = len(dictionary)
            continue
        if ptype == 0:  # data page v1: levels and values compressed together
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
            v1 = True
        elif ptype == 3:  # data page v2: levels stored uncompressed before values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl:
                raise ParquetError("repetition levels are not supported")
            if dl > comp:
                raise ParquetError("v2 definition levels overrun page")
            d = rle_hybrid(payload, 0, dl, 1, nvals) if max_def else None
            body = payload[dl:]
            if dh.get(7, True):
                data = decompress(codec, body, unc - dl)
            else:
                if unc - dl != len(body):
                    raise ParquetError("v2 uncompressed body size mismatch")
                data = bytes(body)
            p = 0
            v1 = False
        else:
            raise ParquetError(f"unsupported page type {ptype}")
        if d is None:
            present = nvals
            defs.extend(b"\x01" * nvals)
        else:
            present = sum(d)
            defs.extend(bytes(d))
        if enc == 0:
            vals, used = plain(data, p, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
            values.extend(vals)
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = data[p]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(data, p + 1, len(data), bw, present)
                nd = len(dictionary)
                if max(idx) >= nd:
                    raise ParquetError("dictionary index out of range")
                values.extend(dictionary[i] for i in idx)
        elif enc == 3 and ptype_col == BOOLEAN:
            # RLE booleans: 4-byte length prefix, then hybrid runs of width 1
            if present:
                if p + 4 > len(data):
                    raise ParquetError("RLE boolean length truncated")
                ln = struct.unpack_from("<I", data, p)[0]
                if p + 4 + ln != len(data):
                    raise ParquetError("RLE boolean payload length mismatch")
                values.extend(rle_hybrid(data, p + 4, p + 4 + ln, 1, present))
        else:
            raise ParquetError(f"unsupported value encoding {enc} for type {ptype_col}")
        seen += nvals
        if stats is not None:
            key = f"encoding_{enc}"
            stats[key] = stats.get(key, 0) + 1
    if seen != total:
        raise ParquetError(f"column value count mismatch {seen} != {total}")
    if pos != len(buf):
        raise ParquetError(f"column chunk has {len(buf) - pos} trailing bytes")
    if unc_total != info["uncompressed"]:
        raise ParquetError(f"total_uncompressed_size mismatch {unc_total} != {info['uncompressed']}")
    return defs, values
