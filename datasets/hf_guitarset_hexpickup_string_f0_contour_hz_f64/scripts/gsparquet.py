"""Minimal pure-stdlib Parquet column-chunk decoder for the GuitarSet HF repack.

Scope (deliberately narrow; anything else is a hard error):
  * Thrift compact protocol decoding of the footer FileMetaData and page headers
  * nested schemas: the leaf's max repetition / definition levels are derived
    from the schema tree (REQUIRED / OPTIONAL / REPEATED nodes)
  * codecs UNCOMPRESSED (0) and ZSTD (6); ZSTD is decoded by the `zstd` CLI
    (no Python dependency), one frame per page
  * DICTIONARY_PAGE (PLAIN dictionary) and DATA_PAGE v1 / DATA_PAGE_V2
  * PLAIN, PLAIN_DICTIONARY or RLE_DICTIONARY value encodings
  * physical types DOUBLE (5) and BYTE_ARRAY (6)
  * RLE/bit-packed hybrid repetition and definition levels of any bit width

A column chunk is decoded from a standalone byte string holding exactly the
chunk bytes [chunk_start, chunk_start + total_compressed_size), which is what
download.sh range-fetches.
"""

from __future__ import annotations

import shutil
import struct
import subprocess

MAGIC = b"PAR1"


class ParquetError(ValueError):
    pass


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
                raise ParquetError("varint too long")

    def zigzag(self):
        v = self.varint()
        return (v >> 1) ^ -(v & 1)

    def binary(self):
        n = self.varint()
        if self.pos + n > len(self.buf):
            raise ParquetError("truncated binary")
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
                raise ParquetError("truncated double")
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
        raise ParquetError(f"unknown compact type {t}")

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


# ----------------------------------------------------------------- footer --


def read_footer(tail: bytes):
    """Parse FileMetaData from bytes that end with the parquet footer.

    Returns (meta, footer_len) where footer_len = thrift metadata length.
    """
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
    return meta, meta_len


def leaf_levels(schema):
    """Map dotted leaf path -> (physical_type, max_rep, max_def) from a flat schema list."""
    out = {}
    pos = 1

    def walk(prefix, rep, dfn, nchildren):
        nonlocal pos
        for _ in range(nchildren):
            el = schema[pos]
            pos += 1
            name = el[4].decode()
            r = el.get(3, 0)  # 0 required, 1 optional, 2 repeated
            nrep = rep + (1 if r == 2 else 0)
            ndef = dfn + (1 if r in (1, 2) else 0)
            path = prefix + [name]
            if el.get(5):
                walk(path, nrep, ndef, el[5])
            else:
                out[".".join(path)] = (el.get(1), nrep, ndef)

    walk([], 0, 0, schema[0][5])
    if pos != len(schema):
        raise ParquetError("schema tree does not consume every element")
    return out


def column_chunks(meta, path):
    """Return one dict per row group for the column chunk with dotted `path`."""
    out = []
    for gi, rg in enumerate(meta[4]):
        found = None
        for cc in rg[1]:
            md = cc[3]
            if ".".join(p.decode() for p in md[3]) == path:
                found = md
        if found is None:
            raise ParquetError(f"row group {gi} has no column {path}")
        start = found[9]
        if found.get(11) is not None:
            start = min(start, found[11])
        out.append(
            {
                "row_group": gi,
                "num_rows": rg[3],
                "type": found[1],
                "codec": found[4],
                "num_values": found[5],
                "uncompressed": found[6],
                "compressed": found[7],
                "data_page_offset": found[9],
                "dictionary_page_offset": found.get(11),
                "start": start,
                "end": start + found[7],
            }
        )
    return out


# ------------------------------------------------------------- RLE hybrid --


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


def rle_hybrid(data, pos, end, bit_width, num_values):
    """Decode `num_values` values of the RLE/bit-packed hybrid encoding in data[pos:end]."""
    out = []
    byte_width = (bit_width + 7) // 8
    mask = (1 << bit_width) - 1
    while len(out) < num_values:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = _uvarint(data, pos)
        if header & 1:  # bit-packed: groups of 8 values
            count = (header >> 1) * 8
            nbytes = (count * bit_width + 7) // 8
            if pos + nbytes > end:
                # the final bit-packed run may be padded past the stored values;
                # the writer still emits whole bytes, so a short run is an error
                raise ParquetError("bit-packed run truncated")
            chunk = int.from_bytes(data[pos : pos + nbytes], "little")
            out.extend((chunk >> (i * bit_width)) & mask for i in range(count))
            pos += nbytes
        else:  # RLE run
            run = header >> 1
            if pos + byte_width > end:
                raise ParquetError("RLE run value truncated")
            v = int.from_bytes(data[pos : pos + byte_width], "little") if byte_width else 0
            if v > mask:
                raise ParquetError("RLE run value exceeds bit width")
            pos += byte_width
            out.extend([v] * run)
    return out[:num_values], pos


def rle_hybrid_encode(values, bit_width, bitpack_from=None):
    """Reference encoder used only by the self-test (alternates RLE and bit-packed runs)."""
    out = bytearray()
    byte_width = (bit_width + 7) // 8
    i = 0
    n = len(values)
    toggle = 0
    while i < n:
        use_rle = toggle % 2 == 0 if bitpack_from is None else i < bitpack_from
        toggle += 1
        if use_rle:
            v = values[i]
            j = i
            while j < n and values[j] == v and j - i < 37:
                j += 1
            hdr = (j - i) << 1
            while True:
                b = hdr & 0x7F
                hdr >>= 7
                out.append(b | (0x80 if hdr else 0))
                if not hdr:
                    break
            out += v.to_bytes(byte_width, "little") if byte_width else b""
            i = j
        else:
            take = values[i : i + 16]
            groups = (len(take) + 7) // 8
            padded = take + [0] * (groups * 8 - len(take))
            hdr = (groups << 1) | 1
            while True:
                b = hdr & 0x7F
                hdr >>= 7
                out.append(b | (0x80 if hdr else 0))
                if not hdr:
                    break
            acc = 0
            for k, v in enumerate(padded):
                acc |= v << (k * bit_width)
            out += acc.to_bytes((len(padded) * bit_width + 7) // 8, "little")
            i += len(take)
    return bytes(out)


# ---------------------------------------------------------------- pages --


def zstd_decompress(payload: bytes, expected: int) -> bytes:
    exe = shutil.which("zstd")
    if exe is None:
        raise ParquetError("zstd CLI not found on PATH")
    proc = subprocess.run([exe, "-d", "-q", "-c"], input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise ParquetError(f"zstd failed: {proc.stderr.decode(errors='replace').strip()}")
    if len(proc.stdout) != expected:
        raise ParquetError(f"zstd output {len(proc.stdout)} bytes != page uncompressed size {expected}")
    return proc.stdout


def _decompress(codec, payload, expected):
    if codec == 0:
        if len(payload) != expected:
            raise ParquetError("uncompressed page size mismatch")
        return bytes(payload)
    if codec == 6:
        return zstd_decompress(bytes(payload), expected)
    raise ParquetError(f"unsupported codec {codec}")


def _plain(ptype, data, pos, count):
    if ptype == 5:
        end = pos + 8 * count
        if end > len(data):
            raise ParquetError("PLAIN DOUBLE truncated")
        return list(struct.unpack_from(f"<{count}d", data, pos)), end
    if ptype == 6:
        vals = []
        for _ in range(count):
            if pos + 4 > len(data):
                raise ParquetError("PLAIN BYTE_ARRAY truncated")
            ln = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            if pos + ln > len(data):
                raise ParquetError("PLAIN BYTE_ARRAY value truncated")
            vals.append(bytes(data[pos : pos + ln]))
            pos += ln
        return vals, pos
    raise ParquetError(f"unsupported physical type {ptype}")


def decode_chunk(chunk: bytes, ptype, codec, num_values, max_rep, max_def, stats=None):
    """Decode a whole column chunk. Returns (reps, defs, values).

    reps/defs have one entry per level slot (== column metadata num_values);
    values holds only the non-null leaf values (def == max_def), in order.
    """
    rep_bw = max_rep.bit_length()
    def_bw = max_def.bit_length()
    reps, defs, values = [], [], []
    dictionary = None
    pos = 0
    pages = {"dictionary": 0, "data_v1": 0, "data_v2": 0, "dictionary_entries": 0}
    while pos < len(chunk):
        reader = CompactReader(chunk, pos)
        ph = reader.struct()
        ptype_page, unc, comp = ph[1], ph[2], ph[3]
        body_start = reader.pos
        body_end = body_start + comp
        if body_end > len(chunk):
            raise ParquetError("page payload runs past the column chunk")
        payload = chunk[body_start:body_end]
        pos = body_end
        if ptype_page == 2:
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dictionary is not None:
                raise ParquetError("second dictionary page")
            data = _decompress(codec, payload, unc)
            dictionary, used = _plain(ptype, data, 0, dh[1])
            if used != len(data):
                raise ParquetError("dictionary page has trailing bytes")
            pages["dictionary"] += 1
            pages["dictionary_entries"] += dh[1]
            continue
        if ptype_page == 0:
            dh = ph[5]
            nvals, enc = dh[1], dh[2]
            data = _decompress(codec, payload, unc)
            p = 0
            if max_rep:
                if dh.get(4, 3) != 3:
                    raise ParquetError("repetition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                r, used = rle_hybrid(data, p + 4, p + 4 + ln, rep_bw, nvals)
                p = p + 4 + ln
            else:
                r = [0] * nvals
            if max_def:
                if dh.get(3, 3) != 3:
                    raise ParquetError("definition levels must be RLE encoded")
                ln = struct.unpack_from("<I", data, p)[0]
                d, used = rle_hybrid(data, p + 4, p + 4 + ln, def_bw, nvals)
                p = p + 4 + ln
            else:
                d = [0] * nvals
            pages["data_v1"] += 1
        elif ptype_page == 3:
            dh = ph[8]
            nvals, enc = dh[1], dh[4]
            dl, rl = dh[5], dh[6]
            raw = bytes(payload)
            r = rle_hybrid(raw, 0, rl, rep_bw, nvals)[0] if max_rep else [0] * nvals
            d = rle_hybrid(raw, rl, rl + dl, def_bw, nvals)[0] if max_def else [0] * nvals
            body = raw[rl + dl :]
            data = _decompress(codec, body, unc - dl - rl) if dh.get(7, True) else body
            p = 0
            pages["data_v2"] += 1
        else:
            raise ParquetError(f"unsupported page type {ptype_page}")
        present = sum(1 for x in d if x == max_def)
        if enc == 0:
            vals, used = _plain(ptype, data, p, present)
            if used != len(data):
                raise ParquetError("PLAIN data page has trailing bytes")
        elif enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present:
                bw = data[p]
                idx, used = rle_hybrid(data, p + 1, len(data), bw, present)
                if max(idx) >= len(dictionary):
                    raise ParquetError("dictionary index out of range")
                vals = [dictionary[i] for i in idx]
            else:
                vals = []
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        reps.extend(r)
        defs.extend(d)
        values.extend(vals)
    if len(reps) != num_values:
        raise ParquetError(f"decoded {len(reps)} level slots != column num_values {num_values}")
    if pos != len(chunk):
        raise ParquetError("column chunk has trailing bytes")
    if stats is not None:
        stats.update(pages)
    return reps, defs, values


def assemble_flat(reps, defs, values, max_def):
    """Flat optional column (max_rep 0): one entry per row, None for nulls."""
    it = iter(values)
    return [next(it) if d == max_def else None for d in defs]


def assemble_list_of_lists(reps, defs, values):
    """Assemble an optional list<optional list<optional struct{optional leaf}>> leaf.

    Level map (max_rep 2, max_def 6): def 0 column null, 1 outer list empty,
    2 outer element null, 3 inner list empty, 4 inner element null, 5 leaf null,
    6 leaf present.  Any null below def 6 other than an empty inner list (def 3)
    is reported in `anomalies`; callers treat anomalies as fatal.

    Returns (rows, anomalies): rows is a list of rows, each a list of inner
    lists (python floats).
    """
    rows = []
    anomalies = {}
    it = iter(values)
    for r, d in zip(reps, defs):
        if r == 0:
            rows.append([])
        if not rows:
            raise ParquetError("first level slot does not start a row")
        row = rows[-1]
        if r <= 1:
            if d >= 2:
                row.append([])
            else:
                anomalies[f"def{d}"] = anomalies.get(f"def{d}", 0) + 1
                continue
        if d == 6:
            row[-1].append(next(it))
        elif d == 3:
            if r == 2:
                raise ParquetError("empty inner list inside a repeated inner run")
        else:
            anomalies[f"def{d}"] = anomalies.get(f"def{d}", 0) + 1
    if next(it, None) is not None:
        raise ParquetError("leaf values left over after assembly")
    return rows, anomalies
