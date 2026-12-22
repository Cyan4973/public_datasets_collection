"""Minimal pure-stdlib Parquet reader for the Sapphire Rapids per-core MSR files.

Copied from the accepted recipe datasets/orfeo_hpc_net_interface_cumulative_
bytes_recv_u64/scripts/orfeopq.py and extended with physical types INT32 (1)
and DOUBLE (5) (PLAIN values read via array('i') / array('d')).

Scope (everything else is rejected loudly):
  * flat schemas, REQUIRED or OPTIONAL leaves (max definition level 0 or 1)
  * codecs UNCOMPRESSED (0) and ZSTD (6, via Python 3.14 compression.zstd)
  * DICTIONARY_PAGE (PLAIN dictionary), DATA_PAGE (v1) and DATA_PAGE_V2
  * value encodings PLAIN (0), PLAIN_DICTIONARY (2), RLE_DICTIONARY (8); a
    chunk may switch from dictionary pages to PLAIN pages (dictionary overflow)
  * DELTA_BINARY_PACKED (5) for INT32/INT64 and BYTE_STREAM_SPLIT (9) for
    INT32/INT64/DOUBLE (written by parquet-cpp-arrow 21 in this source)
  * physical types INT32 (1), INT64 (2), DOUBLE (5) and BYTE_ARRAY (6)

The Thrift compact reader, RLE/bit-packed hybrid decoder and page walk follow
the accepted reader datasets/awsbc_eth_tx_eip1559_fee_bids_wei_i64/scripts/
ethpq.py, extended with ZSTD and BYTE_ARRAY support. Self-test:
scripts/selftest_sprpq.py.
"""

import struct
import sys
from array import array

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover - checked at runtime
    _zstd = None

MAGIC = b"PAR1"
INT32 = 1
INT64 = 2
DOUBLE = 5
BYTE_ARRAY = 6
LITTLE = sys.byteorder == "little"


class ParquetError(Exception):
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


def read_footer(tail):
    """Parse FileMetaData from a buffer that ends with <meta><len:u32><PAR1>."""
    if len(tail) < 8 or tail[-4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta


def read_file_footer(fh):
    fh.seek(0, 2)
    size = fh.tell()
    if size < 12:
        raise ParquetError("file too small for parquet")
    fh.seek(0)
    if fh.read(4) != MAGIC:
        raise ParquetError("missing leading PAR1 magic")
    fh.seek(size - 8)
    last8 = fh.read(8)
    if last8[4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", last8, 0)[0]
    if meta_len + 12 > size:
        raise ParquetError("footer length exceeds file size")
    fh.seek(size - 8 - meta_len)
    return read_footer(fh.read(meta_len + 8))


def schema_leaves(meta):
    """Return {name: (physical_type, repetition_type)} for a flat schema."""
    leaves = {}
    root = meta[2][0]
    if root.get(5) != len(meta[2]) - 1:
        raise ParquetError("schema root child count mismatch (nested schema?)")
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
            if cc.get(1):
                raise ParquetError("external column chunk files are not supported")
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
                "null_count": (md.get(12) or {}).get(3),
            }
        missing = [n for n in names if n not in cols]
        if missing:
            raise ParquetError(f"row group lacks columns {missing}")
        out.append((rg[3], cols))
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
        if header & 1:  # bit-packed groups of 8 values, bit_width bytes each
            groups = header >> 1
            count = groups * 8
            nbytes = groups * bit_width
            if bit_width == 0:
                out.extend([0] * count)
                continue
            if pos + nbytes > end:
                # the final run may be truncated to the bytes actually needed
                need = ((num_values - len(out)) * bit_width + 7) // 8
                if pos + need > end:
                    raise ParquetError("bit-packed run truncated")
                raw = bytes(data[pos:end]) + bytes(pos + nbytes - end)
                pos = end
            else:
                raw = data[pos : pos + nbytes]
                pos += nbytes
            shifts = [k * bit_width for k in range(8)]
            frm = int.from_bytes
            for g in range(0, nbytes, bit_width):
                v = frm(raw[g : g + bit_width], "little")
                out.extend([(v >> s) & mask for s in shifts])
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


# ----------------------------------------------------------- page decode ----


def _decompress(codec, payload, size):
    if codec == 0:
        out = bytes(payload)
    elif codec == 6:
        if _zstd is None:
            raise ParquetError("ZSTD codec needs Python >= 3.14 (compression.zstd)")
        out = _zstd.decompress(bytes(payload))
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != size:
        raise ParquetError(f"page uncompressed size mismatch {len(out)} != {size}")
    return out


def _plain_int64(data, pos, count):
    end = pos + 8 * count
    if end > len(data):
        raise ParquetError("PLAIN INT64 values truncated")
    a = array("q")
    a.frombytes(data[pos:end])
    if not LITTLE:
        a.byteswap()
    return a, end


def _plain_fixed(code, width, name):
    def plain(data, pos, count):
        end = pos + width * count
        if end > len(data):
            raise ParquetError(f"PLAIN {name} values truncated")
        a = array(code)
        a.frombytes(data[pos:end])
        if not LITTLE:
            a.byteswap()
        return a, end
    return plain


_plain_int32 = _plain_fixed("i", 4, "INT32")
_plain_double = _plain_fixed("d", 8, "DOUBLE")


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


def _zz(v):
    return (v >> 1) ^ -(v & 1)


def delta_binary_packed(data, pos, count, bits):
    """Decode DELTA_BINARY_PACKED from data[pos:]; return (list of ints, end).

    Arithmetic wraps modulo 2**bits and results are signed `bits`-bit
    integers, as in the Parquet specification.
    """
    block_size, pos = _uvarint(data, pos)
    n_mini, pos = _uvarint(data, pos)
    total, pos = _uvarint(data, pos)
    first, pos = _uvarint(data, pos)
    first = _zz(first)
    if n_mini == 0 or block_size % 128 or block_size % n_mini or (block_size // n_mini) % 32:
        raise ParquetError(f"bad DELTA_BINARY_PACKED header {block_size}/{n_mini}")
    if total != count:
        raise ParquetError(f"DELTA_BINARY_PACKED holds {total} values, page expects {count}")
    per_mini = block_size // n_mini
    wrap = 1 << bits
    half = 1 << (bits - 1)
    out = []
    if total == 0:
        return out, pos
    cur = first
    out.append(cur)
    remaining = total - 1
    n = len(data)
    shifts_cache = {}
    while remaining > 0:
        min_delta, pos = _uvarint(data, pos)
        min_delta = _zz(min_delta)
        if pos + n_mini > n:
            raise ParquetError("DELTA_BINARY_PACKED bit widths truncated")
        widths = data[pos : pos + n_mini]
        pos += n_mini
        for bw in widths:
            if remaining <= 0:
                break  # unneeded miniblocks have a width byte but no body
            if bw > bits:
                raise ParquetError(f"DELTA_BINARY_PACKED miniblock width {bw} > {bits}")
            nbytes = per_mini * bw // 8
            if pos + nbytes > n:
                raise ParquetError("DELTA_BINARY_PACKED miniblock truncated")
            take = min(per_mini, remaining)
            if bw == 0:
                for _ in range(take):
                    cur = (cur + min_delta) % wrap
                    out.append(cur - wrap if cur >= half else cur)
            else:
                big = int.from_bytes(data[pos : pos + nbytes], "little")
                mask = (1 << bw) - 1
                for k in range(take):
                    cur = (cur + min_delta + ((big >> (k * bw)) & mask)) % wrap
                    out.append(cur - wrap if cur >= half else cur)
            pos += nbytes
            remaining -= take
    return out, pos


def byte_stream_split(data, pos, count, width):
    """Undo BYTE_STREAM_SPLIT: return (interleaved little-endian bytes, end)."""
    end = pos + width * count
    if end > len(data):
        raise ParquetError("BYTE_STREAM_SPLIT values truncated")
    out = bytearray(width * count)
    for k in range(width):
        out[k::width] = data[pos + k * count : pos + (k + 1) * count]
    return bytes(out), end


_WIDTH = {INT32: 4, INT64: 8, DOUBLE: 8}
_CODE = {INT32: "i", INT64: "q", DOUBLE: "d"}


def decode_chunk(buf, info, max_def, stats=None):
    """Decode one INT32, INT64, DOUBLE or BYTE_ARRAY column chunk held in `buf`.

    Returns (defs, values): defs is a bytearray with one 0/1 entry per row
    (all 1 when max_def == 0); values holds the present values in row order,
    an array('i'/'q'/'d') for INT32/INT64/DOUBLE or a list of bytes for BYTE_ARRAY. The page walk
    must consume exactly len(buf) bytes and match the footer's sizes.
    """
    ptype_col = info["type"]
    if ptype_col == INT64:
        plain = _plain_int64
        values = array("q")
    elif ptype_col == INT32:
        plain = _plain_int32
        values = array("i")
    elif ptype_col == DOUBLE:
        plain = _plain_double
        values = array("d")
    elif ptype_col == BYTE_ARRAY:
        plain = _plain_byte_array
        values = []
    else:
        raise ParquetError(f"unsupported physical type {ptype_col}")
    if max_def not in (0, 1):
        raise ParquetError("only flat optional/required columns are supported")
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    codec = info["codec"]
    total = info["num_values"]
    defs = bytearray()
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
            dictionary, used = plain(data, 0, dh[1])
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if ptype == 0:  # data page v1: levels and values compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("v1 definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, 0)[0]
                if 4 + ln > len(data):
                    raise ParquetError("v1 definition levels overrun page")
                d = rle_hybrid(data, 4, 4 + ln, 1, nvals)
                p = 4 + ln
            else:
                d = None
        elif ptype == 3:  # data page v2: levels stored uncompressed before values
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
            raise ParquetError(f"unsupported page type {ptype}")
        if d is None:
            present = nvals
            defs.extend(b"\x01" * nvals)
        else:
            present = sum(d)
            defs.extend(bytes(d))
        if enc == 0:
            vals, used = plain(data, p, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
            values.extend(vals)
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = data[p]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(data, p + 1, len(data), bw, present)
                nd = len(dictionary)
                if max(idx) >= nd:
                    raise ParquetError("dictionary index out of range")
                values.extend(dictionary[i] for i in idx)
        elif enc == 5 and ptype_col in (INT32, INT64):
            bits = 32 if ptype_col == INT32 else 64
            vals, used = delta_binary_packed(data, p, present, bits)
            if used != len(data):
                raise ParquetError("DELTA_BINARY_PACKED page has trailing bytes")
            values.extend(vals)
        elif enc == 9 and ptype_col in _WIDTH:
            raw, used = byte_stream_split(data, p, present, _WIDTH[ptype_col])
            if used != len(data):
                raise ParquetError("BYTE_STREAM_SPLIT page has trailing bytes")
            a = array(_CODE[ptype_col])
            a.frombytes(raw)
            if not LITTLE:
                a.byteswap()
            values.extend(a)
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


def read_chunk(fh, info):
    fh.seek(info["start"])
    buf = fh.read(info["length"])
    if len(buf) != info["length"]:
        raise ParquetError("column chunk extends past end of file")
    return buf
