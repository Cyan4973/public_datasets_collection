"""ONS GERACAO_USINA-2 monthly parquet access on top of minipq (pure stdlib).

The monthly files are written by parquet-cpp-arrow 5.0.0 from a pandas frame:
one row group, snappy, data page v1, every column OPTIONAL; din_instante is an
INT96 timestamp, every other column (including val_geracao) is a BYTE_ARRAY
UTF-8 string with a dictionary page followed by RLE_DICTIONARY pages and,
for high-cardinality columns, PLAIN fallback pages.

minipq only decodes BYTE_ARRAY columns, so this module adds an INT96 column
iterator built from the same primitives (page headers, snappy, RLE hybrid).
"""

from __future__ import annotations

import datetime
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

EXPECTED_COLUMNS = [
    "din_instante",
    "id_subsistema",
    "nom_subsistema",
    "id_estado",
    "nom_estado",
    "cod_modalidadeoperacao",
    "nom_tipousina",
    "nom_tipocombustivel",
    "nom_usina",
    "id_ons",
    "ceg",
    "val_geracao",
]
INT96 = 3
BYTE_ARRAY = 6
_EPOCH = datetime.datetime(1970, 1, 1)
_JULIAN_UNIX_EPOCH = 2440588


class OnsFormatError(ValueError):
    pass


def open_month(path):
    """Open one monthly parquet; return (fh, info, columns-by-name).

    Enforces the schema the recipe was written against: the 12 documented
    columns in order, all OPTIONAL, din_instante INT96 and the rest BYTE_ARRAY,
    exactly one row group.
    """
    size = os.path.getsize(path)
    fh = open(path, "rb")
    fh.seek(max(0, size - (1 << 20)))
    tail = fh.read()
    meta, _ = minipq.read_footer(tail, size)
    info = minipq.describe(meta)
    names = [leaf["name"] for leaf in info["leaves"]]
    if names != EXPECTED_COLUMNS:
        raise OnsFormatError(f"{path}: unexpected columns {names}")
    for leaf in info["leaves"]:
        want = INT96 if leaf["name"] == "din_instante" else BYTE_ARRAY
        if leaf["type"] != want or leaf["repetition"] != 1:
            raise OnsFormatError(f"{path}: column {leaf['name']} type/repetition {leaf['type']}/{leaf['repetition']}")
    if len(info["row_groups"]) != 1:
        raise OnsFormatError(f"{path}: expected 1 row group, found {len(info['row_groups'])}")
    rg = info["row_groups"][0]
    if rg["num_rows"] != info["num_rows"]:
        raise OnsFormatError(f"{path}: row group rows != file rows")
    cols = {c["path"]: c for c in rg["columns"]}
    for c in cols.values():
        if c["num_values"] != info["num_rows"]:
            raise OnsFormatError(f"{path}: column {c['path']} has {c['num_values']} values for {info['num_rows']} rows")
    return fh, info, cols


def read_strings(fh, col):
    """All values of an optional BYTE_ARRAY column (bytes, or None for nulls)."""
    return list(minipq.iter_byte_array_column(fh, col, 1))


def _page_header(fh, pos):
    fh.seek(pos)
    head = fh.read(4096)
    reader = minipq.CompactReader(head)
    try:
        ph = reader.struct()
    except minipq.ThriftError:
        fh.seek(pos)
        head = fh.read(1 << 20)
        reader = minipq.CompactReader(head)
        ph = reader.struct()
    return ph, reader.pos


def iter_int96_column(fh, col):
    """Yield one raw 12-byte INT96 value (or None for nulls) per row.

    Supports a PLAIN dictionary page plus DATA_PAGE v1 pages with PLAIN,
    PLAIN_DICTIONARY or RLE_DICTIONARY values and RLE definition levels
    (max definition level 1). Anything else is a hard error.
    """
    if col["type"] != INT96:
        raise OnsFormatError(f"column {col['path']} is not INT96")
    start = col["data_page_offset"]
    if col["dictionary_page_offset"] is not None:
        start = min(start, col["dictionary_page_offset"])
    end = start + col["compressed"]
    codec = col["codec"]
    dictionary = None
    seen = 0
    pos = start
    while seen < col["num_values"]:
        if pos >= end:
            raise OnsFormatError("INT96 column chunk ended before num_values")
        ph, hlen = _page_header(fh, pos)
        ptype, unc, comp = ph[1], ph[2], ph[3]
        fh.seek(pos + hlen)
        payload = fh.read(comp)
        if len(payload) != comp:
            raise OnsFormatError("INT96 page payload truncated")
        pos += hlen + comp
        if ptype == 2:
            dh = ph[7]
            if dh.get(2, 0) not in (0, 2) or dictionary is not None:
                raise OnsFormatError("unsupported INT96 dictionary page")
            data = minipq._decompress(codec, payload, unc)
            if len(data) != dh[1] * 12:
                raise OnsFormatError("INT96 dictionary size mismatch")
            dictionary = [bytes(data[i : i + 12]) for i in range(0, len(data), 12)]
            continue
        if ptype != 0:
            raise OnsFormatError(f"unsupported INT96 page type {ptype}")
        dh = ph[5]
        nvals, enc = dh[1], dh[2]
        data = minipq._decompress(codec, payload, unc)
        if dh.get(3, 3) != 3:
            raise OnsFormatError("definition levels must be RLE encoded")
        ln = struct.unpack_from("<I", data, 0)[0]
        defs = minipq.rle_hybrid(data, 4, 4 + ln, 1, nvals)
        p = 4 + ln
        present = sum(defs)
        if enc == 0:
            if len(data) - p != present * 12:
                raise OnsFormatError("PLAIN INT96 page size mismatch")
            vals = [bytes(data[p + 12 * i : p + 12 * i + 12]) for i in range(present)]
        elif enc in (2, 8):
            if dictionary is None:
                raise OnsFormatError("dictionary-encoded INT96 page without dictionary")
            bw = data[p]
            idx = minipq.rle_hybrid(data, p + 1, len(data), bw, present)
            try:
                vals = [dictionary[i] for i in idx]
            except IndexError:
                raise OnsFormatError("INT96 dictionary index out of range") from None
        else:
            raise OnsFormatError(f"unsupported INT96 value encoding {enc}")
        it = iter(vals)
        for d in defs:
            yield next(it) if d else None
        seen += nvals
    if seen != col["num_values"]:
        raise OnsFormatError("INT96 column value count mismatch")
    if pos != end:
        raise OnsFormatError("INT96 column chunk has trailing bytes")


def int96_to_datetime(raw):
    """Arrow/Impala INT96: int64 nanoseconds of day + int32 Julian day, LE."""
    nanos, jday = struct.unpack("<qi", raw)
    if not 0 <= nanos < 86_400_000_000_000:
        raise OnsFormatError(f"INT96 nanoseconds of day out of range: {nanos}")
    if nanos % 1000:
        raise OnsFormatError("INT96 timestamp has sub-microsecond part")
    return _EPOCH + datetime.timedelta(days=jday - _JULIAN_UNIX_EPOCH, microseconds=nanos // 1000)


def datetime_to_int96(dt):
    """Inverse of int96_to_datetime (used by the synthetic self-test)."""
    delta = dt - _EPOCH
    jday = _JULIAN_UNIX_EPOCH + delta.days
    nanos = (delta.seconds * 1_000_000 + delta.microseconds) * 1000
    return struct.pack("<qi", nanos, jday)


def month_hours(year, month):
    """The expected hourly instants of one calendar month (naive local time)."""
    first = datetime.datetime(year, month, 1)
    nxt = datetime.datetime(year + (month == 12), month % 12 + 1, 1)
    n = int((nxt - first).total_seconds() // 3600)
    return [first + datetime.timedelta(hours=h) for h in range(n)]
