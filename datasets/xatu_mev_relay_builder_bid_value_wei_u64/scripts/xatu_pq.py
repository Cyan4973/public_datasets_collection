"""Minimal pure-stdlib Parquet column-chunk reader for the Xatu mev_relay_bid_trace exports.

The Thrift compact reader and the RLE/bit-packed hybrid decoder are derived from
the accepted reader datasets/hf_unitree_g1_dex3_teleop_joint_state_f32/scripts/minipq.py.
This version works on column chunks that were range-fetched separately (a chunk
file holds exactly the bytes [chunk_start, chunk_start + total_compressed_size)
of the remote parquet file) and adds:

  * codec ZSTD (6) through Python 3.14's standard `compression.zstd`
    (UNCOMPRESSED (0) also accepted)
  * physical types INT32 (1), INT64 (2), BYTE_ARRAY (6) and
    FIXED_LEN_BYTE_ARRAY (7, width from the schema type_length)
  * PLAIN dictionary pages, RLE_DICTIONARY / PLAIN_DICTIONARY data pages and
    PLAIN fallback data pages in the same chunk, DATA_PAGE v1 and v2

Only REQUIRED (non-null, non-repeated) leaf columns are supported; anything else
is a hard error.
"""

from __future__ import annotations

import struct

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover - Python < 3.14
    _zstd = None

MAGIC = b"PAR1"
INT32, INT64, BYTE_ARRAY, FLBA = 1, 2, 6, 7


class ParquetError(ValueError):
    pass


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
        if shift > 70:
            raise ParquetError("varint too long")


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
        v, self.pos = _uvarint(self.buf, self.pos)
        return v

    def zigzag(self):
        v = self.varint()
        return (v >> 1) ^ -(v & 1)

    def binary(self):
        n = self.varint()
        if self.pos + n > len(self.buf):
            raise ParquetError("truncated binary")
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
                raise ParquetError("truncated double")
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
        raise ParquetError(f"unknown compact type {t}")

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


# ------------------------------------------------------------------ footer --


def footer_length(tail8: bytes) -> int:
    """Return the FileMetaData length from the last 8 bytes of a parquet file."""
    if len(tail8) != 8 or tail8[4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    return struct.unpack_from("<I", tail8, 0)[0]


def parse_footer(footer: bytes):
    """Parse FileMetaData from a buffer that is exactly [metadata][len:4][PAR1]."""
    meta_len = footer_length(footer[-8:])
    if meta_len + 8 != len(footer):
        raise ParquetError(f"footer buffer holds {len(footer)} bytes, expected {meta_len + 8}")
    reader = CompactReader(footer, 0)
    meta = reader.struct()
    if reader.pos != meta_len:
        raise ParquetError("footer length does not match thrift struct end")
    return meta


def top_level_schema(meta):
    """Return {name: schema element} for the top-level leaf columns (root's direct children)."""
    schema = meta[2]
    out = {}
    pos = 1
    for _ in range(schema[0].get(5, 0)):
        el = schema[pos]
        name = el[4].decode()
        out[name] = el
        # skip the subtree of group columns
        stack = el.get(5, 0)
        pos += 1
        while stack:
            child = schema[pos]
            stack += child.get(5, 0) - 1
            pos += 1
    return out


def row_groups(meta):
    """Return [{num_rows, columns: {path: chunk dict}}] for every row group."""
    out = []
    for rg in meta[4]:
        cols = {}
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(p.decode() for p in md[3])
            start = md[9]
            if md.get(11) is not None:
                start = min(start, md[11])
            st = md.get(12, {})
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
                "start": start,
                "stat_min": st.get(6, st.get(2)),
                "stat_max": st.get(5, st.get(1)),
                "null_count": st.get(3),
            }
        out.append({"num_rows": rg[3], "columns": cols})
    return out


# ------------------------------------------------- RLE / bit-packed hybrid --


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
                # the final bit-packed run may be shorter than its declared group count
                stop = end - ((end - pos) % bit_width)
            for p in range(pos, stop, bit_width):
                chunk = frm(data[p : p + bit_width], "little")
                out.extend([(chunk >> s) & mask for s in shifts])
            pos = stop
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            v = frm(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    del out[num_values:]
    return out


# ------------------------------------------------------------ page reader --


def _decompress(codec, payload, uncompressed_size):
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


def _plain_values(ptype, width, body, pos, count):
    """Decode `count` PLAIN values from body[pos:]; returns (list, end_pos)."""
    if ptype == INT32:
        end = pos + 4 * count
        if end > len(body):
            raise ParquetError("PLAIN INT32 page truncated")
        return list(struct.unpack_from(f"<{count}i", body, pos)), end
    if ptype == INT64:
        end = pos + 8 * count
        if end > len(body):
            raise ParquetError("PLAIN INT64 page truncated")
        return list(struct.unpack_from(f"<{count}q", body, pos)), end
    if ptype == FLBA:
        end = pos + width * count
        if end > len(body):
            raise ParquetError("PLAIN FLBA page truncated")
        return [bytes(body[p : p + width]) for p in range(pos, end, width)], end
    if ptype == BYTE_ARRAY:
        out = []
        for _ in range(count):
            if pos + 4 > len(body):
                raise ParquetError("PLAIN BYTE_ARRAY length truncated")
            n = struct.unpack_from("<I", body, pos)[0]
            pos += 4
            if pos + n > len(body):
                raise ParquetError("PLAIN BYTE_ARRAY value truncated")
            out.append(bytes(body[pos : pos + n]))
            pos += n
        return out, pos
    raise ParquetError(f"unsupported physical type {ptype}")


def read_chunk(buf: bytes, col: dict, schema_el: dict, stats: dict | None = None):
    """Decode one REQUIRED column chunk held in `buf` (bytes starting at col['start']).

    Returns the list of values in row order: Python ints for INT32/INT64, bytes for
    BYTE_ARRAY and FIXED_LEN_BYTE_ARRAY.
    """
    ptype = col["type"]
    if schema_el.get(1) != ptype:
        raise ParquetError(f"{col['path']}: chunk type {ptype} differs from schema {schema_el.get(1)}")
    if schema_el.get(3, 0) != 0:
        raise ParquetError(f"{col['path']}: only REQUIRED columns are supported")
    width = schema_el.get(2) if ptype == FLBA else None
    if ptype == FLBA and not width:
        raise ParquetError(f"{col['path']}: FLBA column without type_length")
    if len(buf) != col["compressed"]:
        raise ParquetError(f"{col['path']}: chunk buffer {len(buf)} B != total_compressed_size {col['compressed']}")
    codec = col["codec"]
    dictionary = None
    values: list = []
    pos = 0
    end = len(buf)
    page_counts: dict = {}
    while len(values) < col["num_values"]:
        if pos >= end:
            raise ParquetError(f"{col['path']}: chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        hlen = reader.pos - pos
        pt, unc, comp = ph[1], ph[2], ph[3]
        payload = buf[pos + hlen : pos + hlen + comp]
        if len(payload) != comp:
            raise ParquetError(f"{col['path']}: page payload truncated")
        pos += hlen + comp
        if pt == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one column chunk")
            data = _decompress(codec, payload, unc)
            dictionary, dend = _plain_values(ptype, width, data, 0, dh[1])
            if dend != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            page_counts["dictionary"] = page_counts.get("dictionary", 0) + 1
            continue
        if pt == 0:  # data page v1: required column -> no level sections
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            body = _decompress(codec, payload, unc)
            kind = "v1"
        elif pt == 3:  # data page v2
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            if dh.get(2, 0) != 0:
                raise ParquetError("nulls in a REQUIRED column")
            dl, rl = dh[5], dh[6]
            if dl or rl:
                raise ParquetError("level sections in a REQUIRED column")
            body = _decompress(codec, payload, unc) if dh.get(7, True) else bytes(payload)
            kind = "v2"
        else:
            raise ParquetError(f"unsupported page type {pt}")
        if enc == 0:
            vals, bend = _plain_values(ptype, width, body, 0, nvals)
            if bend != len(body):
                raise ParquetError("PLAIN page has trailing bytes")
            values.extend(vals)
            ename = "plain"
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            bw = body[0]
            if bw > 32:
                raise ParquetError("dictionary index bit width too large")
            idx = rle_hybrid_ints(body, 1, len(body), bw, nvals)
            try:
                values.extend([dictionary[i] for i in idx])
            except IndexError:
                raise ParquetError("dictionary index out of range") from None
            ename = "dict"
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        key = f"{kind}_{ename}"
        page_counts[key] = page_counts.get(key, 0) + 1
    if len(values) != col["num_values"]:
        raise ParquetError(f"{col['path']}: value count mismatch")
    if pos != end:
        raise ParquetError(f"{col['path']}: chunk has trailing bytes after the last page")
    if stats is not None:
        for k, v in page_counts.items():
            stats[k] = stats.get(k, 0) + v
    return values
