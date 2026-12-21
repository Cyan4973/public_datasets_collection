"""Minimal pure-stdlib Parquet reader for the DistillKit GLM-4.7 logits files.

Derived from the accepted recipe hf_jat_babyai_bosslevel_symbolic_object_grid_u8
(scripts/minipq.py, itself descended from the constellaration recipes) and
narrowed to what this recipe needs:

  * Thrift compact protocol decoding of the footer FileMetaData and page headers
  * codecs UNCOMPRESSED (0) and SNAPPY (1); raw snappy decoded in Python
  * DICTIONARY_PAGE (PLAIN INT32 dictionary), DATA_PAGE v1 and DATA_PAGE_V2,
    value encodings PLAIN, PLAIN_DICTIONARY and RLE_DICTIONARY
  * nested leaves with repetition levels: the levels are decoded with the
    RLE/bit-packed hybrid into one byte per level entry, and the bit-packed tail
    padding is truncated to the page's num_values
  * `iter_list_list_u8_rows` streams a `list<list<uint8>>` column (one Parquet
    row at a time) and enforces a fixed inner-list length
  * `list_lengths` returns per-row list lengths of a `list<...>` column from its
    levels alone (the values are not decoded)

Everything outside that scope is a hard error.
"""

from __future__ import annotations

import struct

MAGIC = b"PAR1"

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


def snappy_decompress(buf) -> bytearray:
    """Decode one raw (unframed) snappy block."""
    if not isinstance(buf, (bytes, bytearray)):
        buf = bytes(buf)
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
    return out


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


def read_footer(tail: bytes, file_size: int):
    """Parse FileMetaData from the trailing bytes of a parquet file.

    Returns (meta, footer_start_offset_in_file)."""
    if tail[-4:] != MAGIC:
        raise ParquetError("missing trailing PAR1 magic")
    meta_len = struct.unpack_from("<I", tail, len(tail) - 8)[0]
    if meta_len + 8 > len(tail):
        raise ParquetError(f"footer ({meta_len} bytes) longer than supplied tail")
    start = len(tail) - 8 - meta_len
    reader = CompactReader(tail, start)
    meta = reader.struct()
    if reader.pos != len(tail) - 8:
        raise ParquetError("footer length does not match thrift struct end")
    return meta, file_size - 8 - meta_len


def schema_leaf_levels(meta):
    """One dict per schema leaf: dotted path, physical type, max def/rep levels."""
    schema = meta[2]
    leaves = []
    pos = 1

    def walk(n_children, prefix, max_def, max_rep):
        nonlocal pos
        for _ in range(n_children):
            if pos >= len(schema):
                raise ParquetError("schema tree truncated")
            el = schema[pos]
            pos += 1
            rep = el.get(3, 0)  # 0 required, 1 optional, 2 repeated
            d = max_def + (1 if rep in (1, 2) else 0)
            r = max_rep + (1 if rep == 2 else 0)
            path = prefix + [el[4].decode()]
            nc = el.get(5, 0)
            if nc:
                walk(nc, path, d, r)
            else:
                leaves.append({"path": ".".join(path), "type": el.get(1), "max_def": d, "max_rep": r})

    walk(schema[0].get(5, 0), [], 0, 0)
    if pos != len(schema):
        raise ParquetError("schema tree has trailing elements")
    return leaves


def row_group_columns(meta):
    """Per row group: (num_rows, {dotted_path: column chunk dict})."""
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
        out.append((rg[3], cols))
    return out


def chunk_start(col):
    start = col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(col["dictionary_page_offset"], start)
    return start


# ------------------------------------------------ RLE / bit-packed hybrid --

_TABLES = {}


def _table(kind, shift, mask):
    key = (kind, shift, mask)
    t = _TABLES.get(key)
    if t is None:
        if kind == "r":
            t = bytes(((x >> shift) & mask) for x in range(256))
        else:
            t = bytes(((x & mask) << shift) for x in range(256))
        _TABLES[key] = t
    return t


def unpack_groups_u8(block, bit_width, ngroups):
    """Unpack `ngroups` groups of 8 little-endian bit-packed values (bit_width <= 8)
    into one byte per value with C-level slicing/translate (no per-value loop)."""
    n = 8 * ngroups
    if bit_width == 0:
        return bytearray(n)
    if not 1 <= bit_width <= 8:
        raise ParquetError(f"bit width {bit_width} > 8 not supported")
    need = ngroups * bit_width
    block = bytes(block)
    if len(block) < need:  # tolerate an unpadded final group
        block = block + bytes(need - len(block))
    if bit_width == 8:
        return bytearray(block[:need])
    mask = (1 << bit_width) - 1
    lanes = [block[k:need:bit_width] for k in range(bit_width)]
    out = bytearray(n)
    for i in range(8):
        off = i * bit_width
        a, s = off >> 3, off & 7
        lo = lanes[a].translate(_table("r", s, mask))
        if s + bit_width > 8:
            hb = s + bit_width - 8
            hi = lanes[a + 1].translate(_table("l", 8 - s, (1 << hb) - 1))
            lo = (int.from_bytes(lo, "little") | int.from_bytes(hi, "little")).to_bytes(ngroups, "little")
        out[i::8] = lo
    return out


def rle_hybrid_u8(data, pos, end, bit_width, num_values):
    """RLE/bit-packed hybrid decode of data[pos:end] into a bytearray holding
    exactly `num_values` entries (bit-packed padding past num_values is dropped)."""
    if not 0 <= bit_width <= 8:
        raise ParquetError(f"bit width {bit_width} > 8 not supported")
    parts = []
    got = 0
    byte_width = (bit_width + 7) // 8
    while got < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            nb = groups * bit_width
            if pos + nb > end and pos + nb - end >= bit_width:
                raise ParquetError("bit-packed run overruns its section")
            parts.append(unpack_groups_u8(data[pos : min(pos + nb, end)], bit_width, groups))
            pos += nb
            got += 8 * groups
        else:
            run = header >> 1
            v = data[pos] if byte_width else 0
            pos += byte_width
            if v >> bit_width:
                raise ParquetError("RLE run value exceeds bit width")
            parts.append(bytes((v,)) * run)
            got += run
    if pos > end + bit_width:
        raise ParquetError("RLE hybrid overran its section")
    out = bytearray(b"".join(parts))
    del out[num_values:]
    if len(out) != num_values:
        raise ParquetError("RLE hybrid produced too few values")
    return out


def _decompress(codec, payload, uncompressed_size):
    if codec == 0:
        out = bytearray(payload)
    elif codec == 1:
        out = snappy_decompress(payload)
    else:
        raise ParquetError(f"unsupported codec {codec}")
    if len(out) != uncompressed_size:
        raise ParquetError("page uncompressed size mismatch")
    return out


# ------------------------------------------------------------ page stream --


def iter_pages(buf, col, base, max_def, max_rep, decode_values=True, stats=None):
    """Walk every page of one column chunk held in `buf`.

    `base` is the file offset of buf[0]. Yields
      ("dict", dict_values_bytes_or_None, n_entries)            for dictionary pages
      ("data", nvals, rep_bytes, def_bytes, encoding, data, p)  for data pages
    where data[p:] is the (decompressed) value section. If decode_values is
    False, v1 pages are still decompressed (levels share the compressed body).
    """
    start = chunk_start(col) - base
    end = start + col["compressed"]
    if start < 0 or end > len(buf):
        raise ParquetError(f"column chunk {col['path']} not inside the supplied range")
    rbw = max_rep.bit_length()
    dbw = max_def.bit_length()
    codec = col["codec"]
    seen = 0
    pos = start
    while seen < col["num_values"]:
        if pos >= end:
            raise ParquetError("column chunk ended before num_values")
        reader = CompactReader(buf, pos)
        ph = reader.struct()
        pt, unc, comp = ph[1], ph[2], ph[3]
        body_start = reader.pos
        pos = body_start + comp
        if pos > end:
            raise ParquetError("page payload overruns the column chunk")
        payload = buf[body_start:pos]
        if stats is not None:
            stats.setdefault("page_types", {})
            stats["page_types"][pt] = stats["page_types"].get(pt, 0) + 1
        if pt == 2:
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if decode_values:
                yield ("dict", _decompress(codec, payload, unc), dh[1])
            else:
                yield ("dict", None, dh[1])
            continue
        if pt == 0:  # v1: [rep len+levels][def len+levels][values], all compressed together
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_rep:
                if dh.get(4, 3) != 3:
                    raise ParquetError("repetition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                rep = rle_hybrid_u8(data, p + 4, p + 4 + ln, rbw, nvals)
                p += 4 + ln
            else:
                rep = bytearray(nvals)
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                dfl = rle_hybrid_u8(data, p + 4, p + 4 + ln, dbw, nvals)
                p += 4 + ln
            else:
                dfl = bytearray(nvals)
        elif pt == 3:  # v2: uncompressed rep levels, def levels, then (maybe compressed) values
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            raw = bytes(payload)
            rep = rle_hybrid_u8(raw, 0, rl, rbw, nvals) if max_rep else bytearray(nvals)
            dfl = rle_hybrid_u8(raw, rl, rl + dl, dbw, nvals) if max_def else bytearray(nvals)
            body = raw[rl + dl :]
            if decode_values:
                data = _decompress(codec, body, unc - dl - rl) if dh.get(7, True) else bytearray(body)
            else:
                data = bytearray()
            p = 0
        else:
            raise ParquetError(f"unsupported page type {pt}")
        if max(rep, default=0) > max_rep or max(dfl, default=0) > max_def:
            raise ParquetError("level exceeds its declared maximum")
        seen += nvals
        yield ("data", nvals, rep, dfl, enc, data, p)
    if seen != col["num_values"]:
        raise ParquetError("column value count mismatch")
    if pos != end:
        raise ParquetError(f"column chunk has {end - pos} trailing bytes after num_values")


def _dict_table_int32_u8(data, count):
    """PLAIN INT32 dictionary whose entries all lie in 0..255 -> 256-byte translate table."""
    if len(data) != 4 * count:
        raise ParquetError("dictionary page size does not match its entry count")
    if count > 256:
        raise ParquetError("dictionary larger than 256 entries")
    lo = bytes(data[0::4])
    if any(data[1::4]) or any(data[2::4]) or any(data[3::4]):
        raise ParquetError("dictionary INT32 value outside 0..255")
    return lo + bytes(256 - count), count


def _plain_int32_u8(data, p, count):
    raw = bytes(data[p : p + 4 * count])
    if len(raw) != 4 * count or p + 4 * count != len(data):
        raise ParquetError("PLAIN INT32 page size mismatch")
    if any(raw[1::4]) or any(raw[2::4]) or any(raw[3::4]):
        raise ParquetError("PLAIN INT32 value outside 0..255")
    return bytearray(raw[0::4])


def iter_list_list_u8_rows(buf, col, base, max_def, max_rep, inner_len, stats):
    """Stream the rows of a `list<list<uint8>>` INT32 leaf column.

    Requires max_rep == 2, every entry fully defined (def == max_def: no null or
    empty list at any level) and every inner list exactly `inner_len` values long.
    Yields (row_index, values_bytearray) with len(values) a multiple of inner_len.
    """
    if col["type"] != 1:
        raise ParquetError("leaf is not INT32")
    if max_rep != 2:
        raise ParquetError("expected a list<list<...>> leaf (max_rep 2)")
    dict_table = None
    dict_size = 0
    g = 0  # global entry index within the column chunk
    row = None
    row_index = 0
    for item in iter_pages(buf, col, base, max_def, max_rep, True, stats):
        if item[0] == "dict":
            dict_table, dict_size = _dict_table_int32_u8(item[1], item[2])
            stats["dictionary_entries"] = dict_size
            continue
        _, nvals, rep, dfl, enc, data, p = item
        if dfl.count(max_def) != nvals:
            raise ParquetError(f"null or empty list at page starting entry {g} (def < {max_def})")
        # inner-list structure: entry k starts a new inner list iff rep[k] <= 1, and
        # that must happen exactly at global indices that are multiples of inner_len
        k0 = (-g) % inner_len
        starts = rep[k0::inner_len]
        if starts.count(2):
            raise ParquetError(f"inner list shorter/longer than {inner_len} near entry {g}")
        if rep.count(2) != nvals - len(starts):
            raise ParquetError(f"inner list not exactly {inner_len} values near entry {g}")
        if enc == 0:
            vals = _plain_int32_u8(data, p, nvals)
        elif enc in (2, 8):
            if dict_table is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            bw = data[p]
            idx = rle_hybrid_u8(data, p + 1, len(data), bw, nvals)
            if max(idx) >= dict_size:
                raise ParquetError("dictionary index out of range")
            vals = idx.translate(dict_table)
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        stats.setdefault("value_encodings", {})
        stats["value_encodings"][enc] = stats["value_encodings"].get(enc, 0) + 1
        cut = 0
        k = rep.find(0)
        while k != -1:
            if row is None:
                if k != 0:
                    raise ParquetError("column chunk does not start at a row boundary")
            else:
                row += vals[cut:k]
                yield row_index, row
                row_index += 1
            row = bytearray()
            cut = k
            k = rep.find(0, k + 1)
        if row is None:
            raise ParquetError("column chunk does not start at a row boundary")
        row += vals[cut:]
        g += nvals
    if row is not None:
        yield row_index, row
    if g % inner_len:
        raise ParquetError("column chunk value count is not a multiple of the inner length")


def list_lengths(buf, col, base, max_def, max_rep):
    """Per-row lengths of a `list<scalar>` leaf (max_rep 1) from its levels only.

    Every entry must be fully defined (no null list, empty list or null element)."""
    if max_rep != 1:
        raise ParquetError("expected a list<scalar> leaf (max_rep 1)")
    lengths = []
    cur = None
    for item in iter_pages(buf, col, base, max_def, max_rep, False, None):
        if item[0] == "dict":
            continue
        _, nvals, rep, dfl, enc, data, p = item
        if dfl.count(max_def) != nvals:
            raise ParquetError("null or empty list in list<scalar> column")
        cut = 0
        k = rep.find(0)
        while k != -1:
            if cur is None:
                if k != 0:
                    raise ParquetError("list column does not start at a row boundary")
            else:
                lengths.append(cur + (k - cut))
            cur = 0
            cut = k
            k = rep.find(0, k + 1)
        if cur is None:
            raise ParquetError("list column does not start at a row boundary")
        cur += nvals - cut
    if cur is not None:
        lengths.append(cur)
    return lengths
