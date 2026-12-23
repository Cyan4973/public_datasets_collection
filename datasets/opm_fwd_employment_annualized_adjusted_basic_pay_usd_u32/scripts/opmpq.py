"""Minimal pure-stdlib Parquet reader for flat columns, used here on ranged
column-chunk downloads of the OPM data.opm.gov EHRI employment files.

Copied verbatim (apart from this docstring) from the accepted recipe
awsbc_lighter_perp_trade_usdc_notional_i64 (scripts/lighterpq.py), which
itself follows the accepted recipes
awsbc_eth_tx_eip1559_fee_bids_wei_i64 (scripts/ethpq.py) and
hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64 (scripts/minipq.py).
ZSTD pages are decompressed by the `zstd` command-line tool (subprocess), the
only non-stdlib dependency.

Scope (everything else is a hard error):
  * Thrift compact protocol decoding of FileMetaData and page headers
  * flat schemas; leaf columns of physical type INT32 (1), INT64 (2) or
    BYTE_ARRAY (6), optional or required (max definition level 0 or 1)
  * codecs UNCOMPRESSED (0) and ZSTD (6)
  * DICTIONARY_PAGE (PLAIN dictionary), DATA_PAGE (v1) and DATA_PAGE_V2
  * value encodings PLAIN (0), PLAIN_DICTIONARY (2), RLE_DICTIONARY (8); a chunk
    may switch from dictionary pages to PLAIN pages (dictionary overflow)
  * RLE/bit-packed hybrid definition levels, with the 4-byte length prefix in
    v1 and uncompressed levels in v2
"""

from __future__ import annotations

import struct
import subprocess
import sys
from array import array

MAGIC = b"PAR1"
INT32 = 1
INT64 = 2
BYTE_ARRAY = 6
CODEC_UNCOMPRESSED = 0
CODEC_ZSTD = 6
LITTLE = sys.byteorder == "little"


class ParquetError(ValueError):
    pass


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
    """Return {name: (physical_type, repetition)} for a flat schema."""
    leaves = {}
    for el in meta[2][1:]:
        if el.get(5):
            raise ParquetError("nested schemas are not supported")
        leaves[el[4].decode()] = (el.get(1), el.get(3, 0))
    return leaves


def column_chunks(meta, names):
    """Per row group: (num_rows, {name: chunk info}) for the requested columns."""
    out = []
    for rg in meta[4]:
        cols = {}
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(p.decode() for p in md[3])
            if path not in names:
                continue
            dpo = md[9]
            dico = md.get(11)
            start = min(dpo, dico) if dico else dpo
            cols[path] = {
                "type": md[1],
                "encodings": list(md[2]),
                "codec": md[4],
                "num_values": md[5],
                "uncompressed": md[6],
                "start": start,
                "length": md[7],
            }
        missing = [n for n in names if n not in cols]
        if missing:
            raise ParquetError(f"row group lacks columns {missing}")
        out.append((rg[3], cols))
    return out


# ------------------------------------------------------------ RLE hybrid ----


def rle_hybrid(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid encoding in data[pos:end] to a list.

    Bit-packed runs are decoded one 8-value group (bit_width bytes) at a time,
    so the cost is linear in the run length.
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
            for _ in range(groups):
                if pos + bit_width > end:
                    # a writer may truncate the final group to the bytes actually needed
                    need = ((num_values - len(out)) * bit_width + 7) // 8
                    if pos + need > end or need > bit_width:
                        raise ParquetError("bit-packed run truncated")
                    grp = int.from_bytes(data[pos:end], "little")
                    pos = end
                else:
                    grp = int.from_bytes(data[pos : pos + bit_width], "little")
                    pos += bit_width
                if bit_width == 0:
                    out.extend((0,) * 8)
                else:
                    out.extend([(grp >> s) & mask for s in shifts])
        else:  # RLE run
            run = header >> 1
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    del out[num_values:]
    return out


# ----------------------------------------------------------- page decode ----


def zstd_decompress(payload, size):
    """Decompress one zstd frame with the zstd CLI and check its size."""
    proc = subprocess.run(["zstd", "-d", "-q", "-c"], input=bytes(payload), capture_output=True)
    if proc.returncode != 0:
        raise ParquetError(f"zstd failed: {proc.stderr.decode(errors='replace').strip()}")
    if len(proc.stdout) != size:
        raise ParquetError(f"zstd output {len(proc.stdout)} bytes != declared {size}")
    return proc.stdout


def _decompress(codec, payload, size):
    if codec == CODEC_UNCOMPRESSED:
        out = bytes(payload)
        if len(out) != size:
            raise ParquetError(f"page uncompressed size mismatch {len(out)} != {size}")
        return out
    if codec == CODEC_ZSTD:
        return zstd_decompress(payload, size)
    raise ParquetError(f"unsupported codec {codec}")


def _plain_fixed(ptype, data, pos, count):
    width = 8 if ptype == INT64 else 4
    end = pos + width * count
    if end > len(data):
        raise ParquetError("PLAIN fixed-width values truncated")
    a = array("q" if ptype == INT64 else "i")
    if a.itemsize != width:
        raise ParquetError("platform array item size mismatch")
    a.frombytes(data[pos:end])
    if not LITTLE:
        a.byteswap()
    return list(a), end


def _plain_byte_array(data, pos, count):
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
    return out, pos


def _plain(ptype, data, pos, count):
    if ptype in (INT32, INT64):
        return _plain_fixed(ptype, data, pos, count)
    if ptype == BYTE_ARRAY:
        return _plain_byte_array(data, pos, count)
    raise ParquetError(f"unsupported physical type {ptype}")


def decode_chunk(buf, info, max_def, stats=None):
    """Decode one column chunk held entirely in `buf`.

    Returns (defs, values): defs is a bytearray with one 0/1 entry per row
    (all 1 when max_def == 0) and values a list of the present values in row
    order (int for INT32/INT64, bytes for BYTE_ARRAY). The page walk must
    consume exactly len(buf) bytes and match the footer's num_values and
    total_uncompressed_size.
    """
    ptype = info["type"]
    if ptype not in (INT32, INT64, BYTE_ARRAY):
        raise ParquetError(f"unsupported physical type {ptype}")
    if max_def not in (0, 1):
        raise ParquetError("only flat optional/required columns are supported")
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    codec = info["codec"]
    total = info["num_values"]
    defs = bytearray()
    values = []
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
        ptype_page, unc, comp = ph[1], ph[2], ph[3]
        body_start = reader.pos
        body_end = body_start + comp
        if body_end > len(buf):
            raise ParquetError("page payload truncated")
        payload = buf[body_start:body_end]
        pos = body_end
        unc_total += hdr_len + unc
        if stats is not None:
            key = f"page_type_{ptype_page}"
            stats[key] = stats.get(key, 0) + 1
        if ptype_page == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one chunk")
            data = _decompress(codec, payload, unc)
            dictionary, used = _plain(ptype, data, 0, dh[1])
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if ptype_page == 0:  # data page v1: levels and values compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("v1 definition levels must be RLE encoded")
                if len(data) < 4:
                    raise ParquetError("v1 page too short for definition levels")
                ln = struct.unpack_from("<I", data, 0)[0]
                if 4 + ln > len(data):
                    raise ParquetError("v1 definition levels overrun page")
                d = rle_hybrid(data, 4, 4 + ln, 1, nvals)
                p = 4 + ln
            else:
                d = None
        elif ptype_page == 3:  # data page v2: levels stored uncompressed before the values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl:
                raise ParquetError("repetition levels are not supported")
            if dl > comp:
                raise ParquetError("v2 definition levels overrun page")
            d = rle_hybrid(payload, 0, dl, 1, nvals) if max_def else None
            body = payload[dl:]
            if dh.get(7, True):
                data = _decompress(codec, body, unc - dl)
            else:
                if unc - dl != len(body):
                    raise ParquetError("v2 uncompressed body size mismatch")
                data = bytes(body)
            p = 0
            if max_def and dh.get(2) is not None and dh[2] != nvals - sum(d):
                raise ParquetError("v2 num_nulls disagrees with definition levels")
        else:
            raise ParquetError(f"unsupported page type {ptype_page}")
        if d is None:
            present = nvals
            defs.extend(b"\x01" * nvals)
        else:
            present = sum(d)
            defs.extend(bytes(d))
        if enc == 0:
            vals, used = _plain(ptype, data, p, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
            values.extend(vals)
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                if p >= len(data):
                    raise ParquetError("dictionary page body missing bit width")
                bw = data[p]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(data, p + 1, len(data), bw, present)
                nd = len(dictionary)
                if idx and max(idx) >= nd:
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
    return defs, values
