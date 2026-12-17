"""Minimal pure-stdlib Parquet reader for ColliderML LIST<FLOAT> column chunks.

Copied from the accepted reader in
datasets/hf_unitree_g1_dex3_teleop_joint_state_f32/scripts/minipq.py
(snappy, Thrift compact footer, RLE/bit-packed hybrid, schema level derivation,
dictionary + RLE_DICTIONARY + PLAIN-fallback data pages), with one addition:

  * RangeFile: a read-only file view that maps absolute parquet file offsets
    onto a locally stored byte range (one column chunk fetched with an HTTP
    range request), so the 708 MB shard never has to be downloaded whole.

Supported: fixed-width physical types INT32 (1), INT64 (2), FLOAT (4),
DOUBLE (5), returned as the raw little-endian PLAIN value bytes (never
re-encoded); DATA_PAGE (v1) and DATA_PAGE_V2; codecs UNCOMPRESSED (0) and
SNAPPY (1). Everything else is a hard error. The ColliderML recipe itself
additionally rejects any page kind other than dictionary / v1 data pages.
"""

from __future__ import annotations

import struct

MAGIC = b"PAR1"
FIXED_WIDTH = {1: 4, 2: 8, 4: 4, 5: 8}  # physical type -> bytes per value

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


def schema_leaves(meta):
    """Walk the flattened schema tree; return {dotted_path: leaf} for every leaf.

    Each leaf holds its physical type, max definition level and max repetition
    level (root excluded; OPTIONAL adds a definition level, REPEATED adds both).
    """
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
                leaves[".".join(path)] = {"path": ".".join(path), "type": el.get(1), "max_def": d, "max_rep": r}

    walk([], 0, 0, schema[0].get(5, 0))
    if pos != len(schema):
        raise ParquetError("schema tree has trailing elements")
    return leaves


def row_groups(meta):
    """Return [{num_rows, columns: {path: column-chunk dict}}] for every row group."""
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


class RangeFile:
    """Read-only view of bytes [base, base+len(data)) of a larger file.

    seek() takes absolute file offsets; reads are clipped to the stored range
    and seeking outside it is an error, so a decoder can never silently read
    bytes that were not fetched.
    """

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

# Lookup tables: one packed byte -> its 8 (width 1) or 4 (width 2) level bytes.
_UNPACK1 = [bytes((b >> i) & 1 for i in range(8)) for b in range(256)]
_UNPACK2 = [bytes((b >> (2 * i)) & 3 for i in range(4)) for b in range(256)]


def _bitpacked_ints(data, pos, bit_width, groups):
    """Decode `groups` groups of 8 bit-packed values (each group = bit_width bytes)."""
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
    """Decode hybrid-encoded levels (values < 256) to a bytearray, one byte per level."""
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
            v = data[pos]
            pos += 1
            if v >> bit_width:
                raise ParquetError("RLE level value exceeds bit width")
            out += bytes([v]) * run
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    del out[num_values:]
    return out


def level_bit_width(max_level):
    return max_level.bit_length()


# ------------------------------------------------------------ page reader --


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
    """Walk the page headers of one column chunk without decoding payloads.

    Returns {"pages": {page_type: count}, "values": sum of data-page num_values}.
    Raises if the pages do not tile the chunk exactly.
    """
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


def read_fixed_column(fh, col, leaf, stats=None):
    """Decode one fixed-width column chunk.

    Returns (rep_levels, def_levels, values): levels are bytearrays with one byte
    per level slot (all-zero rep / all-max def when the level is absent), values
    is the concatenated little-endian PLAIN bytes of the non-null values in order
    (dictionary-encoded values are mapped back to their PLAIN dictionary bytes).
    """
    ptype = col["type"]
    if ptype not in FIXED_WIDTH or leaf["type"] != ptype:
        raise ParquetError(f"column {col['path']} is not a supported fixed-width type ({ptype})")
    width = FIXED_WIDTH[ptype]
    max_def, max_rep = leaf["max_def"], leaf["max_rep"]
    dbw, rbw = level_bit_width(max_def), level_bit_width(max_rep)
    start, length = chunk_range(col)
    end = start + length
    codec = col["codec"]
    dictionary = None
    reps = bytearray()
    defs = bytearray()
    values = []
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
            data = _decompress(codec, payload, unc)
            if len(data) != dh[1] * width:
                raise ParquetError("dictionary page size does not match its value count")
            dictionary = [data[i : i + width] for i in range(0, len(data), width)]
            page_counts["dictionary"] = page_counts.get("dictionary", 0) + 1
            continue
        if pt == 0:  # data page v1: [rep levels][def levels][values], all compressed
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_rep:
                if dh.get(4, 3) != 3:
                    raise ParquetError("repetition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                r = rle_hybrid_levels(data, p + 4, p + 4 + ln, rbw, nvals)
                p += 4 + ln
            else:
                r = bytes(nvals)
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                d = rle_hybrid_levels(data, p + 4, p + 4 + ln, dbw, nvals)
                p += 4 + ln
            else:
                d = bytes([0]) * nvals
            body, bp = data, p
            kind = "v1"
        elif pt == 3:  # data page v2: uncompressed [rep][def], then (maybe compressed) values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            raw = bytes(payload)
            r = rle_hybrid_levels(raw, 0, rl, rbw, nvals) if max_rep else bytes(nvals)
            d = rle_hybrid_levels(raw, rl, rl + dl, dbw, nvals) if max_def else bytes([0]) * nvals
            rest = raw[rl + dl :]
            body = _decompress(codec, rest, unc - rl - dl) if dh.get(7, True) else rest
            bp = 0
            kind = "v2"
        else:
            raise ParquetError(f"unsupported page type {pt}")
        present = d.count(max_def) if max_def else nvals
        if enc == 0:
            if len(body) - bp != present * width:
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
    return reps, defs, b"".join(values)
