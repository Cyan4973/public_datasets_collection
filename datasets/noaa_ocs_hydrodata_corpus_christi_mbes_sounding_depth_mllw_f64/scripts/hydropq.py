"""Minimal pure-stdlib GeoParquet reader for WKB PointZ geometry columns.

The snappy decoder, Thrift compact reader, footer/schema/row-group helpers and
the RLE/bit-packed hybrid decoder are copied (unchanged apart from trimming)
from the accepted reader
datasets/cern_colliderml_r1_ttbar_pu200_tracker_hit_z_f32/scripts/minipq.py
(itself derived from datasets/hf_unitree_g1_dex3_teleop_joint_state_f32).

Added for this recipe: decoding of an OPTIONAL BYTE_ARRAY column chunk whose
values are 29-byte ISO WKB PointZ blobs (byte order 0x01, geometry type 1001,
then X, Y, Z as little-endian IEEE-754 doubles), as written by pyarrow 15 /
geopandas 0.14:

  * a PLAIN dictionary page (u32 length + bytes per entry),
  * DATA_PAGE v1 pages with RLE definition levels and RLE_DICTIONARY indices
    (bit-width byte + RLE/bit-packed hybrid),
  * PLAIN fallback pages (u32 length + bytes per value) once pyarrow's
    dictionary size cap is hit, possibly mixed with dictionary pages.

Values are returned in stored row order; nothing is sorted or re-encoded. The
Z member is returned as the exact 8 stored bytes of each WKB.

Supported codecs: UNCOMPRESSED (0) and SNAPPY (1). DATA_PAGE_V2 and any other
page kind or value encoding is a hard error. Null geometries (definition level
0) are a hard error too: the recipe has no missing-value fill.
"""

from __future__ import annotations

import struct

MAGIC = b"PAR1"
WKB_LEN = 29
WKB_HEAD = b"\x01" + struct.pack("<I", 1001)  # little-endian, ISO PointZ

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
    return bytes(out)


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


class ParquetError(ValueError):
    pass


def read_footer(buf: bytes):
    """Parse FileMetaData of a complete parquet file held in memory."""
    if len(buf) < 12 or buf[:4] != MAGIC or buf[-4:] != MAGIC:
        raise ParquetError("missing PAR1 magic")
    meta_len = struct.unpack_from("<I", buf, len(buf) - 8)[0]
    if meta_len + 12 > len(buf):
        raise ParquetError("footer length exceeds file")
    start = len(buf) - 8 - meta_len
    reader = CompactReader(buf, start)
    meta = reader.struct()
    if reader.pos != len(buf) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta, start


def key_value_metadata(meta):
    return {kv[1].decode(): kv.get(2, b"").decode() for kv in meta.get(5, [])}


def schema_leaves(meta):
    """{dotted_path: {type, max_def, max_rep}} for every leaf of the schema tree."""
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
            rep = el.get(3, 0)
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
    start = col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(col["dictionary_page_offset"], start)
    return start, col["compressed"]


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


def _plain_wkb(data, pos, count):
    """Parse `count` PLAIN BYTE_ARRAY values, each a 29-byte WKB PointZ.

    Returns the list of the 29-byte blobs. Any other length or header is fatal.
    """
    stride = 4 + WKB_LEN
    end = pos + count * stride
    if end != len(data):
        raise ParquetError(f"PLAIN BYTE_ARRAY section holds {len(data) - pos} bytes for {count} 29-byte WKB values")
    out = []
    lenhead = struct.pack("<I", WKB_LEN) + WKB_HEAD
    for p in range(pos, end, stride):
        if data[p : p + 9] != lenhead:
            ln = struct.unpack_from("<I", data, p)[0]
            raise ParquetError(f"WKB value at byte {p}: length {ln} / header {bytes(data[p + 4 : p + 9]).hex()} is not a 29-byte LE PointZ")
        out.append(data[p + 4 : p + stride])
    return out


def read_wkb_column(buf, col, leaf, stats=None):
    """Decode one OPTIONAL BYTE_ARRAY WKB PointZ column chunk in stored row order.

    Returns a list of 29-byte WKB blobs, one per row. `stats` (dict) receives
    page-kind counts: dictionary, v1_dict, v1_plain.
    """
    if col["type"] != 6 or leaf["type"] != 6:
        raise ParquetError(f"column {col['path']} is not BYTE_ARRAY")
    if leaf["max_rep"] != 0 or leaf["max_def"] > 1:
        raise ParquetError(f"column {col['path']} has unexpected levels {leaf}")
    max_def = leaf["max_def"]
    start, length = chunk_range(col)
    end = start + length
    if end > len(buf):
        raise ParquetError("column chunk extends past the file")
    codec = col["codec"]
    dictionary = None
    rows = []
    seen = 0
    pos = start
    counts = {}
    while seen < col["num_values"]:
        if pos >= end:
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        hlen = reader.pos - pos
        pt, unc, comp = ph[1], ph[2], ph[3]
        payload = buf[pos + hlen : pos + hlen + comp]
        if len(payload) != comp:
            raise ParquetError("page payload truncated")
        pos += hlen + comp
        if pos > end:
            raise ParquetError("page overruns the column chunk")
        if pt == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one column chunk")
            if seen:
                raise ParquetError("dictionary page after data pages")
            data = _decompress(codec, payload, unc)
            dictionary = _plain_wkb(data, 0, dh[1])
            counts["dictionary"] = counts.get("dictionary", 0) + 1
            continue
        if pt != 0:
            raise ParquetError(f"unsupported page type {pt} (only dictionary and DATA_PAGE v1)")
        dh = ph[5]
        nvals, enc = dh[1], dh[2]
        data = _decompress(codec, payload, unc)
        p = 0
        present = nvals
        if max_def:
            if dh.get(3, 3) != 3:
                raise ParquetError("definition levels must be RLE encoded")
            ln = struct.unpack_from("<I", data, p)[0]
            d = rle_hybrid_ints(data, p + 4, p + 4 + ln, 1, nvals)
            p += 4 + ln
            present = sum(d)
            if present != nvals:
                raise ParquetError(f"{nvals - present} null geometries in one page (nulls are fatal)")
        if enc == 0:
            vals = _plain_wkb(data, p, present)
            kind = "v1_plain"
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            bw = data[p]
            if bw > 32:
                raise ParquetError("dictionary index bit width too large")
            idx = rle_hybrid_ints(data, p + 1, len(data), bw, present)
            try:
                vals = [dictionary[i] for i in idx]
            except IndexError:
                raise ParquetError("dictionary index out of range") from None
            kind = "v1_dict"
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        counts[kind] = counts.get(kind, 0) + 1
        rows.extend(vals)
        seen += nvals
    if seen != col["num_values"] or len(rows) != seen:
        raise ParquetError("column value count mismatch")
    if pos != end:
        raise ParquetError("column chunk has trailing bytes after the last page")
    if stats is not None:
        for k, v in counts.items():
            stats[k] = stats.get(k, 0) + v
    return rows


def wkb_z_bytes(rows):
    """Concatenate the stored Z member (bytes 21..29) of each 29-byte WKB."""
    return b"".join([r[21:29] for r in rows])


def wkb_xyz(rows):
    """(x, y, z) doubles of each WKB, in row order."""
    return [struct.unpack_from("<3d", r, 5) for r in rows]
