"""Minimal pure-stdlib Parquet reader for the Hydromancer Reservoir
orderbooks_perps day files (DuckDB writer, ZSTD), ranged column-chunk downloads.

The Thrift compact reader and the RLE/bit-packed hybrid decoder are taken from
the accepted recipe hydromancer_hyperliquid_perp_fill_realized_pnl_i64
(scripts/hlpq.py, itself from awsbc_eth_tx_eip1559_fee_bids_wei_i64). The page
decoding here adds repetition/definition levels and the ZSTD codec.

Scope (everything else is a hard error):
  * Thrift compact FileMetaData and PageHeader
  * codecs UNCOMPRESSED (0) and ZSTD (6) (Python 3.14 compression.zstd, else
    the `zstd` CLI)
  * DICTIONARY_PAGE (PLAIN dictionary), DATA_PAGE (v1) and DATA_PAGE_V2
  * value encodings PLAIN (0), PLAIN_DICTIONARY (2), RLE_DICTIONARY (8)
  * physical types INT32 (1), INT64 (2), BYTE_ARRAY (6)
  * a column's max repetition / definition level is given by the caller (taken
    from the schema path); levels use the RLE hybrid encoding (v1: 4-byte
    length prefix; v2: lengths in the header, never compressed)

decode_column_chunk() returns (rep_levels, def_levels, values) where values
holds only the entries whose def level equals max_def, in order.
"""

from __future__ import annotations

import shutil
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
    """Walk the (depth-first, num_children-encoded) schema.

    Returns {dotted_path: {"physical_type", "converted_type", "max_rep",
    "max_def", "repetitions"}} for every leaf column.
    """
    els = meta[2]
    leaves = {}
    pos = 1

    def walk(prefix, rep, dfn, reps):
        nonlocal pos
        el = els[pos]
        pos += 1
        name = el[4].decode()
        r = el.get(3, 0)  # 0 REQUIRED, 1 OPTIONAL, 2 REPEATED
        nrep = rep + (1 if r == 2 else 0)
        ndef = dfn + (1 if r in (1, 2) else 0)
        path = prefix + [name]
        nch = el.get(5)
        if nch:
            for _ in range(nch):
                walk(path, nrep, ndef, reps + [r])
        else:
            leaves[".".join(path)] = {
                "physical_type": el.get(1),
                "converted_type": el.get(6),
                "max_rep": nrep,
                "max_def": ndef,
                "repetitions": reps + [r],
            }

    for _ in range(els[0].get(5, 0)):
        walk([], 0, 0, [])
    if pos != len(els):
        raise ParquetError("schema walk did not consume every element")
    return leaves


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
                raise ParquetError("RLE run of length 0")
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values]


def level_bit_width(max_level):
    return max_level.bit_length()


# ---------------------------------------------------------------- codecs ----


def zstd_decompress(payload) -> bytes:
    try:
        from compression import zstd  # Python >= 3.14
    except ImportError:
        zstd = None
    if zstd is not None:
        try:
            return zstd.decompress(bytes(payload))
        except zstd.ZstdError as exc:
            raise ParquetError(f"zstd: {exc}") from exc
    exe = shutil.which("zstd")
    if exe is None:
        raise ParquetError("ZSTD codec needs Python >= 3.14 or the zstd CLI")
    p = subprocess.run([exe, "-d", "-q", "-c"], input=bytes(payload), capture_output=True)
    if p.returncode != 0:
        raise ParquetError(f"zstd CLI failed: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout


def _decompress(codec, payload, size):
    if codec == CODEC_UNCOMPRESSED:
        out = bytes(payload)
    elif codec == CODEC_ZSTD:
        out = zstd_decompress(payload)
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != size:
        raise ParquetError(f"page uncompressed size mismatch {len(out)} != {size}")
    return out


# ----------------------------------------------------------- page decode ----


def _plain(data, pos, count, ptype):
    """PLAIN values of physical type `ptype`; returns (list_or_array, end)."""
    if ptype == INT32:
        end = pos + 4 * count
        if end > len(data):
            raise ParquetError("PLAIN INT32 values truncated")
        a = array("i")
        a.frombytes(data[pos:end])
        if sys.byteorder != "little":
            a.byteswap()
        return a, end
    if ptype == INT64:
        end = pos + 8 * count
        if end > len(data):
            raise ParquetError("PLAIN INT64 values truncated")
        a = array("q")
        a.frombytes(data[pos:end])
        if sys.byteorder != "little":
            a.byteswap()
        return a, end
    if ptype == BYTE_ARRAY:
        out = []
        for _ in range(count):
            if pos + 4 > len(data):
                raise ParquetError("PLAIN BYTE_ARRAY length truncated")
            n = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            if pos + n > len(data):
                raise ParquetError("PLAIN BYTE_ARRAY value truncated")
            out.append(bytes(data[pos : pos + n]))
            pos += n
        return out, pos
    raise ParquetError(f"unsupported physical type {ptype}")


def _levels_v1(data, pos, max_level, count):
    """v1 page level section: <u32 length><RLE hybrid>. Returns (levels, new_pos)."""
    if max_level == 0:
        return None, pos
    if pos + 4 > len(data):
        raise ParquetError("level length prefix truncated")
    n = struct.unpack_from("<I", data, pos)[0]
    start = pos + 4
    end = start + n
    if end > len(data):
        raise ParquetError("level section truncated")
    lv = rle_hybrid(data, start, end, level_bit_width(max_level), count)
    return lv, end


def decode_column_chunk(buf, info, ptype, max_rep, max_def, stats=None):
    """Decode one column chunk held entirely in `buf`.

    Returns (rep, dfn, values): rep/dfn are lists of length num_values (None
    when the max level is 0) and `values` holds one entry per level slot whose
    definition level equals max_def. The page walk must consume exactly
    len(buf) bytes and reproduce num_values and total_uncompressed_size.
    """
    if info["type"] != ptype:
        raise ParquetError(f"column is physical type {info['type']}, expected {ptype}")
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    codec = info["codec"]
    total = info["num_values"]
    reps = [] if max_rep else None
    defs = [] if max_def else None
    values = array("i") if ptype == INT32 else array("q") if ptype == INT64 else []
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
            dictionary, used = _plain(data, 0, dh[1], ptype)
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            continue
        if ptype_page == 0:  # data page v1: [rep][def] levels then values, all compressed
            dh = ph[5]
            nslots, enc = dh[1], dh[2]
            if max_rep and dh.get(4, 3) != 3:
                raise ParquetError("v1 repetition levels are not RLE")
            if max_def and dh.get(3, 3) != 3:
                raise ParquetError("v1 definition levels are not RLE")
            data = _decompress(codec, payload, unc)
            rl, p = _levels_v1(data, 0, max_rep, nslots)
            dl, p = _levels_v1(data, p, max_def, nslots)
            vdata, vpos = data, p
        elif ptype_page == 3:  # data page v2: levels uncompressed, lengths in header
            dh = ph[8]
            nslots, nnulls, enc = dh[1], dh.get(2, 0), dh[4]
            dlen, rlen = dh[5], dh[6]
            if rlen + dlen > len(payload):
                raise ParquetError("v2 level sections exceed page")
            if (rlen and not max_rep) or (dlen and not max_def):
                raise ParquetError("v2 page carries levels the schema does not allow")
            if nslots and ((max_rep and not rlen) or (max_def and not dlen)):
                raise ParquetError("v2 page lacks the level sections the schema requires")
            rl = rle_hybrid(payload, 0, rlen, level_bit_width(max_rep), nslots) if max_rep else None
            dl = (
                rle_hybrid(payload, rlen, rlen + dlen, level_bit_width(max_def), nslots)
                if max_def
                else None
            )
            body = payload[rlen + dlen :]
            if dh.get(7, True):
                vdata = _decompress(codec, body, unc - rlen - dlen)
            else:
                if unc - rlen - dlen != len(body):
                    raise ParquetError("v2 uncompressed body size mismatch")
                vdata = bytes(body)
            vpos = 0
        else:
            raise ParquetError(f"unsupported page type {ptype_page}")
        if rl is not None:
            if any(v > max_rep for v in rl):
                raise ParquetError("repetition level above max")
            reps.extend(rl)
        if dl is not None:
            if any(v > max_def for v in dl):
                raise ParquetError("definition level above max")
            defs.extend(dl)
            npresent = sum(1 for v in dl if v == max_def)
        else:
            npresent = nslots
        if ptype_page == 3 and dl is not None and nnulls != nslots - npresent:
            raise ParquetError("v2 num_nulls disagrees with definition levels")
        if enc == 0:
            vals, used = _plain(vdata, vpos, npresent, ptype)
            if used != len(vdata):
                raise ParquetError("PLAIN data page has trailing bytes")
            values.extend(vals)
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if npresent:
                if vpos >= len(vdata):
                    raise ParquetError("dictionary index width byte missing")
                bw = vdata[vpos]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_hybrid(vdata, vpos + 1, len(vdata), bw, npresent)
                nd = len(dictionary)
                for i in idx:
                    if i >= nd:
                        raise ParquetError("dictionary index out of range")
                values.extend(dictionary[i] for i in idx)
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        seen += nslots
        if stats is not None:
            key = f"encoding_{enc}"
            stats[key] = stats.get(key, 0) + 1
    if seen != total:
        raise ParquetError(f"column value count mismatch {seen} != {total}")
    if pos != len(buf):
        raise ParquetError(f"column chunk has {len(buf) - pos} trailing bytes")
    if unc_total != info["uncompressed"]:
        raise ParquetError(f"total_uncompressed_size mismatch {unc_total} != {info['uncompressed']}")
    if reps is not None and len(reps) != total:
        raise ParquetError("repetition level count mismatch")
    if defs is not None and len(defs) != total:
        raise ParquetError("definition level count mismatch")
    return reps, defs, values


def assemble_lists(rep, dfn, values, max_def):
    """Rebuild per-row lists of a LIST<struct{.., leaf}> leaf (max_rep 1).

    Level meaning for the orderbook n leaf (bids OPTIONAL > list REPEATED >
    element OPTIONAL > n OPTIONAL, max_def 4):
      0 list null, 1 list empty, 2 element null, 3 element present but n null,
      4 n present. Returns (rows, n_null_slots): each row is a list of ints
      with None for a null element/leaf, or None for a null list.
    """
    if max_def != 4:
        raise ParquetError(f"expected max definition level 4, got {max_def}")
    rows = []
    vi = 0
    nulls = 0
    cur = None
    started = False
    has_items = False  # the current row's list holds at least one slot
    for r, d in zip(rep, dfn):
        if r == 0:
            if started:
                rows.append(cur)
            started = True
            has_items = False
            if d == 0:
                cur = None
                continue
            cur = []
            if d == 1:
                continue
            has_items = True
        else:
            if not has_items:
                raise ParquetError("repeated entry continues a null or empty list")
            if d < 2:
                raise ParquetError("repeated entry with list-level definition")
        if d == 4:
            cur.append(values[vi])
            vi += 1
        else:  # d in (2, 3): null element or null n inside a list
            cur.append(None)
            nulls += 1
    if started:
        rows.append(cur)
    if vi != len(values):
        raise ParquetError(f"consumed {vi} of {len(values)} leaf values")
    return rows, nulls
