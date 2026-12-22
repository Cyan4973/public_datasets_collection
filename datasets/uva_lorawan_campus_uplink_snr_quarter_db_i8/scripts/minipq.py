"""Minimal pure-stdlib Parquet reader.

Copied (with attribution) from the accepted recipe
datasets/hf_jat_babyai_bosslevel_symbolic_object_grid_u8/scripts/minipq.py (itself derived
from hf_coilstellaration_coilset_field_error_curvature_f64 and
hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64). Everything above the
"flat fixed-width leaves" section is unchanged, except that iter_byte_array_column now
calls the linear-time rle_hybrid_wide (defined below; same output as rle_hybrid, which
is quadratic on long bit-packed runs) for its levels and dictionary indices. EXTENDED for
uva_lorawan_campus_uplink_snr_quarter_db_i8 with `read_flat_fixed_chunk`, a reader for
flat optional/required INT32 / INT64 / FLOAT / DOUBLE leaves (PLAIN dictionary page,
RLE_DICTIONARY or PLAIN data pages v1/v2, 1-bit definition levels).

Scope (deliberately narrow, everything else is a hard error):
  * Thrift compact protocol decoding of the footer FileMetaData and page headers
  * codecs UNCOMPRESSED (0) and SNAPPY (1), raw snappy decompressed in Python
  * DICTIONARY_PAGE (PLAIN dictionary), DATA_PAGE v1 and DATA_PAGE_V2 with
    PLAIN, PLAIN_DICTIONARY or RLE_DICTIONARY value encodings
  * flat BYTE_ARRAY columns (max definition level 0 or 1, no repetition)
  * nested INT32/INT64 leaves (any max_def / max_rep <= 255) whose values all lie in
    0..255: repetition and definition levels are returned as one byte per level
  * flat INT32/INT64/FLOAT/DOUBLE leaves (max definition level 0 or 1)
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


def iter_byte_array_column(fh, col, max_def, stats=None):
    """Yield one value per row (bytes, or None for nulls) of a BYTE_ARRAY column chunk.

    `fh` is a binary file object positioned anywhere; `col` comes from describe().
    """
    if col["type"] != 6:
        raise ParquetError(f"column {col['path']} is not BYTE_ARRAY")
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
            dictionary, used = _plain_byte_arrays(data, 0, dh[1])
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
                defs = rle_hybrid_wide(data, 4, 4 + ln, 1, nvals)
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
            defs = rle_hybrid_wide(raw, 0, dl, 1, nvals) if max_def else [1] * nvals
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
            vals, used = _plain_byte_arrays(data, p, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            bw = data[p]
            idx = rle_hybrid_wide(data, p + 1, len(data), bw, present)
            vals = [dictionary[i] for i in idx]
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        it = iter(vals)
        for d in defs:
            yield bytes(next(it)) if d else None
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if stats is not None:
        stats["page_types"] = page_types


# ------------------------------------------------- nested small-int leaves --


def schema_leaf_levels(meta):
    """Walk the (possibly nested) schema; return one dict per leaf with its dotted
    path, physical type and max definition / repetition levels."""
    schema = meta[2]
    leaves = []
    pos = 1

    def walk(n_children, prefix, max_def, max_rep):
        nonlocal pos
        for _ in range(n_children):
            if pos >= len(schema):
                raise ParquetError("schema tree truncated")
            el = schema[pos]
            pos += 1
            rep = el.get(3, 0)  # 0 required, 1 optional, 2 repeated
            d = max_def + (1 if rep in (1, 2) else 0)
            r = max_rep + (1 if rep == 2 else 0)
            path = prefix + [el[4].decode()]
            nc = el.get(5, 0)
            if nc:
                walk(nc, path, d, r)
            else:
                leaves.append({"path": ".".join(path), "type": el.get(1), "max_def": d, "max_rep": r})

    walk(schema[0].get(5, 0), [], 0, 0)
    if pos != len(schema):
        raise ParquetError("schema tree has trailing elements")
    return leaves


_TABLES = {}


def _table(kind, shift, mask):
    key = (kind, shift, mask)
    t = _TABLES.get(key)
    if t is None:
        if kind == "r":
            t = bytes(((x >> shift) & mask) for x in range(256))
        else:
            t = bytes(((x & mask) << shift) for x in range(256))
        _TABLES[key] = t
    return t


def unpack_groups_u8(block, bit_width, ngroups):
    """Unpack `ngroups` groups of 8 little-endian bit-packed values (bit_width <= 8)
    into one byte per value, using C-level slicing/translate (no per-value loop)."""
    n = 8 * ngroups
    if bit_width == 0:
        return bytearray(n)
    if not 1 <= bit_width <= 8:
        raise ParquetError(f"bit width {bit_width} > 8 not supported")
    need = ngroups * bit_width
    block = bytes(block)
    if len(block) < need:  # tolerate an unpadded final group
        block = block + bytes(need - len(block))
    if bit_width == 8:
        return bytearray(block[:need])
    mask = (1 << bit_width) - 1
    lanes = [block[k:need:bit_width] for k in range(bit_width)]
    out = bytearray(n)
    for i in range(8):
        off = i * bit_width
        a, s = off >> 3, off & 7
        lo = lanes[a].translate(_table("r", s, mask))
        if s + bit_width > 8:
            hb = s + bit_width - 8
            hi = lanes[a + 1].translate(_table("l", 8 - s, (1 << hb) - 1))
            lo = (int.from_bytes(lo, "little") | int.from_bytes(hi, "little")).to_bytes(ngroups, "little")
        out[i::8] = lo
    return out


def rle_hybrid_u8(data, pos, end, bit_width, num_values):
    """RLE/bit-packed hybrid decode of data[pos:end] into a bytearray (one byte per
    value); bit_width must be <= 8."""
    if not 0 <= bit_width <= 8:
        raise ParquetError(f"bit width {bit_width} > 8 not supported")
    parts = []
    got = 0
    byte_width = (bit_width + 7) // 8
    while got < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            nb = groups * bit_width
            if pos + nb > end and pos + nb - end >= bit_width:
                raise ParquetError("bit-packed run overruns its section")
            parts.append(unpack_groups_u8(data[pos : min(pos + nb, end)], bit_width, groups))
            pos += nb
            got += 8 * groups
        else:
            run = header >> 1
            v = data[pos] if byte_width else 0
            pos += byte_width
            if v >> bit_width:
                raise ParquetError("RLE run value exceeds bit width")
            parts.append(bytes((v,)) * run)
            got += run
    if pos > end + bit_width:
        raise ParquetError("RLE hybrid overran its section")
    out = bytearray(b"".join(parts))
    del out[num_values:]
    return out


def _plain_small_ints(data, pos, count, ptype):
    import array
    import sys

    code, size = {1: ("i", 4), 2: ("q", 8)}[ptype]
    arr = array.array(code)
    if pos + count * size > len(data):
        raise ParquetError("PLAIN integer page truncated")
    raw = bytes(data[pos : pos + count * size])
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    if arr and (min(arr) < 0 or max(arr) > 255):
        raise ParquetError("integer value outside 0..255")
    # every value is in 0..255, so its little-endian low byte is the value itself
    return bytearray(raw[0::size]), pos + count * size


def read_u8_leaf_chunk(fh, col, max_def, max_rep, stats=None):
    """Decode one INT32/INT64 leaf column chunk whose values all lie in 0..255.

    Returns (rep_levels, def_levels, values) as bytearrays: one byte per level entry
    for the levels (num_values entries each) and one byte per PRESENT value
    (definition level == max_def) for the values. Any value outside 0..255 is fatal.
    """
    ptype = col["type"]
    if ptype not in (1, 2):
        raise ParquetError(f"column {col['path']} is not INT32/INT64")
    if max_def > 255 or max_rep > 255:
        raise ParquetError("levels too deep")
    rbw = max_rep.bit_length()
    dbw = max_def.bit_length()
    start = col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(col["dictionary_page_offset"], col["data_page_offset"])
    fh.seek(start)
    buf = fh.read(col["compressed"])
    if len(buf) != col["compressed"]:
        raise ParquetError("column chunk truncated")
    codec = col["codec"]
    dict_table = None
    dict_size = 0
    reps, defs, vals = [], [], []
    seen = 0
    pos = 0
    page_types = {}
    encodings = {}
    while seen < col["num_values"]:
        if pos >= len(buf):
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        pt, unc, comp = ph[1], ph[2], ph[3]
        page_types[pt] = page_types.get(pt, 0) + 1
        payload = buf[reader.pos : reader.pos + comp]
        if len(payload) != comp:
            raise ParquetError("page payload truncated")
        pos = reader.pos + comp
        if pt == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            data = _decompress(codec, payload, unc)
            dvals, used = _plain_small_ints(data, 0, dh[1], ptype)
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            dict_size = len(dvals)
            dict_table = bytes(dvals) + bytes(256 - dict_size) if dict_size <= 256 else None
            if dict_table is None:
                raise ParquetError("dictionary larger than 256 entries")
            continue
        if pt == 0:  # data page v1: [rep len+levels][def len+levels][values], all compressed
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_rep:
                if dh.get(4, 3) != 3:
                    raise ParquetError("repetition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                rep = rle_hybrid_u8(data, p + 4, p + 4 + ln, rbw, nvals)
                p += 4 + ln
            else:
                rep = bytearray(nvals)
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                dfl = rle_hybrid_u8(data, p + 4, p + 4 + ln, dbw, nvals)
                p += 4 + ln
            else:
                dfl = bytearray(nvals)
        elif pt == 3:  # data page v2: uncompressed rep levels, def levels, then values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            raw = bytes(payload)
            rep = rle_hybrid_u8(raw, 0, rl, rbw, nvals) if max_rep else bytearray(nvals)
            dfl = rle_hybrid_u8(raw, rl, rl + dl, dbw, nvals) if max_def else bytearray(nvals)
            body = raw[rl + dl :]
            data = _decompress(codec, body, unc - dl - rl) if dh.get(7, True) else body
            p = 0
        else:
            raise ParquetError(f"unsupported page type {pt}")
        if max(rep, default=0) > max_rep or max(dfl, default=0) > max_def:
            raise ParquetError("level exceeds its declared maximum")
        present = dfl.count(max_def) if max_def else nvals
        encodings[enc] = encodings.get(enc, 0) + 1
        if enc == 0:
            v, used = _plain_small_ints(data, p, present, ptype)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
        elif enc in (2, 8):
            if dict_table is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = data[p]
                idx = rle_hybrid_u8(data, p + 1, len(data), bw, present)
                if max(idx) >= dict_size:
                    raise ParquetError("dictionary index out of range")
                v = idx.translate(dict_table)
            else:
                v = bytearray()
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        reps.append(rep)
        defs.append(dfl)
        vals.append(v)
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if stats is not None:
        for k, n in page_types.items():
            stats.setdefault("page_types", {})[k] = stats.get("page_types", {}).get(k, 0) + n
        for k, n in encodings.items():
            stats.setdefault("value_encodings", {})[k] = stats.get("value_encodings", {}).get(k, 0) + n
    return bytearray(b"".join(reps)), bytearray(b"".join(defs)), bytearray(b"".join(vals))


def row_group_columns(meta):
    """Per row group: (num_rows, {dotted_path: column dict}) without schema checks
    (works for nested schemas; pair with schema_leaf_levels for the levels)."""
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
            }
        out.append((rg[3], cols))
    return out


# ------------------------------------------------- flat fixed-width leaves --

_FIXED = {1: ("<i", 4), 2: ("<q", 8), 4: ("<f", 4), 5: ("<d", 8)}


def _plain_fixed(data, pos, count, ptype):
    fmt, size = _FIXED[ptype]
    end = pos + count * size
    if end > len(data):
        raise ParquetError("PLAIN fixed-width page truncated")
    vals = list(struct.unpack_from("<%d%s" % (count, fmt[1]), data, pos)) if count else []
    return vals, end


def rle_hybrid_wide(data, pos, end, bit_width, num_values):
    """RLE/bit-packed hybrid decode for any bit width <= 32 in linear time (bit-packed
    runs are unpacked one 8-value group at a time instead of shifting one big integer
    per value, which is quadratic on long runs)."""
    if bit_width <= 8:
        return list(rle_hybrid_u8(data, pos, end, bit_width, num_values))
    if bit_width > 32:
        raise ParquetError(f"bit width {bit_width} > 32 not supported")
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    shifts = [k * bit_width for k in range(8)]
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            if pos + groups * bit_width > end + bit_width:
                raise ParquetError("bit-packed run overruns its section")
            for _ in range(groups):
                g = int.from_bytes(data[pos : pos + bit_width], "little")
                pos += bit_width
                out.extend((g >> s) & mask for s in shifts)
        else:
            run = header >> 1
            v = int.from_bytes(data[pos : pos + byte_width], "little")
            pos += byte_width
            if v >> bit_width:
                raise ParquetError("RLE run value exceeds bit width")
            out.extend([v] * run)
    if pos > end + bit_width:
        raise ParquetError("RLE hybrid overran its section")
    del out[num_values:]
    return out


def read_flat_fixed_chunk(fh, col, max_def, stats=None):
    """Decode one flat INT32/INT64/FLOAT/DOUBLE column chunk.

    Returns a list with one entry per row: the value, or None where the definition
    level is 0 (null). Only max_def 0 (required) or 1 (optional) is supported.
    """
    ptype = col["type"]
    if ptype not in _FIXED:
        raise ParquetError(f"column {col['path']} is not a fixed-width numeric leaf")
    if max_def not in (0, 1):
        raise ParquetError("only flat optional/required columns are supported")
    start = col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(col["dictionary_page_offset"], col["data_page_offset"])
    fh.seek(start)
    buf = fh.read(col["compressed"])
    if len(buf) != col["compressed"]:
        raise ParquetError("column chunk truncated")
    codec = col["codec"]
    dictionary = None
    out = []
    seen = 0
    pos = 0
    page_types = {}
    encodings = {}
    while seen < col["num_values"]:
        if pos >= len(buf):
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        pt, unc, comp = ph[1], ph[2], ph[3]
        page_types[pt] = page_types.get(pt, 0) + 1
        payload = buf[reader.pos : reader.pos + comp]
        if len(payload) != comp:
            raise ParquetError("page payload truncated")
        pos = reader.pos + comp
        if pt == 2:  # dictionary page
            if dictionary is not None:
                raise ParquetError("second dictionary page in one column chunk")
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            data = _decompress(codec, payload, unc)
            dictionary, used = _plain_fixed(data, 0, dh[1], ptype)
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if pt == 0:  # data page v1: [def len + levels][values], all compressed
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, 0)[0]
                dfl = rle_hybrid_u8(data, 4, 4 + ln, 1, nvals)
                p = 4 + ln
            else:
                dfl = None
        elif pt == 3:  # data page v2: uncompressed levels, then (compressed) values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl:
                raise ParquetError("repetition levels in a flat column")
            raw = bytes(payload)
            dfl = rle_hybrid_u8(raw, 0, dl, 1, nvals) if max_def else None
            body = raw[dl:]
            data = _decompress(codec, body, unc - dl) if dh.get(7, True) else body
            p = 0
            if max_def and dh.get(2) is not None and dh[2] != dfl.count(0):
                raise ParquetError("v2 page null count disagrees with definition levels")
        else:
            raise ParquetError(f"unsupported page type {pt}")
        if dfl is not None and max(dfl, default=0) > 1:
            raise ParquetError("definition level exceeds 1")
        present = dfl.count(1) if dfl is not None else nvals
        encodings[enc] = encodings.get(enc, 0) + 1
        if enc == 0:
            vals, used = _plain_fixed(data, p, present, ptype)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = data[p]
                if bw > 32:
                    raise ParquetError("dictionary index bit width > 32")
                idx = rle_hybrid_wide(data, p + 1, len(data), bw, present)
                if max(idx) >= len(dictionary):
                    raise ParquetError("dictionary index out of range")
                vals = [dictionary[i] for i in idx]
            else:
                vals = []
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        if dfl is None:
            out.extend(vals)
        else:
            it = iter(vals)
            out.extend(next(it) if d else None for d in dfl)
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if stats is not None:
        for k, n in page_types.items():
            stats.setdefault("page_types", {})[k] = stats.get("page_types", {}).get(k, 0) + n
        for k, n in encodings.items():
            stats.setdefault("value_encodings", {})[k] = stats.get("value_encodings", {}).get(k, 0) + n
    return out
