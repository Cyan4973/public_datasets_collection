"""Minimal pure-stdlib Parquet column-chunk reader for the Xatu ClickHouse exports.

Derived from the accepted reader in
datasets/hf_unitree_g1_dex3_teleop_joint_state_f32/scripts/minipq.py
(Thrift compact footer, RLE/bit-packed hybrid, PLAIN dictionary pages), reduced to
what this recipe needs and extended with:

  * codec ZSTD (6) through Python 3.14's standard-library `compression.zstd`
  * decoding a column chunk from an in-memory buffer (the byte range fetched by
    download.sh) whose absolute file offset is known
  * row-group column statistics (min_value / max_value, legacy min / max)

Supported: flat schemas only (max repetition level 0), physical types INT32 (1)
and INT64 (2), REQUIRED or OPTIONAL columns (definition levels, RLE hybrid),
dictionary page + RLE_DICTIONARY / PLAIN_DICTIONARY data pages with PLAIN fallback,
DATA_PAGE (v1) and DATA_PAGE_V2, codecs UNCOMPRESSED (0), ZSTD (6).
Everything else is a hard error.
"""

from __future__ import annotations

import struct

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover - checked at runtime
    _zstd = None

MAGIC = b"PAR1"
FIXED_WIDTH = {1: 4, 2: 8}  # physical type -> bytes per value


class ParquetError(ValueError):
    pass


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


# ---------------------------------------------------------------- footer --


def footer_length(tail8: bytes) -> int:
    """Return the FileMetaData length from the last 8 bytes of a parquet file."""
    if len(tail8) < 8 or tail8[-4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    return struct.unpack_from("<I", tail8, len(tail8) - 8)[0]


def read_footer(tail: bytes):
    """Parse FileMetaData from bytes ending at the end of the file."""
    meta_len = footer_length(tail[-8:])
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta


def schema_leaves(meta):
    """Flat schema only: {name: {type, max_def, logical}} for every top-level leaf."""
    schema = meta[2]
    leaves = {}
    pos = 1

    def walk(prefix, max_def, max_rep, count):
        nonlocal pos
        for _ in range(count):
            el = schema[pos]
            pos += 1
            name = el[4].decode()
            rep = el.get(3, 0)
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
                    "max_def": d,
                    "max_rep": r,
                    "converted": el.get(6),
                    "logical": el.get(10),
                }

    walk([], 0, 0, schema[0].get(5, 0))
    if pos != len(schema):
        raise ParquetError("schema tree has trailing elements")
    return leaves


def _stat_int(st, new_id, old_id, width):
    v = st.get(new_id, st.get(old_id))
    if v is None:
        return None
    if not isinstance(v, bytes) or len(v) != width:
        raise ParquetError("unexpected statistics encoding")
    return int.from_bytes(v, "little")


def row_groups(meta):
    """Return [{num_rows, columns: {path: chunk dict}}]; integer stats are decoded unsigned."""
    out = []
    for rg in meta[4]:
        cols = {}
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(p.decode() for p in md[3])
            start = md[9]
            if md.get(11) is not None:
                start = min(start, md[11])
            col = {
                "path": path,
                "type": md[1],
                "encodings": md[2],
                "codec": md[4],
                "num_values": md[5],
                "uncompressed": md[6],
                "compressed": md[7],
                "data_page_offset": md[9],
                "dictionary_page_offset": md.get(11),
                "start": start,
                "end": start + md[7],
                "null_count": None,
                "min": None,
                "max": None,
            }
            st = md.get(12)
            if st is not None:
                col["null_count"] = st.get(3)
                if md[1] in FIXED_WIDTH:
                    w = FIXED_WIDTH[md[1]]
                    col["min"] = _stat_int(st, 6, 2, w)
                    col["max"] = _stat_int(st, 5, 1, w)
            cols[path] = col
        out.append({"num_rows": rg[3], "columns": cols})
    return out


# ------------------------------------------------- RLE / bit-packed hybrid --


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


def rle_hybrid_ints(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid in data[pos:end] to a list of ints."""
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    shifts = [i * bit_width for i in range(8)]
    frm = int.from_bytes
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
                # a final bit-packed run may be truncated to the values actually present
                need = num_values - len(out)
                stop_needed = pos + (need * bit_width + 7) // 8
                if stop_needed > end:
                    raise ParquetError("bit-packed run truncated")
                stop = end
            for p in range(pos, stop, bit_width):
                chunk = frm(data[p : p + bit_width], "little")
                out.extend([(chunk >> s) & mask for s in shifts])
            pos = stop
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos + byte_width > end:
                raise ParquetError("RLE value truncated")
            v = frm(data[pos : pos + byte_width], "little") if byte_width else 0
            if v > mask:
                raise ParquetError("RLE value exceeds bit width")
            pos += byte_width
            out.extend([v] * run)
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    return out[:num_values]


_UNPACK1 = [bytes((b >> i) & 1 for i in range(8)) for b in range(256)]


def def_levels_1bit(data, pos, end, num_values):
    """Decode hybrid-encoded definition levels of width 1 to a bytearray (one byte per level)."""
    out = bytearray()
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("level run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            nbytes = header >> 1
            if pos + nbytes > end:
                raise ParquetError("bit-packed level run truncated")
            out += b"".join([_UNPACK1[b] for b in data[pos : pos + nbytes]])
            pos += nbytes
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos >= end:
                raise ParquetError("RLE level truncated")
            v = data[pos]
            pos += 1
            if v > 1:
                raise ParquetError("RLE level value exceeds bit width")
            out += bytes([v]) * run
    if pos > end:
        raise ParquetError("level section overran")
    del out[num_values:]
    return out


# ------------------------------------------------------------ page reader --


def decompress(codec, payload, uncompressed_size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 6:
        if _zstd is None:
            raise ParquetError("ZSTD codec needs Python >= 3.14 (compression.zstd)")
        out = _zstd.decompress(bytes(payload))
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != uncompressed_size:
        raise ParquetError(f"page uncompressed size mismatch {len(out)} != {uncompressed_size}")
    return out


def decode_chunk(buf, buf_offset, col, leaf, stats=None):
    """Decode one fixed-width flat column chunk held in `buf` (file bytes from `buf_offset`).

    Returns (def_levels, values): def_levels is a bytearray with one byte per row
    (all ones when the column is REQUIRED), values is the concatenated little-endian
    PLAIN bytes of the non-null values in row order.
    """
    ptype = col["type"]
    if ptype not in FIXED_WIDTH or leaf["type"] != ptype:
        raise ParquetError(f"column {col['path']} is not INT32/INT64 ({ptype})")
    if leaf["max_rep"] != 0 or leaf["max_def"] > 1:
        raise ParquetError(f"column {col['path']} is nested; only flat columns are supported")
    width = FIXED_WIDTH[ptype]
    max_def = leaf["max_def"]
    start, end = col["start"], col["end"]
    if buf_offset != start or len(buf) != end - start:
        raise ParquetError(
            f"chunk buffer [{buf_offset}, +{len(buf)}) does not match footer [{start}, {end})"
        )
    codec = col["codec"]
    dictionary = None
    defs = bytearray()
    values = []
    seen = 0
    pos = 0
    rel_end = end - start
    page_counts = {}
    while seen < col["num_values"]:
        if pos >= rel_end:
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        hlen = reader.pos - pos
        pt, unc, comp = ph[1], ph[2], ph[3]
        payload = buf[pos + hlen : pos + hlen + comp]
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
            if len(data) != dh[1] * width:
                raise ParquetError("dictionary page size does not match its value count")
            dictionary = [data[i : i + width] for i in range(0, len(data), width)]
            page_counts["dictionary"] = page_counts.get("dictionary", 0) + 1
            continue
        if pt == 0:  # data page v1: [def levels][values], compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                d = def_levels_1bit(data, p + 4, p + 4 + ln, nvals)
                p += 4 + ln
            else:
                d = b"\x01" * nvals
            body, bp = data, p
            kind = "v1"
        elif pt == 3:  # data page v2: uncompressed levels, then (maybe compressed) values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl:
                raise ParquetError("repetition levels in a flat column")
            raw = bytes(payload)
            d = def_levels_1bit(raw, 0, dl, nvals) if max_def else b"\x01" * nvals
            rest = raw[dl:]
            body = decompress(codec, rest, unc - dl) if dh.get(7, True) else rest
            bp = 0
            kind = "v2"
        else:
            raise ParquetError(f"unsupported page type {pt}")
        present = d.count(1)
        if enc == 0:
            if len(body) - bp != present * width:
                raise ParquetError(f"PLAIN page holds {len(body) - bp} bytes for {present} values")
            values.append(bytes(body[bp:]))
            ename = "plain"
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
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
        defs += d
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if pos != rel_end:
        raise ParquetError("column chunk has trailing bytes after the last page")
    if stats is not None:
        for k, v in page_counts.items():
            stats[k] = stats.get(k, 0) + v
    return defs, b"".join(values)
