"""Minimal pure-stdlib Parquet reader for one flat REQUIRED
FIXED_LEN_BYTE_ARRAY DECIMAL column of the Hydromancer Reservoir Hyperliquid
fill files (ranged column-chunk downloads).

Snappy block decompression, the Thrift compact reader and the RLE hybrid
decoder follow the accepted recipe awsbc_eth_tx_eip1559_fee_bids_wei_i64
(scripts/ethpq.py); the page decoding here is specific to FLBA DECIMAL columns.

Scope (everything else is a hard error):
  * Thrift compact protocol decoding of FileMetaData and page headers
  * flat schemas; the decoded leaf is FIXED_LEN_BYTE_ARRAY (physical type 7)
    holding a big-endian two's-complement DECIMAL unscaled integer
  * codecs UNCOMPRESSED (0) and SNAPPY (1)
  * DICTIONARY_PAGE (PLAIN FLBA dictionary), DATA_PAGE (v1) and DATA_PAGE_V2
  * value encodings PLAIN (0), PLAIN_DICTIONARY (2), RLE_DICTIONARY (8); a chunk
    may switch from dictionary pages to PLAIN pages (dictionary overflow)
  * REQUIRED columns only (max definition level 0, no repetition levels)
  * every decoded unscaled integer must fit in signed int64
"""

from __future__ import annotations

import struct
import sys
from array import array

MAGIC = b"PAR1"
FIXED_LEN_BYTE_ARRAY = 7
LITTLE = sys.byteorder == "little"
INT64_MIN = -(1 << 63)
INT64_MAX = (1 << 63) - 1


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
        if kind == 0:  # literal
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
        if kind == 1:  # copy, 1-byte offset
            if pos >= n:
                raise ParquetError("snappy: truncated copy-1")
            length = ((tag >> 2) & 7) + 4
            offset = ((tag >> 5) << 8) | buf[pos]
            pos += 1
        elif kind == 2:  # copy, 2-byte offset
            if pos + 2 > n:
                raise ParquetError("snappy: truncated copy-2")
            length = (tag >> 2) + 1
            offset = buf[pos] | (buf[pos + 1] << 8)
            pos += 2
        else:  # copy, 4-byte offset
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
        else:  # overlapping copy: repeat the last `offset` bytes
            pattern = out[start:]
            out += (pattern * (length // offset + 1))[:length]
        if len(out) > expected:
            raise ParquetError("snappy: output exceeds declared length")
    if len(out) != expected:
        raise ParquetError(f"snappy: length mismatch header {expected} decoded {len(out)}")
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


# ---------------------------------------------------------------- footer ----


def footer_length(last8: bytes) -> int:
    if len(last8) != 8 or last8[4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    return struct.unpack_from("<I", last8, 0)[0]


def read_footer(tail: bytes):
    """Parse FileMetaData from a buffer that ends with <meta><len:u32><PAR1>."""
    meta_len = footer_length(tail[-8:])
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta


def schema_element(meta, name):
    """Return the SchemaElement dict of the flat leaf `name` (fatal if nested)."""
    found = None
    for el in meta[2][1:]:
        if el.get(5):
            raise ParquetError("nested schemas are not supported")
        if el[4].decode() == name:
            if found is not None:
                raise ParquetError(f"duplicate schema leaf {name}")
            found = el
    if found is None:
        raise ParquetError(f"schema lacks column {name}")
    return found


def decimal_schema(meta, name):
    """Describe the leaf as a dict of the fields the recipe pins."""
    el = schema_element(meta, name)
    logical = el.get(10) or {}
    dec = logical.get(5) if isinstance(logical, dict) else None
    return {
        "physical_type": el.get(1),
        "type_length": el.get(2),
        "repetition": el.get(3),
        "converted_type": el.get(6),
        "scale": el.get(7),
        "precision": el.get(8),
        "logical_decimal_scale": dec.get(1) if dec else None,
        "logical_decimal_precision": dec.get(2) if dec else None,
    }


def column_chunks(meta, name):
    """Per row group in file order: (num_rows, chunk info) for column `name`."""
    out = []
    for rg in meta[4]:
        found = None
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(p.decode() for p in md[3])
            if path != name:
                continue
            if found is not None:
                raise ParquetError(f"row group has two chunks for {name}")
            dpo = md[9]
            dico = md.get(11)
            start = min(dpo, dico) if dico else dpo
            found = {
                "type": md[1],
                "encodings": list(md[2]),
                "codec": md[4],
                "num_values": md[5],
                "uncompressed": md[6],
                "start": start,
                "length": md[7],
            }
        if found is None:
            raise ParquetError(f"row group lacks column {name}")
        out.append((rg[3], found))
    return out


# ------------------------------------------------------------ RLE hybrid ----


def rle_hybrid(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid encoding in data[pos:end] to a list."""
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:  # bit-packed groups of 8 values
            count = (header >> 1) * 8
            nbytes = (count * bit_width + 7) // 8
            if pos + nbytes > end:
                # the final group may be truncated to the bytes actually needed
                need = ((num_values - len(out)) * bit_width + 7) // 8
                if pos + need > end:
                    raise ParquetError("bit-packed run truncated")
                nbytes = end - pos
            chunk = int.from_bytes(data[pos : pos + nbytes], "little")
            pos += nbytes
            if bit_width == 0:
                out.extend([0] * count)
            else:
                out.extend([(chunk >> (i * bit_width)) & mask for i in range(count)])
        else:  # RLE run
            run = header >> 1
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values]


# ----------------------------------------------------------- page decode ----


def _decompress(codec, payload, size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 1:
        out = snappy_decompress(payload)
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != size:
        raise ParquetError(f"page uncompressed size mismatch {len(out)} != {size}")
    return out


def be_signed(data, pos, end, width):
    """Default conversion: big-endian two's-complement FLBA values to ints."""
    frm = int.from_bytes
    return [frm(data[i : i + width], "big", signed=True) for i in range(pos, end, width)]


def _plain_flba_decimal(data, pos, count, width, convert=None):
    """PLAIN FLBA: `count` big-endian two's-complement integers of `width` bytes."""
    end = pos + width * count
    if end > len(data):
        raise ParquetError("PLAIN FLBA values truncated")
    vals = (convert or be_signed)(data, pos, end, width)
    if len(vals) != count:
        raise ParquetError("FLBA converter returned a wrong value count")
    try:
        a = array("q", vals)
    except OverflowError as exc:
        bad = next(v for v in vals if v < INT64_MIN or v > INT64_MAX)
        raise ParquetError(f"decimal unscaled value {bad} does not fit int64") from exc
    return a, end


def decode_flba_decimal_chunk(buf, info, width, stats=None, convert=None):
    """Decode one REQUIRED FLBA DECIMAL column chunk held entirely in `buf`.

    Returns array('q') of the unscaled integers in row order. The page walk
    must consume exactly len(buf) bytes and reproduce the chunk's num_values
    and total_uncompressed_size. `convert` optionally replaces the
    big-endian-to-int conversion (verify uses an independent one).
    """
    if info["type"] != FIXED_LEN_BYTE_ARRAY:
        raise ParquetError(f"column is physical type {info['type']}, not FIXED_LEN_BYTE_ARRAY")
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    codec = info["codec"]
    total = info["num_values"]
    values = array("q")
    dictionary = None
    pos = 0
    seen = 0
    unc_total = 0
    while seen < total:
        if pos >= len(buf):
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        hdr_len = reader.pos - pos
        ptype, unc, comp = ph[1], ph[2], ph[3]
        body_start = reader.pos
        body_end = body_start + comp
        if body_end > len(buf):
            raise ParquetError("page payload truncated")
        payload = buf[body_start:body_end]
        pos = body_end
        unc_total += hdr_len + unc
        if stats is not None:
            key = f"page_type_{ptype}"
            stats[key] = stats.get(key, 0) + 1
        if ptype == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one chunk")
            data = _decompress(codec, payload, unc)
            dictionary, used = _plain_flba_decimal(data, 0, dh[1], width, convert)
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if ptype == 0:  # data page v1 (REQUIRED: no level sections)
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
        elif ptype == 3:  # data page v2
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if dl or rl:
                raise ParquetError("REQUIRED column page carries level bytes")
            if dh.get(2, 0):
                raise ParquetError("REQUIRED column page declares nulls")
            if dh.get(3, nvals) != nvals:
                raise ParquetError("v2 num_rows differs from num_values on a flat column")
            if dh.get(7, True):
                data = _decompress(codec, payload, unc)
            else:
                if unc != len(payload):
                    raise ParquetError("v2 uncompressed body size mismatch")
                data = bytes(payload)
        else:
            raise ParquetError(f"unsupported page type {ptype}")
        if enc == 0:
            vals, used = _plain_flba_decimal(data, 0, nvals, width, convert)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
            values.extend(vals)
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if nvals:
                bw = data[0]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(data, 1, len(data), bw, nvals)
                nd = len(dictionary)
                for i in idx:
                    if i >= nd:
                        raise ParquetError("dictionary index out of range")
                values.extend(dictionary[i] for i in idx)
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        seen += nvals
        if stats is not None:
            key = f"encoding_{enc}"
            stats[key] = stats.get(key, 0) + 1
    if seen != total:
        raise ParquetError(f"column value count mismatch {seen} != {total}")
    if len(values) != total:
        raise ParquetError(f"decoded {len(values)} values, expected {total}")
    if pos != len(buf):
        raise ParquetError(f"column chunk has {len(buf) - pos} trailing bytes")
    if unc_total != info["uncompressed"]:
        raise ParquetError(f"total_uncompressed_size mismatch {unc_total} != {info['uncompressed']}")
    return values
