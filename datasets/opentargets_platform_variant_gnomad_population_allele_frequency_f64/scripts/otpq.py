"""Minimal pure-stdlib Parquet reader for Open Targets variant-index column chunks.

Derived from the accepted reader
datasets/cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32/scripts/minipq.py
(Thrift compact footer, schema level derivation, RLE/bit-packed hybrid levels,
dictionary + PLAIN data pages, RangeFile view over a fetched byte range), with:

  * ZSTD (codec 6) page decompression through the Python 3.14 stdlib
    ``compression.zstd``; UNCOMPRESSED (0) is also accepted. Snappy is not
    needed by this source and is rejected.
  * BYTE_ARRAY (physical type 6) support for PLAIN and dictionary pages, so the
    populationName label leaf can be decoded to validate population groups.

Fixed-width values are returned as the raw little-endian PLAIN bytes of the
defined (non-null) slots, never re-encoded. Any unexpected page kind, encoding,
codec or size mismatch is a hard error.
"""

from __future__ import annotations

import struct

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover - Python < 3.14
    _zstd = None

MAGIC = b"PAR1"
FIXED_WIDTH = {1: 4, 2: 8, 4: 4, 5: 8}  # physical type -> bytes per value
BYTE_ARRAY = 6


class ParquetError(ValueError):
    pass


class ThriftError(ValueError):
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


# ---------------------------------------------------------- thrift compact --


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


# ---------------------------------------------------------------- footer ----


def read_footer(tail: bytes, file_size: int):
    """Parse FileMetaData from the trailing bytes of a parquet file.

    Returns (meta, footer_start_offset). Requires the trailing PAR1 magic and an
    exact thrift struct end at the length word.
    """
    if len(tail) < 12 or tail[-4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail ({len(tail)})")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta, file_size - 8 - meta_len


def schema_leaves(meta):
    """Return {dotted_path: {type, max_def, max_rep, reps}} for every schema leaf.

    ``reps`` lists the repetition type (0 required, 1 optional, 2 repeated) of
    every node from the top-level field down to the leaf.
    """
    schema = meta[2]
    leaves = {}
    pos = 1

    def walk(prefix, reps, max_def, max_rep, count):
        nonlocal pos
        for _ in range(count):
            if pos >= len(schema):
                raise ParquetError("schema tree truncated")
            el = schema[pos]
            pos += 1
            name = el[4].decode()
            rep = el.get(3, 0)
            d = max_def + (1 if rep in (1, 2) else 0)
            r = max_rep + (1 if rep == 2 else 0)
            path = prefix + [name]
            children = el.get(5, 0)
            if children:
                walk(path, reps + [rep], d, r, children)
            else:
                leaves[".".join(path)] = {
                    "path": ".".join(path),
                    "type": el.get(1),
                    "max_def": d,
                    "max_rep": r,
                    "reps": reps + [rep],
                }

    walk([], [], 0, 0, schema[0].get(5, 0))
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
    dpo = col["dictionary_page_offset"]
    if dpo is not None and dpo > 0:
        start = min(dpo, start)
    return start, col["compressed"]


class RangeFile:
    """Read-only view of bytes [base, base+len(data)) of a larger file."""

    def __init__(self, data: bytes, base: int):
        self.data = data
        self.base = base
        self.pos = base

    def seek(self, pos):
        if pos < self.base or pos > self.base + len(self.data):
            raise ParquetError(f"seek to {pos} outside stored range [{self.base}, {self.base + len(self.data)})")
        self.pos = pos

    def read(self, n=-1):
        rel = self.pos - self.base
        end = len(self.data) if n is None or n < 0 else min(len(self.data), rel + n)
        out = self.data[rel:end]
        self.pos = self.base + end
        return out


# ------------------------------------------------- RLE / bit-packed hybrid --


def _bitpacked_ints(data, pos, bit_width, groups):
    out = []
    mask = (1 << bit_width) - 1
    shifts = [i * bit_width for i in range(8)]
    end = pos + groups * bit_width
    if end > len(data):
        raise ParquetError("bit-packed run truncated")
    frm = int.from_bytes
    for p in range(pos, end, bit_width):
        chunk = frm(data[p : p + bit_width], "little")
        out.extend([(chunk >> s) & mask for s in shifts])
    return out, end


def rle_hybrid_ints(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid in data[pos:end] to a list of ints."""
    out = []
    byte_width = (bit_width + 7) // 8
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            if bit_width == 0:
                out.extend([0] * (groups * 8))
                continue
            vals, pos = _bitpacked_ints(data, pos, bit_width, groups)
            out.extend(vals)
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    return out[:num_values]


def rle_hybrid_levels(data, pos, end, bit_width, num_values):
    """Decode hybrid-encoded levels to a bytearray, one byte per level."""
    vals = rle_hybrid_ints(data, pos, end, bit_width, num_values)
    if bit_width and max(vals, default=0) >> bit_width:
        raise ParquetError("level value exceeds bit width")
    return bytearray(vals)


def level_bit_width(max_level):
    return max_level.bit_length()


# ------------------------------------------------------------ page reader --


def decompress(codec, payload, uncompressed_size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 6:
        if _zstd is None:
            raise ParquetError("ZSTD codec needs Python >= 3.14 (compression.zstd)")
        try:
            out = _zstd.decompress(bytes(payload))
        except _zstd.ZstdError as exc:
            raise ParquetError(f"ZSTD page payload is corrupt: {exc}") from None
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != uncompressed_size:
        raise ParquetError(f"page uncompressed size mismatch ({len(out)} != {uncompressed_size})")
    return out


def _read_page_header(fh, pos):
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
    return ph, reader.pos


def walk_pages(fh, col):
    """Walk page headers without decoding payloads; pages must tile the chunk."""
    start, length = chunk_range(col)
    end = start + length
    pos = start
    pages = {}
    values = 0
    while pos < end:
        ph, hlen = _read_page_header(fh, pos)
        pt, comp = ph[1], ph[3]
        pages[pt] = pages.get(pt, 0) + 1
        if pt == 0:
            values += ph[5][1]
        elif pt == 3:
            values += ph[8][1]
        elif pt != 2:
            raise ParquetError(f"unexpected page type {pt}")
        pos += hlen + comp
    if pos != end:
        raise ParquetError("pages overrun the column chunk")
    if values != col["num_values"]:
        raise ParquetError(f"page value counts {values} != column num_values {col['num_values']}")
    return {"pages": pages, "values": values}


def _plain_byte_arrays(data, pos, count):
    out = []
    for _ in range(count):
        if pos + 4 > len(data):
            raise ParquetError("truncated BYTE_ARRAY length")
        n = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        if pos + n > len(data):
            raise ParquetError("truncated BYTE_ARRAY value")
        out.append(bytes(data[pos : pos + n]))
        pos += n
    return out, pos


def read_column(fh, col, leaf, stats=None):
    """Decode one column chunk.

    Returns (rep_levels, def_levels, values). Levels are bytearrays with one
    byte per level slot. For fixed-width types ``values`` is the concatenated
    little-endian PLAIN bytes of the defined slots in stored order (dictionary
    indices are mapped back to the PLAIN dictionary bytes); for BYTE_ARRAY it is
    a list of bytes objects.
    """
    ptype = col["type"]
    if leaf["type"] != ptype:
        raise ParquetError(f"column {col['path']} type {ptype} != schema type {leaf['type']}")
    if ptype in FIXED_WIDTH:
        width = FIXED_WIDTH[ptype]
    elif ptype == BYTE_ARRAY:
        width = None
    else:
        raise ParquetError(f"unsupported physical type {ptype}")
    max_def, max_rep = leaf["max_def"], leaf["max_rep"]
    dbw, rbw = level_bit_width(max_def), level_bit_width(max_rep)
    start, length = chunk_range(col)
    end = start + length
    codec = col["codec"]
    dictionary = None
    reps = bytearray()
    defs = bytearray()
    fixed_parts = []
    ba_values = []
    seen = 0
    pos = start
    page_counts = {}
    while seen < col["num_values"]:
        if pos >= end:
            raise ParquetError("column chunk ended before num_values")
        ph, hlen = _read_page_header(fh, pos)
        pt, unc, comp = ph[1], ph[2], ph[3]
        fh.seek(pos + hlen)
        payload = fh.read(comp)
        if len(payload) != comp:
            raise ParquetError("page payload truncated")
        pos += hlen + comp
        if pt == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one column chunk")
            data = decompress(codec, payload, unc)
            if width is None:
                dictionary, dp = _plain_byte_arrays(data, 0, dh[1])
                if dp != len(data):
                    raise ParquetError("dictionary page has trailing bytes")
            else:
                if len(data) != dh[1] * width:
                    raise ParquetError("dictionary page size does not match its value count")
                dictionary = [data[i : i + width] for i in range(0, len(data), width)]
            page_counts["dictionary"] = page_counts.get("dictionary", 0) + 1
            continue
        if pt == 0:  # data page v1: [rep levels][def levels][values], all compressed
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = decompress(codec, payload, unc)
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
        elif pt == 3:  # data page v2
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            raw = bytes(payload)
            r = rle_hybrid_levels(raw, 0, rl, rbw, nvals) if max_rep else bytearray(nvals)
            d = rle_hybrid_levels(raw, rl, rl + dl, dbw, nvals) if max_def else bytearray(nvals)
            rest = raw[rl + dl :]
            body = decompress(codec, rest, unc - rl - dl) if dh.get(7, True) else rest
            bp = 0
            kind = "v2"
        else:
            raise ParquetError(f"unsupported page type {pt}")
        present = d.count(max_def) if max_def else nvals
        if enc == 0:  # PLAIN
            if width is None:
                vals, endp = _plain_byte_arrays(body, bp, present)
                if endp != len(body):
                    raise ParquetError("PLAIN BYTE_ARRAY page has trailing bytes")
                ba_values.extend(vals)
            else:
                if len(body) - bp != present * width:
                    raise ParquetError(f"PLAIN page holds {len(body) - bp} bytes for {present} values")
                fixed_parts.append(bytes(body[bp:]))
            ename = "plain"
        elif enc in (2, 8):  # PLAIN_DICTIONARY / RLE_DICTIONARY
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = body[bp]
                if bw > 32:
                    raise ParquetError("dictionary index bit width too large")
                idx = rle_hybrid_ints(body, bp + 1, len(body), bw, present)
            else:
                idx = []
            try:
                if width is None:
                    ba_values.extend([dictionary[i] for i in idx])
                else:
                    fixed_parts.append(b"".join([dictionary[i] for i in idx]))
            except IndexError:
                raise ParquetError("dictionary index out of range") from None
            ename = "dict"
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        key = f"{kind}_{ename}"
        page_counts[key] = page_counts.get(key, 0) + 1
        reps += r
        defs += d
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if pos != end:
        raise ParquetError("column chunk has trailing bytes after the last page")
    if stats is not None:
        for k, v in page_counts.items():
            stats[k] = stats.get(k, 0) + v
    return reps, defs, (ba_values if width is None else b"".join(fixed_parts))
