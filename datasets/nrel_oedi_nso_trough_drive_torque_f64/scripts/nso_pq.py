"""Pure-stdlib decoder for one flat Parquet DOUBLE column chunk (NREL NSO Loads_20Hz).

Scope is deliberately narrow; anything else is a hard error:
  * Thrift compact protocol (FileMetaData footer, PageHeader)
  * codecs UNCOMPRESSED (0) and SNAPPY (1); raw snappy decoded in Python
  * DICTIONARY_PAGE (PLAIN dictionary of DOUBLE), DATA_PAGE (v1) and DATA_PAGE_V2
  * value encodings PLAIN (0), PLAIN_DICTIONARY (2), RLE_DICTIONARY (8)
  * definition levels: RLE/bit-packed hybrid, max definition level 0 or 1
  * no repetition levels (flat schema)

The thrift compact reader and the snappy decoder follow the repository's
datasets/hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64/scripts/minipq.py;
the RLE/bit-packed hybrid decoder is rewritten to work group-by-group so that
multi-million-value pages decode in linear time.
"""

from __future__ import annotations

import math
import struct
import sys
from array import array

MAGIC = b"PAR1"
PQ_DOUBLE = 5


class DecodeError(ValueError):
    pass


# ---------------------------------------------------------------- snappy ----


def _uvarint(buf, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise DecodeError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise DecodeError("varint too long")


def snappy_decompress(buf) -> bytes:
    """Decode one raw (unframed) snappy block."""
    buf = bytes(buf)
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
                    raise DecodeError("snappy: truncated literal length")
                length = int.from_bytes(buf[pos : pos + extra], "little")
                pos += extra
            length += 1
            end = pos + length
            if end > n:
                raise DecodeError("snappy: truncated literal")
            out += buf[pos:end]
            pos = end
            continue
        if kind == 1:
            if pos >= n:
                raise DecodeError("snappy: truncated copy-1")
            length = ((tag >> 2) & 7) + 4
            offset = ((tag >> 5) << 8) | buf[pos]
            pos += 1
        elif kind == 2:
            if pos + 2 > n:
                raise DecodeError("snappy: truncated copy-2")
            length = (tag >> 2) + 1
            offset = buf[pos] | (buf[pos + 1] << 8)
            pos += 2
        else:
            if pos + 4 > n:
                raise DecodeError("snappy: truncated copy-4")
            length = (tag >> 2) + 1
            offset = int.from_bytes(buf[pos : pos + 4], "little")
            pos += 4
        olen = len(out)
        if offset == 0 or offset > olen:
            raise DecodeError(f"snappy: bad copy offset {offset} at output {olen}")
        start = olen - offset
        if offset >= length:
            out += out[start : start + length]
        else:
            pattern = bytes(out[start:])
            out += (pattern * (length // offset + 1))[:length]
    if len(out) != expected:
        raise DecodeError(f"snappy length mismatch: header {expected}, decoded {len(out)}")
    return bytes(out)


# ---------------------------------------------------------- thrift compact --


class CompactReader:
    """Generic Thrift compact protocol reader: structs become {field_id: value}."""

    def __init__(self, buf, pos=0):
        self.buf = buf
        self.pos = pos

    def byte(self):
        if self.pos >= len(self.buf):
            raise DecodeError("truncated thrift data")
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
                raise DecodeError("thrift varint too long")

    def zigzag(self):
        v = self.varint()
        return (v >> 1) ^ -(v & 1)

    def binary(self):
        n = self.varint()
        if self.pos + n > len(self.buf):
            raise DecodeError("truncated thrift binary")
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
                raise DecodeError("truncated thrift double")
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
        raise DecodeError(f"unknown thrift compact type {t}")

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


def parse_footer(tail: bytes, file_size: int) -> dict:
    """Parse the FileMetaData from the trailing bytes of a parquet file."""
    if len(tail) < 12 or tail[-4:] != MAGIC:
        raise DecodeError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 > len(tail):
        raise DecodeError(f"footer ({meta_len} bytes) longer than supplied tail ({len(tail)})")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise DecodeError("footer length does not match thrift struct end")
    meta["_footer_len"] = meta_len
    meta["_file_size"] = file_size
    return meta


def column_info(meta: dict, name: str) -> dict:
    """Locate a flat leaf column in a single-row-group file and summarize its chunk."""
    schema = meta[2]
    leaf = None
    for el in schema[1:]:
        if el.get(5):
            raise DecodeError("nested schemas are not supported")
        if el[4].decode() == name:
            leaf = el
    if leaf is None:
        raise DecodeError(f"column {name!r} not in schema")
    rgs = meta[4]
    if len(rgs) != 1:
        raise DecodeError(f"expected exactly one row group, found {len(rgs)}")
    for cc in rgs[0][1]:
        md = cc[3]
        if ".".join(p.decode() for p in md[3]) != name:
            continue
        dpo = md[9]
        dico = md.get(11)
        start = min(dpo, dico) if dico is not None else dpo
        st = md.get(12, {})
        info = {
            "name": name,
            "physical_type": md[1],
            "repetition": leaf.get(3, 0),
            "encodings": list(md[2]),
            "codec": md[4],
            "num_values": md[5],
            "uncompressed": md[6],
            "compressed": md[7],
            "data_page_offset": dpo,
            "dictionary_page_offset": dico,
            "chunk_start": start,
            "chunk_len": md[7],
            "num_rows": rgs[0][3],
            "file_rows": meta[3],
            "created_by": meta.get(6, b"").decode(errors="replace"),
            "stat_null_count": st.get(3),
            "stat_min": struct.unpack("<d", st[6])[0] if isinstance(st.get(6), bytes) and len(st[6]) == 8 else None,
            "stat_max": struct.unpack("<d", st[5])[0] if isinstance(st.get(5), bytes) and len(st[5]) == 8 else None,
        }
        if info["chunk_start"] + info["chunk_len"] > meta["_file_size"] - 8 - meta["_footer_len"]:
            raise DecodeError("column chunk overlaps footer")
        return info
    raise DecodeError(f"column {name!r} not in row group")


# --------------------------------------------------- RLE / bit-packed hybrid --


def rle_hybrid(data, pos: int, end: int, bit_width: int, count: int) -> tuple[list, int]:
    """Decode `count` values of the RLE/bit-packed hybrid encoding in data[pos:end].

    Returns (values, end_pos). Bit-packed runs are decoded group by group (8 values
    per group, `bit_width` bytes per group, LSB-first), so cost is linear.
    """
    out = []
    if bit_width == 0:
        return [0] * count, pos
    if bit_width > 32:
        raise DecodeError(f"bit width {bit_width} too large")
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    shifts = [i * bit_width for i in range(8)]
    frombytes = int.from_bytes
    while len(out) < count:
        if pos >= end:
            raise DecodeError("RLE hybrid data truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            nbytes = groups * bit_width
            if pos + nbytes > end:
                # the final group may be truncated in the stream only if it is padding;
                # parquet writers always emit full groups, so treat this as corruption
                raise DecodeError("bit-packed run truncated")
            p = pos
            for _ in range(groups):
                g = frombytes(data[p : p + bit_width], "little")
                p += bit_width
                out.extend([(g >> s) & mask for s in shifts])
            pos += nbytes
        else:
            run = header >> 1
            if pos + byte_width > end:
                raise DecodeError("RLE run value truncated")
            v = frombytes(data[pos : pos + byte_width], "little")
            if v > mask:
                raise DecodeError("RLE run value exceeds bit width")
            pos += byte_width
            out.extend([v] * run)
    if pos > end:
        raise DecodeError("RLE hybrid overran its section")
    return out[:count], pos


# ------------------------------------------------------------- column chunk --


def _decompress(codec, payload, size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 1:
        out = snappy_decompress(payload)
    else:
        raise DecodeError(f"unsupported codec {codec}")
    if len(out) != size:
        raise DecodeError(f"page uncompressed size mismatch ({len(out)} != {size})")
    return out


def decode_double_chunk(chunk: bytes, info: dict) -> tuple[list, dict]:
    """Decode a whole DOUBLE column chunk. Returns (values, stats).

    `values` has one entry per row: a float, or None for a null (definition level 0).
    """
    if info["physical_type"] != PQ_DOUBLE:
        raise DecodeError(f"column is not DOUBLE (physical type {info['physical_type']})")
    if info["repetition"] == 2:
        raise DecodeError("repeated columns are not supported")
    max_def = 1 if info["repetition"] == 1 else 0
    if len(chunk) != info["chunk_len"]:
        raise DecodeError(f"chunk length {len(chunk)} != footer {info['chunk_len']}")
    codec = info["codec"]
    dictionary = None
    values: list = []
    stats = {"pages": {}, "encodings": {}, "dictionary_size": 0, "nulls": 0}
    pos = 0
    n = len(chunk)
    while len(values) < info["num_values"]:
        if pos >= n:
            raise DecodeError("column chunk ended before num_values")
        reader = CompactReader(chunk, pos)
        ph = reader.struct()
        ptype, unc, comp = ph[1], ph[2], ph[3]
        stats["pages"][ptype] = stats["pages"].get(ptype, 0) + 1
        body_start = reader.pos
        body_end = body_start + comp
        if body_end > n:
            raise DecodeError("page payload truncated")
        payload = chunk[body_start:body_end]
        pos = body_end
        if ptype == 2:
            dh = ph[7]
            if dictionary is not None:
                raise DecodeError("second dictionary page")
            if dh.get(2, 0) not in (0, 2):
                raise DecodeError(f"unsupported dictionary encoding {dh.get(2)}")
            data = _decompress(codec, payload, unc)
            cnt = dh[1]
            if len(data) != 8 * cnt:
                raise DecodeError("dictionary page size != 8 * num_values")
            dictionary = list(struct.unpack(f"<{cnt}d", data))
            stats["dictionary_size"] = cnt
            continue
        if ptype == 0:
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise DecodeError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, 0)[0]
                defs, _ = rle_hybrid(data, 4, 4 + ln, 1, nvals)
                p = 4 + ln
            else:
                defs = None
        elif ptype == 3:
            dh = ph[8]
            nvals, enc, dl, rl = dh[1], dh[4], dh[5], dh[6]
            if rl:
                raise DecodeError("repetition levels are not supported")
            raw = payload
            if max_def:
                defs, _ = rle_hybrid(raw, 0, dl, 1, nvals)
            else:
                defs = None
            body = raw[dl:]
            data = _decompress(codec, body, unc - dl) if dh.get(7, True) else bytes(body)
            p = 0
        else:
            raise DecodeError(f"unsupported page type {ptype}")
        present = nvals if defs is None else sum(defs)
        stats["encodings"][enc] = stats["encodings"].get(enc, 0) + 1
        if enc == 0:
            if len(data) - p != 8 * present:
                raise DecodeError("PLAIN page size != 8 * present values")
            vals = struct.unpack_from(f"<{present}d", data, p)
        elif enc in (2, 8):
            if dictionary is None:
                raise DecodeError("dictionary-encoded page without dictionary")
            bw = data[p]
            idx, _ = rle_hybrid(data, p + 1, len(data), bw, present)
            nd = len(dictionary)
            if idx and max(idx) >= nd:
                raise DecodeError("dictionary index out of range")
            vals = [dictionary[i] for i in idx]
        else:
            raise DecodeError(f"unsupported value encoding {enc}")
        if defs is None:
            values.extend(vals)
        else:
            it = iter(vals)
            nulls = 0
            for d in defs:
                if d:
                    values.append(next(it))
                else:
                    values.append(None)
                    nulls += 1
            stats["nulls"] += nulls
    if len(values) != info["num_values"]:
        raise DecodeError("column value count mismatch")
    if pos != n:
        raise DecodeError(f"{n - pos} trailing bytes after the last page")
    return values, stats


def kept_values(values) -> tuple[array, int, int]:
    """Apply the missing-value policy: drop nulls and NaN, keep stored order.

    Returns (little-endian float64 array, n_null, n_nan). Infinite values are fatal.
    """
    out = array("d")
    n_null = n_nan = 0
    for v in values:
        if v is None:
            n_null += 1
        elif v != v:
            n_nan += 1
        elif math.isinf(v):
            raise DecodeError("infinite value in column")
        else:
            out.append(v)
    if sys.byteorder != "little":
        out.byteswap()
    return out, n_null, n_nan
