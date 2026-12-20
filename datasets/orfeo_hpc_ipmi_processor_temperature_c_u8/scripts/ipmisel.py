"""Selective (row-subset) Parquet column-chunk decoding for the build path.

A day file of the ORFEO ipmi_sensor table holds ~160 M rows, of which only
~3% are the kept sensor. Instead of materialising every column, the build:

  1. decodes the `name` chunk to its dictionary *indices* only (for the usual
     8-bit index width the bit-packed runs are already one byte per row, so
     the index stream becomes a bytes object at C speed) and locates the rows
     whose index equals the target name's dictionary index;
  2. for every other column, walks the RLE/bit-packed hybrid runs and extracts
     the dictionary index (or PLAIN value) only at those rows.

Scope (anything else is rejected loudly): data pages v1 only; codecs
UNCOMPRESSED/ZSTD; PLAIN dictionaries; RLE_DICTIONARY/PLAIN_DICTIONARY pages,
and PLAIN pages for INT64/DOUBLE (dictionary overflow). Definition levels
(max 1) are honoured: a selected row whose value is null yields None.

The Thrift reader, footer parser and decompression come from orfeopq.py; the
independent full-decode path used by verify_samples.py is orfeopq.decode_chunk.
Both are cross-checked on a synthetic file by selftest_ipmi.py.
"""

import struct
from array import array
from bisect import bisect_left

import orfeopq as P

ParquetError = P.ParquetError

# byte -> 8 definition-level bytes (LSB first), for bit-packed bw=1 runs
_BITS8 = [bytes((b >> i) & 1 for i in range(8)) for b in range(256)]


def iter_pages(buf, info):
    """Yield ('dict', count, data) and ('data', nvals, enc, data) for a chunk.

    Checks that the walk consumes exactly the chunk and that the summed
    page sizes match the footer's total_uncompressed_size.
    """
    if len(buf) != info["length"]:
        raise ParquetError(f"chunk buffer {len(buf)} != total_compressed_size {info['length']}")
    codec = info["codec"]
    total = info["num_values"]
    pos = 0
    seen = 0
    unc_total = 0
    dict_seen = False
    while seen < total:
        if pos >= len(buf):
            raise ParquetError("column chunk ended before num_values")
        reader = P.CompactReader(buf, pos)
        ph = reader.struct()
        hdr_len = reader.pos - pos
        ptype, unc, comp = ph[1], ph[2], ph[3]
        body_end = reader.pos + comp
        if body_end > len(buf):
            raise ParquetError("page payload truncated")
        payload = buf[reader.pos:body_end]
        pos = body_end
        unc_total += hdr_len + unc
        data = P._decompress(codec, payload, unc)
        if ptype == 2:
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2):
                raise ParquetError(f"unsupported dictionary encoding {dh.get(2)}")
            if dict_seen:
                raise ParquetError("second dictionary page in one chunk")
            dict_seen = True
            yield ("dict", dh[1], data)
        elif ptype == 0:
            dh = ph[5]
            if dh.get(3, 3) != 3:
                raise ParquetError("v1 definition levels must be RLE encoded")
            seen += dh[1]
            yield ("data", dh[1], dh[2], data)
        else:
            raise ParquetError(f"unsupported page type {ptype} on the selective path")
    if seen != total:
        raise ParquetError(f"column value count mismatch {seen} != {total}")
    if pos != len(buf):
        raise ParquetError(f"column chunk has {len(buf) - pos} trailing bytes")
    if unc_total != info["uncompressed"]:
        raise ParquetError(f"total_uncompressed_size mismatch {unc_total} != {info['uncompressed']}")


def def_levels(data, pos, end, n):
    """Decode bw=1 RLE/bit-packed definition levels to a bytes object of 0/1."""
    parts = []
    got = 0
    while got < n:
        if pos >= end:
            raise ParquetError("definition levels truncated")
        header, pos = P._uvarint(data, pos)
        if header & 1:
            groups = header >> 1
            take = min(groups, end - pos)
            raw = data[pos:pos + take]
            if take < groups and (n - got) > take * 8:
                raise ParquetError("bit-packed definition levels truncated")
            pos += take
            chunk = b"".join(_BITS8[b] for b in raw)
            parts.append(chunk)
            got += len(chunk)
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos >= end:
                raise ParquetError("RLE level value truncated")
            v = data[pos]
            pos += 1
            if v > 1:
                raise ParquetError(f"definition level {v} > 1")
            parts.append(bytes([v]) * run)
            got += run
    out = b"".join(parts)[:n]
    if len(out) != n:
        raise ParquetError("definition level count mismatch")
    return out


def index_bytes8(data, pos, end, n):
    """Decode an 8-bit-wide dictionary index stream to a bytes object."""
    parts = []
    got = 0
    while got < n:
        if pos >= end:
            raise ParquetError("index stream truncated")
        header, pos = P._uvarint(data, pos)
        if header & 1:
            count = (header >> 1) * 8
            take = min(count, end - pos, n - got)
            if take < min(count, n - got):
                raise ParquetError("bit-packed index run truncated")
            parts.append(data[pos:pos + take])
            pos += min(count, end - pos)
            got += take
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos >= end:
                raise ParquetError("RLE index value truncated")
            parts.append(bytes([data[pos]]) * min(run, n - got))
            pos += 1
            got += min(run, n - got)
    return b"".join(parts)


def rle_select(data, pos, end, bw, num_values, wanted):
    """Values of the RLE/bit-packed hybrid stream at sorted indices `wanted`."""
    out = []
    nw = len(wanted)
    if not nw:
        return out
    if wanted[-1] >= num_values:
        raise ParquetError("selected index beyond page values")
    bytew = (bw + 7) // 8
    mask = (1 << bw) - 1
    frm = int.from_bytes
    k = 0
    base = 0
    while k < nw:
        if pos >= end:
            raise ParquetError("RLE hybrid run truncated")
        header, pos = P._uvarint(data, pos)
        if header & 1:
            count = (header >> 1) * 8
            start = pos
            pos = min(end, pos + (header >> 1) * bw)
            lim = base + count
            while k < nw and wanted[k] < lim:
                bit = (wanted[k] - base) * bw
                b0 = start + (bit >> 3)
                nb = ((bit & 7) + bw + 7) >> 3
                if b0 + nb > end and bw:
                    raise ParquetError("bit-packed run truncated")
                out.append((frm(data[b0:b0 + nb], "little") >> (bit & 7)) & mask)
                k += 1
            base = lim
        else:
            run = header >> 1
            if run == 0:
                raise ParquetError("zero-length RLE run")
            if pos + bytew > end:
                raise ParquetError("RLE run value truncated")
            v = frm(data[pos:pos + bytew], "little")
            pos += bytew
            lim = base + run
            while k < nw and wanted[k] < lim:
                out.append(v)
                k += 1
            base = lim
    return out


def _plain_dictionary(ptype, data, count):
    if ptype == P.INT64:
        vals, used = P._plain_int64(data, 0, count)
    elif ptype == P.DOUBLE:
        vals, used = P._plain_double(data, 0, count)
    elif ptype == P.BYTE_ARRAY:
        vals, used = P._plain_byte_array(data, 0, count)
    else:
        raise ParquetError(f"unsupported physical type {ptype}")
    if used != len(data):
        raise ParquetError("dictionary page has trailing bytes")
    return vals


def find_rows(buf, info, target, stats=None):
    """Rows (chunk-relative, ascending) whose BYTE_ARRAY value equals `target`.

    REQUIRED dictionary-encoded column only. Returns (rows array('I'),
    dictionary list). An absent target yields no rows.
    """
    if info["type"] != P.BYTE_ARRAY:
        raise ParquetError("find_rows needs a BYTE_ARRAY column")
    rows = array("I")
    dictionary = None
    t = None
    row0 = 0
    for page in iter_pages(buf, info):
        if page[0] == "dict":
            dictionary = _plain_dictionary(P.BYTE_ARRAY, page[2], page[1])
            t = dictionary.index(target) if target in dictionary else None
            continue
        _, nvals, enc, data = page
        if enc not in (2, 8) or dictionary is None:
            raise ParquetError(f"name column page encoding {enc} is not dictionary-based")
        if t is not None and nvals:
            bw = data[0]
            if bw == 8:
                idx = index_bytes8(data, 1, len(data), nvals)
                if len(idx) != nvals:
                    raise ParquetError("index stream length mismatch")
                if max(idx) >= len(dictionary):
                    raise ParquetError("dictionary index out of range")
                tb = bytes([t])
                i = idx.find(tb)
                while i != -1:
                    rows.append(row0 + i)
                    i = idx.find(tb, i + 1)
                if stats is not None:
                    stats["name_pages_bw8"] = stats.get("name_pages_bw8", 0) + 1
            else:
                idx = P.rle_hybrid(data, 1, len(data), bw, nvals)
                if max(idx) >= len(dictionary):
                    raise ParquetError("dictionary index out of range")
                rows.extend(row0 + i for i, v in enumerate(idx) if v == t)
                if stats is not None:
                    stats["name_pages_generic"] = stats.get("name_pages_generic", 0) + 1
        row0 += nvals
    return rows, (dictionary or [])


def select_values(buf, info, max_def, rows):
    """Values of one column chunk at ascending chunk-relative `rows`.

    Returns (values, dictionary) where values[i] is the value at rows[i] (None
    when null). Dictionary-encoded pages return decoded values.
    """
    ptype = info["type"]
    if max_def not in (0, 1):
        raise ParquetError("only flat optional/required columns are supported")
    out = []
    dictionary = None
    row0 = 0
    k = 0
    nrows = len(rows)
    for page in iter_pages(buf, info):
        if page[0] == "dict":
            dictionary = _plain_dictionary(ptype, page[2], page[1])
            continue
        _, nvals, enc, data = page
        lim = row0 + nvals
        k2 = bisect_left(rows, lim, k)
        sel = [r - row0 for r in rows[k:k2]]
        p = 0
        if max_def:
            ln = struct.unpack_from("<I", data, 0)[0]
            if 4 + ln > len(data):
                raise ParquetError("v1 definition levels overrun page")
            defs = def_levels(data, 4, 4 + ln, nvals)
            p = 4 + ln
            present_total = defs.count(1)
            ranks = []
            flags = []
            c = 0
            last = 0
            for r in sel:
                c += defs.count(1, last, r)
                last = r
                if defs[r]:
                    ranks.append(c)
                    flags.append(True)
                else:
                    flags.append(False)
        else:
            present_total = nvals
            ranks = sel
            flags = None
        if enc in (2, 8):
            if dictionary is None:
                raise ParquetError("dictionary-encoded page without dictionary")
            if present_total:
                bw = data[p]
                if bw > 32:
                    raise ParquetError(f"bad dictionary index width {bw}")
                idx = rle_select(data, p + 1, len(data), bw, present_total, ranks)
                nd = len(dictionary)
                if idx and max(idx) >= nd:
                    raise ParquetError("dictionary index out of range")
                vals = [dictionary[i] for i in idx]
            else:
                vals = []
        elif enc == 0:
            if ptype not in (P.INT64, P.DOUBLE):
                raise ParquetError("PLAIN BYTE_ARRAY pages are not supported on the selective path")
            if p + 8 * present_total != len(data):
                raise ParquetError("PLAIN data page size mismatch")
            fmt = "<q" if ptype == P.INT64 else "<d"
            vals = [struct.unpack_from(fmt, data, p + 8 * r)[0] for r in ranks]
        else:
            raise ParquetError(f"unsupported value encoding {enc}")
        if flags is None:
            out.extend(vals)
        else:
            it = iter(vals)
            out.extend(next(it) if f else None for f in flags)
        row0 = lim
        k = k2
    if k != nrows:
        raise ParquetError("selected rows beyond chunk end")
    return out, dictionary
