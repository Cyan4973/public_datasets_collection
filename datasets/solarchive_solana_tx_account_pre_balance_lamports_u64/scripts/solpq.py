"""Minimal pure-stdlib Parquet reader for one nested FIXED_LEN_BYTE_ARRAY
column of the SolArchive Solana transaction files (ranged column-chunk
downloads): balance_changes.list.element.before, DECIMAL(38,9) in FLBA(16).

Snappy block decompression, the Thrift compact reader and the RLE/bit-packed
hybrid decoder follow the accepted recipe awsbc_eth_tx_eip1559_fee_bids_wei_i64
(scripts/ethpq.py); the nested level handling and FLBA decoding are new here.

Scope (everything else is a hard error):
  * Thrift compact protocol decoding of FileMetaData and page headers
  * schema walk giving max repetition / definition level of a leaf path
  * codecs UNCOMPRESSED (0) and SNAPPY (1)
  * DICTIONARY_PAGE (PLAIN FLBA dictionary), DATA_PAGE (v1) and DATA_PAGE_V2
  * value encodings PLAIN (0), PLAIN_DICTIONARY (2), RLE_DICTIONARY (8); a chunk
    may switch from dictionary pages to PLAIN pages (dictionary overflow)
  * RLE-encoded repetition and definition levels (v1: each prefixed with a
    4-byte length inside the compressed block; v2: stored uncompressed before
    the compressed values, lengths from the page header)
"""

from __future__ import annotations

import struct

MAGIC = b"PAR1"
FIXED_LEN_BYTE_ARRAY = 7
CONVERTED_DECIMAL = 5
REQUIRED, OPTIONAL, REPEATED = 0, 1, 2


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


def leaf_info(meta, path):
    """Walk the flattened schema tree; return the SchemaElement of the leaf at
    `path` (tuple of names) together with its max repetition and definition
    levels."""
    elems = meta[2]
    pos = 1

    def walk(prefix, rep, dfn, nchildren):
        nonlocal pos
        found = None
        for _ in range(nchildren):
            if pos >= len(elems):
                raise ParquetError("schema tree truncated")
            el = elems[pos]
            pos += 1
            name = el[4].decode()
            rt = el.get(3, REQUIRED)
            r = rep + (1 if rt == REPEATED else 0)
            d = dfn + (1 if rt != REQUIRED else 0)
            p = prefix + (name,)
            kids = el.get(5, 0)
            if kids:
                sub = walk(p, r, d, kids)
                if sub:
                    found = sub
            elif p == tuple(path):
                found = (el, r, d)
        return found

    root_kids = elems[0].get(5, 0)
    res = walk((), 0, 0, root_kids)
    if pos != len(elems):
        raise ParquetError("schema tree has trailing elements")
    if res is None:
        raise ParquetError(f"schema lacks leaf {'.'.join(path)}")
    return res


def column_chunks(meta, path):
    """Per row group: (num_rows, chunk info) for the leaf column `path`."""
    want = tuple(path)
    out = []
    for rg in meta[4]:
        hit = None
        for cc in rg[1]:
            md = cc[3]
            p = tuple(x.decode() for x in md[3])
            if p != want:
                continue
            dpo = md[9]
            dico = md.get(11)
            start = min(dpo, dico) if dico else dpo
            hit = {
                "type": md[1],
                "encodings": list(md[2]),
                "codec": md[4],
                "num_values": md[5],
                "uncompressed": md[6],
                "start": start,
                "length": md[7],
            }
        if hit is None:
            raise ParquetError(f"row group lacks column {'.'.join(want)}")
        out.append((rg[3], hit))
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
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values]


def bit_width_for(max_level):
    return max_level.bit_length()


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


def _levels_v1(data, p, max_level, nvals, enc_field, what):
    """v1 levels: <u32 length><RLE hybrid> inside the decompressed block."""
    if max_level == 0:
        return None, p
    if enc_field != 3:
        raise ParquetError(f"v1 {what} levels must be RLE encoded (got encoding {enc_field})")
    if p + 4 > len(data):
        raise ParquetError(f"v1 {what} level length truncated")
    ln = struct.unpack_from("<I", data, p)[0]
    if p + 4 + ln > len(data):
        raise ParquetError(f"v1 {what} levels overrun page")
    lv = rle_hybrid(data, p + 4, p + 4 + ln, bit_width_for(max_level), nvals)
    return lv, p + 4 + ln


def decode_flba_chunk(buf, info, width, max_rep, max_def, stats=None):
    """Structural faults in malformed metadata (missing Thrift fields, wrong
    value types) are reported as ParquetError like every other decode error."""
    try:
        return _decode_flba_chunk(buf, info, width, max_rep, max_def, stats)
    except (KeyError, IndexError, TypeError) as exc:
        raise ParquetError(f"malformed page metadata: {exc!r}") from exc


def _decode_flba_chunk(buf, info, width, max_rep, max_def, stats=None):
    """Decode one nested FLBA column chunk held entirely in `buf`.

    Returns (reps, defs, values): reps and defs are bytearrays with one entry
    per level slot (num_values in the chunk metadata), values is a bytes object
    holding the `width`-byte values of the slots whose definition level equals
    max_def, in order. The page walk must consume exactly len(buf) bytes and
    every size recorded in the metadata must match.
    """
    if info["type"] != FIXED_LEN_BYTE_ARRAY:
        raise ParquetError(f"column is physical type {info['type']}, not FIXED_LEN_BYTE_ARRAY")
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    if max_def > 255 or max_rep > 255:
        raise ParquetError("level too deep")
    codec = info["codec"]
    total = info["num_values"]
    reps = bytearray()
    defs = bytearray()
    values = bytearray()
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
            if len(data) != dh[1] * width:
                raise ParquetError("dictionary page size != num_values * width")
            dictionary = [data[i : i + width] for i in range(0, len(data), width)]
            continue
        if ptype == 0:  # data page v1: levels and values compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            r, p = _levels_v1(data, 0, max_rep, nvals, dh.get(4, 3), "repetition")
            d, p = _levels_v1(data, p, max_def, nvals, dh.get(3, 3), "definition")
        elif ptype == 3:  # data page v2: levels stored uncompressed before the values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl + dl > comp:
                raise ParquetError("v2 levels overrun page")
            if rl and not max_rep or dl and not max_def:
                raise ParquetError("v2 levels present for a level-free column")
            r = rle_hybrid(payload, 0, rl, bit_width_for(max_rep), nvals) if max_rep else None
            d = rle_hybrid(payload, rl, rl + dl, bit_width_for(max_def), nvals) if max_def else None
            body = payload[rl + dl :]
            if dh.get(7, True):
                data = _decompress(codec, body, unc - rl - dl)
            else:
                if unc - rl - dl != len(body):
                    raise ParquetError("v2 uncompressed body size mismatch")
                data = bytes(body)
            p = 0
        else:
            raise ParquetError(f"unsupported page type {ptype}")
        if r is None:
            reps.extend(b"\x00" * nvals)
        else:
            if max(r) > max_rep:
                raise ParquetError("repetition level exceeds max")
            reps.extend(bytes(r))
        if d is None:
            present = nvals
            defs.extend(bytes([max_def]) * nvals)
        else:
            if max(d) > max_def:
                raise ParquetError("definition level exceeds max")
            present = d.count(max_def)
            defs.extend(bytes(d))
        if ptype == 3:
            if dh[2] != nvals - present:
                raise ParquetError("v2 num_nulls disagrees with definition levels")
            if r is not None and dh[3] != r.count(0):
                raise ParquetError("v2 num_rows disagrees with repetition levels")
        if enc == 0:
            end = p + present * width
            if end != len(data):
                raise ParquetError(f"PLAIN FLBA page holds {len(data) - p} bytes for {present} values")
            values += data[p:end]
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = data[p]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(data, p + 1, len(data), bw, present)
                nd = len(dictionary)
                for i in idx:
                    if i >= nd:
                        raise ParquetError("dictionary index out of range")
                    values += dictionary[i]
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        seen += nvals
        if stats is not None:
            key = f"encoding_{enc}"
            stats[key] = stats.get(key, 0) + 1
    if seen != total:
        raise ParquetError(f"column value count mismatch {seen} != {total}")
    if pos != len(buf):
        raise ParquetError(f"column chunk has {len(buf) - pos} trailing bytes")
    if unc_total != info["uncompressed"]:
        raise ParquetError(f"total_uncompressed_size mismatch {unc_total} != {info['uncompressed']}")
    return reps, defs, bytes(values)
