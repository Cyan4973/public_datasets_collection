"""Minimal pure-stdlib reader for Chandra ACIS Level-1 event files (evt1).

Used by discover.py, download_check.py and build.py (verify.sh carries its own
independent reader). Handles multi-block FITS headers (2880-byte blocks), data
padding, and computes the byte offset of the 'phas' column from the TFORM
codes of the EVENTS binary table (it does not hard-code the row layout).
"""
from __future__ import annotations

import gzip
import re
import struct
import zlib

BLOCK = 2880

# Byte width per element of each FITS binary-table TFORM type code.
TFORM_BYTES = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8,
               "C": 8, "M": 16, "P": 8, "Q": 16}


class FitsError(ValueError):
    pass


def _value(card: str) -> str:
    raw = card[10:].strip()
    if raw.startswith("'"):
        end, out = 1, []
        while end < len(raw):
            ch = raw[end]
            if ch == "'":
                if end + 1 < len(raw) and raw[end + 1] == "'":
                    out.append("'")
                    end += 2
                    continue
                break
            out.append(ch)
            end += 1
        return "".join(out).rstrip()
    return raw.split("/")[0].strip()


def parse_header(buf: bytes, offset: int) -> tuple[dict[str, str], int]:
    """Parse one FITS header at offset. Returns (cards, data_offset).

    Raises FitsError('incomplete header') if buf ends before END.
    """
    cards: dict[str, str] = {}
    pos = offset
    while True:
        if pos + BLOCK > len(buf):
            raise FitsError("incomplete header")
        block = buf[pos:pos + BLOCK]
        pos += BLOCK
        for j in range(0, BLOCK, 80):
            card = block[j:j + 80].decode("ascii", "strict")
            key = card[:8].strip()
            if key == "END" and not card[3:].strip():
                return cards, pos
            if card[8:10] == "= " and key not in cards:
                cards[key] = _value(card)


def data_unit_span(cards: dict[str, str]) -> tuple[int, int]:
    """(data bytes, padded bytes) of the data unit described by a header."""
    naxis = int(cards.get("NAXIS", "0"))
    if naxis == 0:
        return 0, 0
    size = abs(int(cards["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        size *= int(cards[f"NAXIS{i}"])
    size = int(cards.get("GCOUNT", "1")) * (size + int(cards.get("PCOUNT", "0")))
    padded = (size + BLOCK - 1) // BLOCK * BLOCK
    return size, padded


def column_layout(cards: dict[str, str]) -> list[tuple[str, str, int, int]]:
    """[(ttype, tform, byte_offset, byte_width)] from the TFORMn codes."""
    out, off = [], 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        form = cards[f"TFORM{i}"].strip()
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])(.*)", form)
        if not m:
            raise FitsError(f"unsupported TFORM{i}={form!r}")
        rep = int(m.group(1)) if m.group(1) else 1
        code = m.group(2)
        width = (rep + 7) // 8 if code == "X" else rep * TFORM_BYTES[code]
        out.append((cards.get(f"TTYPE{i}", "").strip(), form, off, width))
        off += width
    return out


def phas_offset(cards: dict[str, str]) -> int:
    """Byte offset of the 'phas' column; raises FitsError on layout problems."""
    layout = column_layout(cards)
    if sum(w for _n, _f, _o, w in layout) != int(cards["NAXIS1"]):
        raise FitsError("TFORM widths do not add up to NAXIS1")
    hits = [(i, o) for i, (n, f, o, w) in enumerate(layout, start=1) if n.lower() == "phas"]
    if len(hits) != 1:
        raise FitsError("no unique 'phas' column")
    return hits[0][1]


def events_problems(cards: dict[str, str]) -> list[str]:
    """Layout checks of the EVENTS header (empty list when acceptable)."""
    problems = []
    want = {"XTENSION": "BINTABLE", "EXTNAME": "EVENTS", "BITPIX": "8", "NAXIS": "2",
            "PCOUNT": "0", "GCOUNT": "1", "CONTENT": "EVT1", "HDUCLAS1": "EVENTS"}
    for key, value in want.items():
        if cards.get(key) != value:
            problems.append(f"{key}={cards.get(key)!r} (want {value!r})")
    try:
        layout = column_layout(cards)
        phas_offset(cards)
    except (FitsError, KeyError, ValueError) as exc:
        return problems + [f"column layout: {exc}"]
    for i, (name, form, _off, _w) in enumerate(layout, start=1):
        if name.lower() == "phas":
            if form != "9I":
                problems.append(f"phas TFORM{i}={form!r} (want '9I')")
            if cards.get(f"TDIM{i}", "").replace(" ", "") != "(3,3)":
                problems.append(f"phas TDIM{i}={cards.get(f'TDIM{i}')!r} (want '(3,3)')")
            if cards.get(f"TUNIT{i}") != "adu":
                problems.append(f"phas TUNIT{i}={cards.get(f'TUNIT{i}')!r} (want 'adu')")
            if (cards.get(f"TLMIN{i}"), cards.get(f"TLMAX{i}")) != ("-4096", "4095"):
                problems.append(f"phas TLMIN/TLMAX {cards.get(f'TLMIN{i}')}/{cards.get(f'TLMAX{i}')}")
            if f"TSCAL{i}" in cards or f"TZERO{i}" in cards or f"TNULL{i}" in cards:
                problems.append("phas has TSCAL/TZERO/TNULL (not plain int16)")
    return problems


def regime_problems(cards: dict[str, str], obsid: int) -> list[str]:
    """Selection checks: ACIS imaging, Timed Exposure FAINT 3x3, no on-chip summing."""
    problems = []
    want = {"INSTRUME": "ACIS", "TELESCOP": "CHANDRA", "GRATING": "NONE", "READMODE": "TIMED",
            "DATAMODE": "FAINT", "OBS_MODE": "POINTING", "DATACLAS": "OBSERVED",
            "SUM_2X2": "0", "CYCLE": "P"}
    for key, value in want.items():
        if cards.get(key) != value:
            problems.append(f"{key}={cards.get(key)!r} (want {value!r})")
    if cards.get("OBS_ID", "").strip() != str(obsid):
        problems.append(f"OBS_ID={cards.get('OBS_ID')!r}")
    return problems


def fits_datasum(data: bytes) -> int:
    """FITS ones'-complement 32-bit checksum of a padded data unit."""
    if len(data) % 4:
        raise FitsError("data unit not a multiple of 4 bytes")
    total = 0
    step = 1 << 20
    mv = memoryview(data)
    for start in range(0, len(data), step):
        chunk = mv[start:start + step]
        total += sum(struct.unpack(f">{len(chunk) // 4}I", chunk))
    while total >> 32:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total


def decompress_prefix(gz_prefix: bytes) -> bytes:
    """Decompress as much of a truncated gzip stream as possible."""
    return zlib.decompressobj(31).decompress(gz_prefix)


def read_fits_gz(path) -> bytes:
    with gzip.open(path, "rb") as handle:
        return handle.read()


def open_events(raw: bytes):
    """Walk HDUs to EXTNAME=EVENTS; return (primary, events, data_off, nrows)."""
    primary, off = parse_header(raw, 0)
    if primary.get("SIMPLE") != "T":
        raise FitsError("not a FITS file")
    off += data_unit_span(primary)[1]
    for _ in range(64):
        cards, data_off = parse_header(raw, off)
        if cards.get("EXTNAME") == "EVENTS":
            return primary, cards, data_off, int(cards["NAXIS2"])
        off = data_off + data_unit_span(cards)[1]
    raise FitsError("no EVENTS extension")


def trailing_hdus_ok(raw: bytes, off: int) -> list[str]:
    """Walk HDUs after offset off; return their EXTNAMEs (raises on truncation)."""
    names = []
    while off < len(raw):
        if not raw[off:].strip(b"\x00 "):
            break
        cards, d_off = parse_header(raw, off)
        _s, pad = data_unit_span(cards)
        if d_off + pad > len(raw):
            raise FitsError(f"truncated trailing HDU {cards.get('EXTNAME')}")
        names.append(cards.get("EXTNAME", ""))
        off = d_off + pad
    return names
