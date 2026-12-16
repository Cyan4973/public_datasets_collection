"""Minimal pure-stdlib Parquet column-chunk reader for the WMU Ouster drives.

Derived from the accepted reader in
datasets/hf_unitree_g1_dex3_teleop_joint_state_f32/scripts/minipq.py
(Thrift compact footer, schema-tree level derivation, RLE/bit-packed hybrid,
PLAIN dictionary + RLE_DICTIONARY pages with PLAIN fallback, DATA_PAGE v1 and
DATA_PAGE_V2), adapted to:

  * read one column chunk from an in-memory buffer that holds exactly the
    byte range [chunk_start, chunk_start + total_compressed_size) of the file
    (that is all download.sh fetches), instead of a seekable full file
  * codecs UNCOMPRESSED (0), SNAPPY (1), GZIP (2) and ZSTD (6), read per
    column chunk from the footer; ZSTD uses the stdlib `compression.zstd`
    (Python >= 3.14) and falls back to the `zstd` CLI
  * optional page CRC32 checks when the writer stored them
  * fixed-width physical types INT32 (1), INT64 (2), FLOAT (4), DOUBLE (5),
    returned as raw little-endian PLAIN bytes (never re-encoded)

Everything else is a hard error.
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import zlib

MAGIC = b"PAR1"
FIXED_WIDTH = {1: 4, 2: 8, 4: 4, 5: 8}  # physical type -> bytes per value
CODEC_NAMES = {0: "UNCOMPRESSED", 1: "SNAPPY", 2: "GZIP", 6: "ZSTD"}


class ParquetError(ValueError):
    pass


# ---------------------------------------------------------------- varint ----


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


# ---------------------------------------------------------------- snappy ----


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


# ------------------------------------------------------------------ zstd ----

try:  # Python >= 3.14
    from compression import zstd as _zstd  # type: ignore
except ImportError:  # pragma: no cover - exercised only on older Pythons
    _zstd = None

ZSTD_BACKEND = "compression.zstd" if _zstd is not None else ("zstd-cli" if shutil.which("zstd") else "none")


def zstd_decompress(payload) -> bytes:
    if _zstd is not None:
        try:
            return _zstd.decompress(bytes(payload))
        except _zstd.ZstdError as exc:
            raise ParquetError(f"zstd: {exc}") from None
    exe = shutil.which("zstd")
    if not exe:
        raise ParquetError("ZSTD codec needs Python >= 3.14 (compression.zstd) or the zstd CLI")
    res = subprocess.run([exe, "-d", "-c", "-q"], input=bytes(payload), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    if res.returncode != 0:
        raise ParquetError("zstd CLI failed to decompress a page")
    return res.stdout


def decompress(codec, payload, uncompressed_size) -> bytes:
    if codec == 0:
        out = bytes(payload)
    elif codec == 1:
        out = snappy_decompress(bytes(payload))
    elif codec == 2:
        out = zlib.decompress(bytes(payload), 31)
    elif codec == 6:
        out = zstd_decompress(payload)
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != uncompressed_size:
        raise ParquetError(f"page uncompressed size mismatch ({len(out)} != {uncompressed_size})")
    return out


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


def read_footer(tail: bytes):
    """Parse FileMetaData from a byte string that ends with the file's footer.

    Returns (meta, footer_bytes) where footer_bytes = thrift length + 8.
    """
    if len(tail) < 12 or tail[-4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta, meta_len + 8


def schema_leaves(meta):
    """Return {dotted_path: leaf} with physical type, logical/converted type and max levels."""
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
            rep = el.get(3, 0)  # 0 required, 1 optional, 2 repeated
            d = max_def + (1 if rep in (1, 2) else 0)
            r = max_rep + (1 if rep == 2 else 0)
            path = prefix + [name]
            children = el.get(5, 0)
            if children:
                walk(path, d, r, children)
            else:
                leaves[".".join(path)] = {
                    "path": ".".join(path),
                    "type": el.get(1),
                    "converted_type": el.get(6),
                    "logical_type": el.get(10),
                    "max_def": d,
                    "max_rep": r,
                }

    walk([], 0, 0, schema[0].get(5, 0))
    if pos != len(schema):
        raise ParquetError("schema tree has trailing elements")
    return leaves


def row_groups(meta):
    """Return [{num_rows, columns: {path: column-chunk dict}}] for every row group."""
    out = []
    for rg in meta[4]:
        cols = {}
        for cc in rg[1]:
            md = cc[3]
            path = ".".join(p.decode() for p in md[3])
            dpo = md.get(11)
            start = md[9] if dpo is None else min(dpo, md[9])
            cols[path] = {
                "path": path,
                "type": md[1],
                "encodings": md[2],
                "codec": md[4],
                "num_values": md[5],
                "uncompressed": md[6],
                "compressed": md[7],
                "data_page_offset": md[9],
                "dictionary_page_offset": dpo,
                "chunk_start": start,
                "statistics": md.get(12),
            }
        out.append({"num_rows": rg[3], "columns": cols})
    return out


# ------------------------------------------------- RLE / bit-packed hybrid --

_UNPACK1 = [bytes((b >> i) & 1 for i in range(8)) for b in range(256)]
_UNPACK2 = [bytes((b >> (2 * i)) & 3 for i in range(4)) for b in range(256)]


def rle_hybrid_ints(data, pos, end, bit_width, num_values):
    """Decode the RLE/bit-packed hybrid in data[pos:end] to a list of ints."""
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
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
                raise ParquetError("bit-packed run truncated")
            # Blocks of up to 32 groups (256 values) share one integer; keeps
            # every shift on a small int (bounded cost for huge runs).
            block = 32 * bit_width
            p = pos
            while p < stop:
                q = min(p + block, stop)
                big = frm(data[p:q], "little")
                nv = (q - p) // bit_width * 8
                out.extend([(big >> (i * bit_width)) & mask for i in range(nv)])
                p = q
            pos = stop
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = frm(data[pos : pos + byte_width], "little") if byte_width else 0
            if v > mask:
                raise ParquetError("RLE run value exceeds bit width")
            pos += byte_width
            out.extend([v] * run)
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    del out[num_values:]
    return out


def rle_hybrid_levels(data, pos, end, bit_width, num_values):
    """Decode hybrid-encoded levels (values < 256) to a bytearray, one byte per level."""
    if bit_width not in (1, 2):
        return bytearray(rle_hybrid_ints(data, pos, end, bit_width, num_values))
    table = _UNPACK1 if bit_width == 1 else _UNPACK2
    out = bytearray()
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            nbytes = (header >> 1) * bit_width
            if pos + nbytes > end:
                raise ParquetError("bit-packed level run truncated")
            out += b"".join([table[b] for b in data[pos : pos + nbytes]])
            pos += nbytes
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos >= end:
                raise ParquetError("RLE level value truncated")
            v = data[pos]
            pos += 1
            if v >> bit_width:
                raise ParquetError("RLE level value exceeds bit width")
            out += bytes([v]) * run
    if pos > end:
        raise ParquetError("RLE hybrid overran its section")
    del out[num_values:]
    return out


# ------------------------------------------------------------ page reader --


def read_column_chunk(buf, col, leaf, stats=None):
    """Decode one fixed-width column chunk held entirely in `buf`.

    `buf` must be exactly the bytes [col['chunk_start'], +col['compressed']).
    Returns (rep_levels, def_levels, values): levels are bytearrays, one byte
    per level slot; values are the concatenated little-endian PLAIN bytes of
    the non-null values in order.
    """
    ptype = col["type"]
    if ptype not in FIXED_WIDTH or leaf["type"] != ptype:
        raise ParquetError(f"column {col['path']} is not a supported fixed-width type ({ptype})")
    if len(buf) != col["compressed"]:
        raise ParquetError(f"chunk buffer holds {len(buf)} bytes, footer says {col['compressed']}")
    width = FIXED_WIDTH[ptype]
    max_def, max_rep = leaf["max_def"], leaf["max_rep"]
    dbw, rbw = max_def.bit_length(), max_rep.bit_length()
    codec = col["codec"]
    if codec not in CODEC_NAMES:
        raise ParquetError(f"unsupported codec {codec}")
    end = len(buf)
    dictionary = None
    reps = bytearray()
    defs = bytearray()
    values = []
    seen = 0
    pos = 0
    counts = {}
    while seen < col["num_values"]:
        if pos >= end:
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        pt, unc, comp = ph[1], ph[2], ph[3]
        p0 = reader.pos
        if p0 + comp > end:
            raise ParquetError("page payload runs past the column chunk")
        payload = buf[p0 : p0 + comp]
        pos = p0 + comp
        if 4 in ph:
            crc = ph[4] & 0xFFFFFFFF
            if zlib.crc32(payload) != crc:
                raise ParquetError("page CRC32 mismatch")
            counts["crc_checked"] = counts.get("crc_checked", 0) + 1
        if pt == 2:  # dictionary page
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page in one column chunk")
            data = decompress(codec, payload, unc)
            if len(data) != dh[1] * width:
                raise ParquetError("dictionary page size does not match its value count")
            dictionary = [data[i : i + width] for i in range(0, len(data), width)]
            counts["dictionary"] = counts.get("dictionary", 0) + 1
            continue
        if pt == 0:  # DATA_PAGE v1: [rep][def][values], all compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = decompress(codec, payload, unc)
            p = 0
            if max_rep:
                if dh.get(4, 3) != 3:
                    raise ParquetError("repetition levels must be RLE encoded")
                if p + 4 > len(data):
                    raise ParquetError("truncated repetition-level length")
                ln = struct.unpack_from("<I", data, p)[0]
                if p + 4 + ln > len(data):
                    raise ParquetError("repetition levels overrun the page")
                r = rle_hybrid_levels(data, p + 4, p + 4 + ln, rbw, nvals)
                p += 4 + ln
            else:
                r = bytes(nvals)
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                if p + 4 > len(data):
                    raise ParquetError("truncated definition-level length")
                ln = struct.unpack_from("<I", data, p)[0]
                if p + 4 + ln > len(data):
                    raise ParquetError("definition levels overrun the page")
                d = rle_hybrid_levels(data, p + 4, p + 4 + ln, dbw, nvals)
                p += 4 + ln
            else:
                d = bytes(nvals)
            body, bp = data, p
            kind = "v1"
        elif pt == 3:  # DATA_PAGE_V2: uncompressed [rep][def] (no length prefix), then values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            if rl + dl > len(payload):
                raise ParquetError("v2 level sections overrun the page")
            raw = bytes(payload)
            r = rle_hybrid_levels(raw, 0, rl, rbw, nvals) if max_rep else bytes(nvals)
            d = rle_hybrid_levels(raw, rl, rl + dl, dbw, nvals) if max_def else bytes(nvals)
            rest = raw[rl + dl :]
            if dh.get(7, True):
                body = decompress(codec, rest, unc - rl - dl)
            else:
                if len(rest) != unc - rl - dl:
                    raise ParquetError("uncompressed v2 page size mismatch")
                body = rest
            bp = 0
            kind = "v2"
        else:
            raise ParquetError(f"unsupported page type {pt}")
        present = d.count(max_def) if max_def else nvals
        if enc == 0:
            if len(body) - bp != present * width:
                raise ParquetError(f"PLAIN page holds {len(body) - bp} bytes for {present} values")
            values.append(bytes(body[bp:]))
            ename = "plain"
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                if bp >= len(body):
                    raise ParquetError("dictionary page body missing its bit width")
                bw = body[bp]
                if bw > 32:
                    raise ParquetError("dictionary index bit width too large")
                idx = rle_hybrid_ints(body, bp + 1, len(body), bw, present)
                if idx and max(idx) >= len(dictionary):
                    raise ParquetError("dictionary index out of range")
                values.append(b"".join([dictionary[i] for i in idx]))
            ename = "dict"
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        key = f"{kind}_{ename}"
        counts[key] = counts.get(key, 0) + 1
        reps += r
        defs += d
        seen += nvals
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if pos != end:
        raise ParquetError("column chunk has trailing bytes after the last page")
    if stats is not None:
        for k, v in counts.items():
            stats[k] = stats.get(k, 0) + v
    return reps, defs, b"".join(values)


def split_fixed_lists(reps, defs, values, max_def, width, row_len, num_rows):
    """Split a LIST column into rows of exactly `row_len` non-null elements.

    Hard errors on null lists, empty lists, null elements (any definition level
    below max_def), rows of the wrong length, or a row count mismatch.
    Returns a list of `num_rows` bytes objects (row_len * width bytes each).
    """
    n = num_rows * row_len
    if len(reps) != n or len(defs) != n:
        raise ParquetError(f"level count {len(reps)} != {num_rows} rows x {row_len}")
    if defs.count(max_def) != n:
        bad = n - defs.count(max_def)
        raise ParquetError(f"{bad} level slots are null lists, empty lists or null elements")
    pattern = b"\x00" + b"\x01" * (row_len - 1)
    if bytes(reps) != pattern * num_rows:
        if reps.count(0) != num_rows:
            raise ParquetError(f"repetition levels start {reps.count(0)} rows, expected {num_rows}")
        raise ParquetError(f"some row does not hold exactly {row_len} elements")
    rb = row_len * width
    if len(values) != n * width:
        raise ParquetError("decoded value bytes do not match the level count")
    return [values[i * rb : (i + 1) * rb] for i in range(num_rows)]
