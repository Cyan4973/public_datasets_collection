"""Minimal pure-stdlib Parquet reader.

Copied from the accepted recipe ons_brazil_geracao_usina_hourly_generation_kw_i32
(itself copied from hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64 /
hf_coilstellaration_coilset_field_error_curvature_f64). The snappy, thrift,
RLE-hybrid and page-walking code is unchanged; this copy adds `iter_column`,
which also decodes the fixed-width physical types INT32, INT64, INT96, FLOAT
and DOUBLE (PLAIN values and PLAIN dictionaries), because the ONS
DADOS_HIDROLOGICOS_HO parquet files store val_vazaodefluente as an optional
DOUBLE column and din_instante as INT96. `iter_byte_array_column` keeps its
original contract and is now a thin wrapper over `iter_column`.
Covered by selftest_minipq.py (synthetic files, no network).

Scope (deliberately narrow, everything else is a hard error):
  * Thrift compact protocol decoding of the footer FileMetaData and page headers
  * flat schemas whose leaf columns are BYTE_ARRAY, INT32, INT64, INT96, FLOAT
    or DOUBLE (optional or required)
  * codecs UNCOMPRESSED (0) and SNAPPY (1), raw snappy decompressed in Python
  * DICTIONARY_PAGE (PLAIN dictionary), DATA_PAGE v1 and DATA_PAGE_V2 with
    PLAIN, PLAIN_DICTIONARY or RLE_DICTIONARY value encodings
  * RLE/bit-packed hybrid definition levels (max definition level 0 or 1)
"""

from __future__ import annotations

import struct

MAGIC = b"PAR1"

# ---------------------------------------------------------------- snappy ----


class SnappyError(ValueError):
    pass


def _uvarint(buf, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise SnappyError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise SnappyError("varint too long")


def snappy_decompress(buf) -> bytes:
    """Decode one raw (unframed) snappy block."""
    buf = memoryview(buf).cast("B") if not isinstance(buf, (bytes, bytearray)) else buf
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
                    raise SnappyError("truncated literal length")
                length = int.from_bytes(buf[pos : pos + extra], "little")
                pos += extra
            length += 1
            end = pos + length
            if end > n:
                raise SnappyError("truncated literal")
            out += buf[pos:end]
            pos = end
            continue
        if kind == 1:  # copy, 1-byte offset
            if pos >= n:
                raise SnappyError("truncated copy-1")
            length = ((tag >> 2) & 7) + 4
            offset = ((tag >> 5) << 8) | buf[pos]
            pos += 1
        elif kind == 2:  # copy, 2-byte offset
            if pos + 2 > n:
                raise SnappyError("truncated copy-2")
            length = (tag >> 2) + 1
            offset = buf[pos] | (buf[pos + 1] << 8)
            pos += 2
        else:  # copy, 4-byte offset
            if pos + 4 > n:
                raise SnappyError("truncated copy-4")
            length = (tag >> 2) + 1
            offset = int.from_bytes(buf[pos : pos + 4], "little")
            pos += 4
        olen = len(out)
        if offset == 0 or offset > olen:
            raise SnappyError(f"bad copy offset {offset} at output {olen}")
        start = olen - offset
        if offset >= length:
            out += out[start : start + length]
        else:
            pattern = out[start:]
            reps = length // offset + 1
            out += (pattern * reps)[:length]
    if len(out) != expected:
        raise SnappyError(f"snappy length mismatch: header {expected}, decoded {len(out)}")
    return out


# ---------------------------------------------------------- thrift compact --


class ThriftError(ValueError):
    pass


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
        if et in (1, 2):  # bool elements are one byte each in lists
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


class ParquetError(ValueError):
    pass


def read_footer(tail: bytes, file_size: int):
    """Parse FileMetaData from the trailing bytes of a parquet file."""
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


def describe(meta):
    """Return a simple dict summary of FileMetaData."""
    schema = meta[2]
    leaves = []
    for el in schema[1:]:
        if el.get(5):  # num_children -> group
            raise ParquetError("nested schemas are not supported")
        leaves.append(
            {
                "name": el[4].decode(),
                "type": el.get(1),
                "repetition": el.get(3, 0),  # 0 required, 1 optional, 2 repeated
            }
        )
    row_groups = []
    for rg in meta[4]:
        cols = []
        for cc in rg[1]:
            md = cc[3]
            cols.append(
                {
                    "path": ".".join(p.decode() for p in md[3]),
                    "type": md[1],
                    "encodings": md[2],
                    "codec": md[4],
                    "num_values": md[5],
                    "uncompressed": md[6],
                    "compressed": md[7],
                    "data_page_offset": md[9],
                    "dictionary_page_offset": md.get(11),
                }
            )
        row_groups.append({"num_rows": rg[3], "columns": cols})
    return {
        "version": meta.get(1),
        "num_rows": meta[3],
        "created_by": meta.get(6, b"").decode(errors="replace"),
        "leaves": leaves,
        "row_groups": row_groups,
    }


def _bit_unpack(data, pos, bit_width, count):
    """Unpack `count` little-endian bit-packed values starting at data[pos]."""
    nbytes = (count * bit_width + 7) // 8
    chunk = int.from_bytes(data[pos : pos + nbytes], "little")
    mask = (1 << bit_width) - 1
    return [(chunk >> (i * bit_width)) & mask for i in range(count)], pos + nbytes


def rle_hybrid(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid encoding between data[pos:end]."""
    out = []
    byte_width = (bit_width + 7) // 8
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            vals, pos = _bit_unpack(data, pos, bit_width, groups * 8)
            out.extend(vals)
        else:
            run = header >> 1
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    return out[:num_values]


def _plain_byte_arrays(data, pos, count):
    """Return zero-copy memoryview slices of `count` PLAIN BYTE_ARRAY values."""
    vals = []
    n = len(data)
    view = memoryview(data)
    for _ in range(count):
        if pos + 4 > n:
            raise ParquetError("PLAIN BYTE_ARRAY truncated")
        ln = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if pos + ln > n:
            raise ParquetError("PLAIN BYTE_ARRAY value truncated")
        vals.append(view[pos : pos + ln])
        pos += ln
    return vals, pos


def _decompress(codec, payload, uncompressed_size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 1:
        out = snappy_decompress(payload)
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != uncompressed_size:
        raise ParquetError("page uncompressed size mismatch")
    return out


# physical type -> (struct code or None for raw bytes, byte size)
_FIXED = {1: ("<i", 4), 2: ("<q", 8), 3: (None, 12), 4: ("<f", 4), 5: ("<d", 8)}


def _plain_fixed(ptype, data, pos, count):
    """Decode `count` PLAIN values of a fixed-width physical type.

    INT32/INT64 -> int, FLOAT/DOUBLE -> float, INT96 -> 12 raw bytes.
    """
    code, size = _FIXED[ptype]
    end = pos + count * size
    if end > len(data):
        raise ParquetError("PLAIN fixed-width values truncated")
    if code is None:
        vals = [bytes(data[pos + i * size : pos + (i + 1) * size]) for i in range(count)]
    else:
        vals = list(struct.unpack_from("<%d%s" % (count, code[1]), data, pos))
    return vals, end


def _plain_values(ptype, data, pos, count):
    if ptype == 6:
        return _plain_byte_arrays(data, pos, count)
    if ptype in _FIXED:
        return _plain_fixed(ptype, data, pos, count)
    raise ParquetError(f"unsupported physical type {ptype}")


def iter_byte_array_column(fh, col, max_def, stats=None):
    """Yield one value per row (bytes, or None for nulls) of a BYTE_ARRAY column chunk.

    `fh` is a binary file object positioned anywhere; `col` comes from describe().
    """
    if col["type"] != 6:
        raise ParquetError(f"column {col['path']} is not BYTE_ARRAY")
    for v in iter_column(fh, col, max_def, stats):
        yield bytes(v) if v is not None else None


def iter_column(fh, col, max_def, stats=None):
    """Yield one value per row (None for nulls) of a flat column chunk.

    BYTE_ARRAY values are memoryview slices; fixed-width types are decoded as
    documented in `_plain_fixed`.
    """
    phys = col["type"]
    if phys != 6 and phys not in _FIXED:
        raise ParquetError(f"column {col['path']} has unsupported physical type {phys}")
    if max_def not in (0, 1):
        raise ParquetError("only flat optional/required columns are supported")
    start = col["dictionary_page_offset"] or col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(col["dictionary_page_offset"], col["data_page_offset"])
    end = start + col["compressed"]
    codec = col["codec"]
    dictionary = None
    seen = 0
    pos = start
    page_types = {}
    while seen < col["num_values"]:
        if pos >= end:
            raise ParquetError("column chunk ended before num_values")
        fh.seek(pos)
        head = fh.read(4096)
        reader = CompactReader(head)
        try:
            ph = reader.struct()
        except ThriftError:
            fh.seek(pos)
            head = fh.read(1 << 20)
            reader = CompactReader(head)
            ph = reader.struct()
        ptype, unc, comp = ph[1], ph[2], ph[3]
        page_types[ptype] = page_types.get(ptype, 0) + 1
        fh.seek(pos + reader.pos)
        payload = fh.read(comp)
        if len(payload) != comp:
            raise ParquetError("page payload truncated")
        pos += reader.pos + comp
        if ptype == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):  # PLAIN or PLAIN_DICTIONARY
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            data = _decompress(codec, payload, unc)
            dictionary, used = _plain_values(phys, data, 0, dh[1])
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if ptype == 0:  # data page v1
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, 0)[0]
                defs = rle_hybrid(data, 4, 4 + ln, 1, nvals)
                p = 4 + ln
            else:
                defs = [1] * nvals
        elif ptype == 3:  # data page v2
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl:
                raise ParquetError("repetition levels are not supported")
            raw = bytes(payload)
            defs = rle_hybrid(raw, 0, dl, 1, nvals) if max_def else [1] * nvals
            body = raw[dl + rl :]
            if dh.get(7, True):
                data = _decompress(codec, body, unc - dl - rl)
            else:
                data = body
            p = 0
        else:
            raise ParquetError(f"unsupported page type {ptype}")
        present = sum(defs)
        if enc == 0:
            vals, used = _plain_values(phys, data, p, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            bw = data[p]
            idx = rle_hybrid(data, p + 1, len(data), bw, present)
            vals = [dictionary[i] for i in idx]
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        it = iter(vals)
        for d in defs:
            yield next(it) if d else None
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if stats is not None:
        stats["page_types"] = page_types
