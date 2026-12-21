"""Minimal pure-stdlib Parquet column-chunk reader for the Adastra 90-day job telemetry parquet.

The Thrift compact reader, the RLE/bit-packed hybrid decoder and the level handling follow
the accepted reader datasets/hf_cesnet_tls_year22_ppi_packet_payload_size_u16/scripts/cesnet_pq.py
(itself derived from xatu_pq.py / minipq.py). They are copied here so this recipe does not
depend on another recipe's files.

A column chunk held in a separate buffer (exactly the bytes
[chunk_start, chunk_start + total_compressed_size) of the remote file, as fetched by an HTTP
range GET) is decoded into

    values  - only the leaf values whose definition level == max_def, in file order
    reps    - repetition levels (one per level entry; [] when max_rep == 0)
    defs    - definition levels (one per level entry; [] when max_def == 0)

Supported: codec UNCOMPRESSED (0) and ZSTD (6, Python 3.14 compression.zstd);
physical types INT64 (2) -> array('q'), DOUBLE (5) -> array('d') (bit-exact memcpy of the
PLAIN little-endian bytes), BYTE_ARRAY (6) -> list[bytes]; PLAIN dictionary page;
RLE_DICTIONARY / PLAIN_DICTIONARY and PLAIN data pages; DATA_PAGE v1 (4-byte
length-prefixed RLE level sections) and DATA_PAGE v2 (uncompressed level sections sized in
the header). Anything else is a hard error.
"""

from __future__ import annotations

import struct
import sys
from array import array

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover - Python < 3.14
    _zstd = None

MAGIC = b"PAR1"
INT64, DOUBLE, BYTE_ARRAY = 2, 5, 6
OPTIONAL, REPEATED = 1, 2
LITTLE = sys.byteorder == "little"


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


def leaf_levels(meta):
    """Return {dotted leaf path: (schema element, max_rep, max_def)} for every leaf column."""
    schema = meta[2]
    out = {}
    pos = 1

    def walk(prefix, rep, dfn, nchildren):
        nonlocal pos
        for _ in range(nchildren):
            el = schema[pos]
            pos += 1
            name = el[4].decode()
            r = el.get(3, 0)
            nrep = rep + (1 if r == REPEATED else 0)
            ndef = dfn + (1 if r in (OPTIONAL, REPEATED) else 0)
            path = f"{prefix}.{name}" if prefix else name
            kids = el.get(5, 0)
            if kids:
                walk(path, nrep, ndef, kids)
            else:
                out[path] = (el, nrep, ndef)

    walk("", 0, 0, schema[0].get(5, 0))
    if pos != len(schema):
        raise ParquetError("schema tree does not cover all schema elements")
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
    if num_values == 0:
        return out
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
            if v > mask:
                raise ParquetError("RLE run value exceeds bit width")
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
        try:
            out = _zstd.decompress(bytes(payload))
        except Exception as exc:  # ZstdError or truncated frame
            raise ParquetError(f"ZSTD page does not decompress: {exc}") from None
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != uncompressed_size:
        raise ParquetError(f"page uncompressed size mismatch {len(out)} != {uncompressed_size}")
    return out


def _plain(ptype, body, pos, count):
    """PLAIN-decode count values of ptype from body[pos:]; returns (values, end)."""
    if ptype in (INT64, DOUBLE):
        end = pos + 8 * count
        if end > len(body):
            raise ParquetError("PLAIN 8-byte page truncated")
        vals = array("q" if ptype == INT64 else "d")
        vals.frombytes(bytes(body[pos:end]))
        if not LITTLE:  # pragma: no cover - parquet PLAIN is little-endian
            vals.byteswap()
        return vals, end
    if ptype == BYTE_ARRAY:
        vals = []
        for _ in range(count):
            if pos + 4 > len(body):
                raise ParquetError("PLAIN BYTE_ARRAY length truncated")
            n = struct.unpack_from("<I", body, pos)[0]
            pos += 4
            if pos + n > len(body):
                raise ParquetError("PLAIN BYTE_ARRAY value truncated")
            vals.append(bytes(body[pos : pos + n]))
            pos += n
        return vals, pos
    raise ParquetError(f"unsupported physical type {ptype}")


def _levels_v1(body, pos, max_level, n):
    """Read one length-prefixed RLE level section of a v1 data page."""
    if max_level == 0:
        return [], pos
    if pos + 4 > len(body):
        raise ParquetError("level section length truncated")
    ln = struct.unpack_from("<I", body, pos)[0]
    pos += 4
    if pos + ln > len(body):
        raise ParquetError("level section truncated")
    lv = rle_hybrid_ints(body, pos, pos + ln, max_level.bit_length(), n)
    return lv, pos + ln


def read_chunk_levels(buf: bytes, col: dict, schema_el: dict, max_rep: int, max_def: int,
                      stats: dict | None = None):
    """Decode one column chunk with levels; returns (values, reps, defs).

    values holds only entries whose definition level equals max_def, in file order:
    array('q') for INT64, array('d') for DOUBLE, list[bytes] for BYTE_ARRAY.
    """
    ptype = col["type"]
    if ptype not in (INT64, DOUBLE, BYTE_ARRAY) or schema_el.get(1) != ptype:
        raise ParquetError(f"{col['path']}: unsupported physical type {ptype}")
    if len(buf) != col["compressed"]:
        raise ParquetError(f"{col['path']}: chunk buffer {len(buf)} B != total_compressed_size {col['compressed']}")
    codec = col["codec"]
    dictionary = None
    values = [] if ptype == BYTE_ARRAY else array("q" if ptype == INT64 else "d")
    reps: list = []
    defs: list = []
    nlevels = 0
    pos = 0
    end = len(buf)
    page_counts: dict = {}
    while nlevels < col["num_values"]:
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
            dictionary, dend = _plain(ptype, data, 0, dh[1])
            if dend != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            page_counts["dictionary"] = page_counts.get("dictionary", 0) + 1
            continue
        if pt == 0:  # data page v1: levels live inside the compressed body
            dh = ph[5]
            n, enc = dh[1], dh[2]
            body = _decompress(codec, payload, unc)
            if max_rep and dh.get(4, 3) != 3:
                raise ParquetError("v1 repetition levels not RLE-encoded")
            if max_def and dh.get(3, 3) != 3:
                raise ParquetError("v1 definition levels not RLE-encoded")
            r, p = _levels_v1(body, 0, max_rep, n)
            d, p = _levels_v1(body, p, max_def, n)
            kind = "v1"
        elif pt == 3:  # data page v2: levels uncompressed ahead of the (compressed) values
            dh = ph[8]
            n, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl + dl > len(payload):
                raise ParquetError("v2 level sections exceed page")
            r = rle_hybrid_ints(payload, 0, rl, max_rep.bit_length(), n) if max_rep else []
            d = rle_hybrid_ints(payload, rl, rl + dl, max_def.bit_length(), n) if max_def else []
            vbytes = payload[rl + dl :]
            body = _decompress(codec, vbytes, unc - rl - dl) if dh.get(7, True) else bytes(vbytes)
            p = 0
            kind = "v2"
        else:
            raise ParquetError(f"unsupported page type {pt}")
        if max_rep and len(r) != n:
            raise ParquetError("repetition level count mismatch")
        if max_def and len(d) != n:
            raise ParquetError("definition level count mismatch")
        nn = d.count(max_def) if max_def else n
        if pt == 3 and dh[2] != n - nn:
            raise ParquetError("v2 num_nulls disagrees with definition levels")
        if enc == 0:
            vals, bend = _plain(ptype, body, p, nn)
            if bend != len(body):
                raise ParquetError("PLAIN page has trailing bytes")
            ename = "plain"
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if nn:
                if p >= len(body):
                    raise ParquetError("dictionary page body missing bit width")
                bw = body[p]
                if bw > 32:
                    raise ParquetError("dictionary index bit width too large")
                idx = rle_hybrid_ints(body, p + 1, len(body), bw, nn)
                try:
                    vals = [dictionary[i] for i in idx]
                except IndexError:
                    raise ParquetError("dictionary index out of range") from None
            else:
                vals = []
            ename = "dict"
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        values.extend(vals)
        reps.extend(r)
        defs.extend(d)
        nlevels += n
        key = f"{kind}_{ename}"
        page_counts[key] = page_counts.get(key, 0) + 1
    if nlevels != col["num_values"]:
        raise ParquetError(f"{col['path']}: level count {nlevels} != num_values {col['num_values']}")
    if pos != end:
        raise ParquetError(f"{col['path']}: chunk has trailing bytes after the last page")
    if stats is not None:
        for k, v in page_counts.items():
            stats[k] = stats.get(k, 0) + v
    return values, reps, defs


def split_lists(reps, defs, max_def):
    """Split a LIST column's levels into per-row descriptors.

    Returns a list with one entry per row: (status, n_values, n_null_elements) where status is
    'null' (def 0), 'empty' (def 1 with no elements) or 'list'. n_values counts only defined
    leaves (def == max_def), in order, so the caller can slice the flat values array.
    Assumes the standard 3-level LIST (OPTIONAL list / REPEATED list / OPTIONAL element,
    max_rep 1, max_def 3).
    """
    if max_def != 3:
        raise ParquetError(f"expected a 3-level OPTIONAL LIST of OPTIONAL elements, max_def={max_def}")
    if len(reps) != len(defs):
        raise ParquetError("level arrays differ in length")
    rows = []
    cur = None
    for r, d in zip(reps, defs):
        if r == 0:
            if cur is not None:
                rows.append(tuple(cur))
            if d == 0:
                cur = ["null", 0, 0]
            elif d == 1:
                cur = ["empty", 0, 0]
            elif d == 2:
                cur = ["list", 0, 1]
            else:
                cur = ["list", 1, 0]
        else:
            if cur is None or cur[0] != "list":
                raise ParquetError("repetition level 1 continues a null or empty list")
            if d == 3:
                cur[1] += 1
            elif d == 2:
                cur[2] += 1
            else:
                raise ParquetError("repeated level with def < 2")
    if cur is not None:
        rows.append(tuple(cur))
    return rows
