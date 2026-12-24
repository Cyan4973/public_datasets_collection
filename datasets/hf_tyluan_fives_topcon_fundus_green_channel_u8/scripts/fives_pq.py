"""Minimal pure-stdlib Parquet reader for the FIVES Hugging Face parquet.

The snappy decoder, Thrift compact reader and RLE/bit-packed hybrid decoder
follow the accepted reader
datasets/noaa_ocs_hydrodata_corpus_christi_mbes_sounding_depth_mllw_f64/scripts/hydropq.py
(itself derived from earlier accepted recipes), trimmed and adapted here to
stream BYTE_ARRAY column chunks page by page from a file object instead of
holding the whole 427 MB file in memory.

Supported:
  * codecs UNCOMPRESSED (0) and SNAPPY (1); any other codec is fatal;
  * DATA_PAGE (v1) and DATA_PAGE_V2 pages, one optional DICTIONARY_PAGE;
  * value encodings PLAIN (0) and PLAIN_DICTIONARY / RLE_DICTIONARY (2, 8);
  * definition levels RLE-encoded (no repeated columns);
  * page CRC32 (PageHeader field 4) is checked whenever it is present.

`iter_byte_array_column` yields one item per row in stored order: the value
bytes when the definition level equals max_def, otherwise None.
"""

from __future__ import annotations

import struct
import zlib

MAGIC = b"PAR1"


class ParquetError(ValueError):
    pass


# ---------------------------------------------------------------- snappy ----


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


def snappy_decompress(buf) -> bytes:
    """Decode one raw (unframed) snappy block."""
    expected, pos = _uvarint(buf, 0)
    out = bytearray()
    n = len(buf)
    while pos < n:
        tag = buf[pos]
        pos += 1
        kind = tag & 3
        if kind == 0:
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
        if kind == 1:
            if pos >= n:
                raise ParquetError("snappy: truncated copy-1")
            length = ((tag >> 2) & 7) + 4
            offset = ((tag >> 5) << 8) | buf[pos]
            pos += 1
        elif kind == 2:
            if pos + 2 > n:
                raise ParquetError("snappy: truncated copy-2")
            length = (tag >> 2) + 1
            offset = buf[pos] | (buf[pos + 1] << 8)
            pos += 2
        else:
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
            out += (pattern * (length // offset + 1))[:length]
    if len(out) != expected:
        raise ParquetError(f"snappy length mismatch: header {expected}, decoded {len(out)}")
    return bytes(out)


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


# ---------------------------------------------------------------- metadata --


def read_metadata(f, file_size: int):
    """Parse FileMetaData from an open binary file of known size."""
    if file_size < 12:
        raise ParquetError("file too small for parquet")
    f.seek(0)
    if f.read(4) != MAGIC:
        raise ParquetError("missing leading PAR1 magic")
    f.seek(file_size - 8)
    tail = f.read(8)
    if tail[4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack("<I", tail[:4])[0]
    if meta_len + 12 > file_size:
        raise ParquetError("footer length exceeds file")
    f.seek(file_size - 8 - meta_len)
    buf = f.read(meta_len)
    reader = CompactReader(buf, 0)
    meta = reader.struct()
    if reader.pos != meta_len:
        raise ParquetError("footer length does not match thrift struct end")
    return meta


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
            }
        out.append({"num_rows": rg[3], "columns": cols})
    return out


# ------------------------------------------------- RLE / bit-packed hybrid --


def rle_hybrid_ints(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid in data[pos:end] to a list of ints."""
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            nbytes = groups * bit_width
            if pos + nbytes > end:
                raise ParquetError("bit-packed run truncated")
            if bit_width == 0:
                out.extend([0] * (groups * 8))
            else:
                chunk = int.from_bytes(data[pos : pos + nbytes], "little")
                out.extend((chunk >> (i * bit_width)) & mask for i in range(groups * 8))
            pos += nbytes
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos + byte_width > end:
                raise ParquetError("RLE value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values]


# ------------------------------------------------------------ page reader --


def _decompress(codec, payload, uncompressed_size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 1:
        out = snappy_decompress(payload)
    else:
        raise ParquetError(f"unsupported codec {codec} (only UNCOMPRESSED and SNAPPY)")
    if len(out) != uncompressed_size:
        raise ParquetError("page uncompressed size mismatch")
    return out


def _plain_byte_arrays(data, pos, count):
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
    if pos != n:
        raise ParquetError(f"PLAIN BYTE_ARRAY section has {n - pos} trailing bytes")
    return out


def _read_page_header(f, pos, limit):
    probe = 256
    while True:
        f.seek(pos)
        buf = f.read(min(probe, limit - pos))
        try:
            reader = CompactReader(buf, 0)
            ph = reader.struct()
            return ph, reader.pos
        except ParquetError:
            if pos + probe >= limit:
                raise
            probe *= 4


def iter_byte_array_column(f, col, leaf, stats=None):
    """Yield one item per row of a BYTE_ARRAY column chunk: bytes or None."""
    if col["type"] != 6 or leaf["type"] != 6:
        raise ParquetError(f"column {col['path']} is not BYTE_ARRAY")
    if leaf["max_rep"] != 0:
        raise ParquetError(f"column {col['path']} is repeated")
    max_def = leaf["max_def"]
    def_bw = max_def.bit_length()
    codec = col["codec"]
    start = col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(start, col["dictionary_page_offset"])
    end = start + col["compressed"]
    pos = start
    dictionary = None
    seen = 0
    while seen < col["num_values"]:
        if pos >= end:
            raise ParquetError("column chunk ended before num_values")
        ph, hlen = _read_page_header(f, pos, end)
        pt, unc, comp = ph[1], ph[2], ph[3]
        f.seek(pos + hlen)
        payload = f.read(comp)
        if len(payload) != comp:
            raise ParquetError("page payload truncated")
        pos += hlen + comp
        if pos > end:
            raise ParquetError("page overruns the column chunk")
        if 4 in ph and (zlib.crc32(payload) & 0xFFFFFFFF) != (ph[4] & 0xFFFFFFFF):
            raise ParquetError("page CRC32 mismatch")
        if stats is not None:
            stats["pages"] = stats.get("pages", 0) + 1
            if 4 in ph:
                stats["crc_checked"] = stats.get("crc_checked", 0) + 1
        if pt == 2:
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None or seen:
                raise ParquetError("misplaced dictionary page")
            dictionary = _plain_byte_arrays(_decompress(codec, payload, unc), 0, dh[1])
            continue
        if pt == 0:
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                levels = rle_hybrid_ints(data, p + 4, p + 4 + ln, def_bw, nvals)
                p += 4 + ln
            else:
                levels = [0] * nvals
            values_section = data[p:]
        elif pt == 3:
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dlen, rlen = dh[5], dh[6]
            if rlen:
                raise ParquetError("repetition levels present in v2 page")
            levels = rle_hybrid_ints(payload, 0, dlen, def_bw, nvals) if max_def else [0] * nvals
            body = payload[dlen:]
            if dh.get(7, True):
                values_section = _decompress(codec, body, unc - dlen - rlen)
            else:
                values_section = bytes(body)
        else:
            raise ParquetError(f"unsupported page type {pt}")
        present = sum(1 for d in levels if d == max_def)
        if enc == 0:
            vals = _plain_byte_arrays(values_section, 0, present)
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = values_section[0]
                if bw > 32:
                    raise ParquetError("dictionary index bit width too large")
                idx = rle_hybrid_ints(values_section, 1, len(values_section), bw, present)
                try:
                    vals = [dictionary[i] for i in idx]
                except IndexError:
                    raise ParquetError("dictionary index out of range") from None
            else:
                vals = []
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        it = iter(vals)
        for d in levels:
            if d == max_def:
                yield next(it)
            elif 0 <= d < max_def:
                yield None
            else:
                raise ParquetError(f"definition level {d} out of range")
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if pos != end:
        raise ParquetError("column chunk has trailing bytes after the last page")
