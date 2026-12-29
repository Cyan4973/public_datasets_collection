"""Minimal pure-stdlib Parquet reader for one nested list<double> leaf column
of the IRSA ZTF DR24 lightcurve HATS Parquet files (ranged column-chunk
downloads).

Adapted from the accepted recipe irsa_neowiser_single_exposure_w1_profile_flux_f64
(scripts/neopq.py, flat DOUBLE columns), itself derived from
awsbc_eth_tx_eip1559_fee_bids_wei_i64 and
hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64. The snappy and
Thrift compact readers are unchanged; the schema walk, level decoding and the
RLE/bit-packed hybrid decoder are extended for repetition levels and nested
definition levels.

Scope (everything else is a hard error):
  * Thrift compact protocol decoding of FileMetaData and page headers
  * nested schemas: max definition / repetition levels computed for every leaf
  * leaf columns of physical type DOUBLE
  * codecs UNCOMPRESSED (0) and SNAPPY (1)
  * DICTIONARY_PAGE (PLAIN double dictionary), DATA_PAGE (v1) and DATA_PAGE_V2
  * value encodings PLAIN (0), PLAIN_DICTIONARY (2), RLE_DICTIONARY (8); a chunk
    may switch from dictionary pages to PLAIN pages (dictionary overflow)
  * RLE/bit-packed hybrid repetition and definition levels of any bit width,
    with the 4-byte length prefix in v1 and uncompressed levels in v2
"""

from __future__ import annotations

import struct
import sys
from array import array

MAGIC = b"PAR1"
DOUBLE = 5
LITTLE = sys.byteorder == "little"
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


def schema_leaves(meta):
    """Walk the (possibly nested) schema tree.

    Returns {dotted_path: {"type", "repetition", "max_def", "max_rep"}} for
    every leaf. A non-root OPTIONAL element adds one definition level, a
    REPEATED element one definition and one repetition level.
    """
    elems = meta[2]
    leaves = {}
    pos = 1

    def walk(path, max_def, max_rep, count):
        nonlocal pos
        for _ in range(count):
            if pos >= len(elems):
                raise ParquetError("schema tree truncated")
            el = elems[pos]
            pos += 1
            rep = el.get(3, REQUIRED)
            d = max_def + (1 if rep in (OPTIONAL, REPEATED) else 0)
            r = max_rep + (1 if rep == REPEATED else 0)
            p = path + [el[4].decode()]
            nchild = el.get(5, 0)
            if nchild:
                walk(p, d, r, nchild)
            else:
                leaves[".".join(p)] = {"type": el.get(1), "repetition": rep, "max_def": d, "max_rep": r}

    walk([], 0, 0, elems[0].get(5, 0))
    if pos != len(elems):
        raise ParquetError("schema tree has trailing elements")
    return leaves


def row_group_chunk(meta, rg_index, name):
    """(num_rows, chunk info, statistics or None) of one leaf in one row group."""
    rgs = meta[4]
    if not 0 <= rg_index < len(rgs):
        raise ParquetError(f"row group {rg_index} out of range ({len(rgs)})")
    rg = rgs[rg_index]
    for cc in rg[1]:
        md = cc[3]
        path = ".".join(p.decode() for p in md[3])
        if path != name:
            continue
        dpo = md[9]
        dico = md.get(11)
        start = min(dpo, dico) if dico else dpo
        info = {
            "type": md[1],
            "encodings": list(md[2]),
            "codec": md[4],
            "num_values": md[5],
            "uncompressed": md[6],
            "start": start,
            "length": md[7],
        }
        st = md.get(12)
        stats = None
        if st:
            stats = {"null_count": st.get(3)}
            if 5 in st and 6 in st and len(st[5]) == 8 and len(st[6]) == 8:
                stats["max"] = struct.unpack("<d", st[5])[0]
                stats["min"] = struct.unpack("<d", st[6])[0]
        return rg[3], info, stats
    raise ParquetError(f"row group {rg_index} lacks column {name}")


# ------------------------------------------------------------ RLE hybrid ----


def rle_hybrid(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid encoding in data[pos:end] to a list.

    Bit-packed runs are unpacked one 8-value group at a time (each group is
    exactly bit_width bytes), so decoding is linear in the run length.
    """
    out = []
    mask = (1 << bit_width) - 1
    byte_width = (bit_width + 7) // 8
    shifts = [i * bit_width for i in range(8)]
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:  # bit-packed groups of 8 values
            groups = header >> 1
            if groups == 0:
                raise ParquetError("empty bit-packed run")
            need = ((num_values - len(out)) * bit_width + 7) // 8
            nbytes = groups * bit_width
            if pos + nbytes > end:
                # the final run may be truncated to the bytes actually needed
                if pos + need > end:
                    raise ParquetError("bit-packed run truncated")
                buf = bytes(data[pos:end]) + bytes(pos + nbytes - end)
                pos = end
            else:
                buf = data[pos : pos + nbytes]
                pos += nbytes
            if bit_width == 0:
                out.extend([0] * (groups * 8))
                continue
            fb = int.from_bytes
            for g in range(0, nbytes, bit_width):
                w = fb(buf[g : g + bit_width], "little")
                out.extend([(w >> s) & mask for s in shifts])
        else:  # RLE run
            run = header >> 1
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            if v > mask:
                raise ParquetError("RLE run value exceeds bit width")
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values]


def level_bit_width(max_level):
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


def _plain_double(data, pos, count):
    end = pos + 8 * count
    if end > len(data):
        raise ParquetError("PLAIN DOUBLE values truncated")
    a = array("d")
    a.frombytes(data[pos:end])
    if not LITTLE:
        a.byteswap()
    return a, end


def decode_double_chunk(buf, info, max_def, max_rep, stats=None):
    """Decode one DOUBLE leaf column chunk held entirely in `buf`.

    Returns (reps, defs, values): reps and defs are bytearrays with one entry
    per level slot (num_values of the chunk; reps all 0 when max_rep == 0,
    defs all max_def when max_def == 0) and values an array('d') of the leaf
    values whose definition level equals max_def, in stored order. The page
    walk must consume exactly len(buf) bytes.
    """
    if info["type"] != DOUBLE:
        raise ParquetError(f"column is physical type {info['type']}, not DOUBLE")
    if not 0 <= max_def <= 255 or not 0 <= max_rep <= 255:
        raise ParquetError("unsupported level depth")
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    dbw = level_bit_width(max_def)
    rbw = level_bit_width(max_rep)
    codec = info["codec"]
    total = info["num_values"]
    reps = bytearray()
    defs = bytearray()
    values = array("d")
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
            if seen:
                raise ParquetError("dictionary page after data pages")
            data = _decompress(codec, payload, unc)
            dictionary, used = _plain_double(data, 0, dh[1])
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if ptype == 0:  # data page v1: levels and values compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            r = d = None
            if max_rep:
                if dh.get(4, 3) != 3:
                    raise ParquetError("v1 repetition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                if p + 4 + ln > len(data):
                    raise ParquetError("v1 repetition levels overrun page")
                r = rle_hybrid(data, p + 4, p + 4 + ln, rbw, nvals)
                p += 4 + ln
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("v1 definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                if p + 4 + ln > len(data):
                    raise ParquetError("v1 definition levels overrun page")
                d = rle_hybrid(data, p + 4, p + 4 + ln, dbw, nvals)
                p += 4 + ln
        elif ptype == 3:  # data page v2: levels stored uncompressed before the values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if dl + rl > comp:
                raise ParquetError("v2 levels overrun page")
            if rl and not max_rep:
                raise ParquetError("v2 repetition levels in a non-repeated column")
            r = rle_hybrid(payload, 0, rl, rbw, nvals) if max_rep else None
            d = rle_hybrid(payload, rl, rl + dl, dbw, nvals) if max_def else None
            body = payload[rl + dl :]
            if dh.get(7, True):
                data = _decompress(codec, body, unc - rl - dl)
            else:
                if unc - rl - dl != len(body):
                    raise ParquetError("v2 uncompressed body size mismatch")
                data = bytes(body)
            p = 0
            if max_def and dh.get(2) is not None and dh[2] != nvals - d.count(max_def):
                raise ParquetError("v2 num_nulls disagrees with definition levels")
            if max_rep and dh.get(3) is not None and dh[3] != r.count(0):
                raise ParquetError("v2 num_rows disagrees with repetition levels")
        else:
            raise ParquetError(f"unsupported page type {ptype}")
        if r is None:
            reps.extend(bytes(nvals))
        else:
            if max(r) > max_rep:
                raise ParquetError("repetition level exceeds max_rep")
            reps.extend(bytes(r))
        if d is None:
            present = nvals
            defs.extend(bytes([max_def]) * nvals)
        else:
            if max(d) > max_def:
                raise ParquetError("definition level exceeds max_def")
            present = d.count(max_def)
            defs.extend(bytes(d))
        if enc == 0:
            vals, used = _plain_double(data, p, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
            values.extend(vals)
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                if p >= len(data):
                    raise ParquetError("dictionary page body missing index width")
                bw = data[p]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(data, p + 1, len(data), bw, present)
                nd = len(dictionary)
                if max(idx) >= nd:
                    raise ParquetError("dictionary index out of range")
                values.extend([dictionary[i] for i in idx])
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
    if dictionary is not None and stats is not None:
        stats["dictionary_size"] = len(dictionary)
    return reps, defs, values
