"""Minimal pure-stdlib FITS helpers for NuSTAR FPMA cleaned event files.

Used by discover.py, check_payload.py and build.py (verify.sh carries its own
independent reader).  Only what the recipe needs: 2880-byte header blocks,
BINTABLE column geometry from TFORMn, the EVENTS HDU located by EXTNAME, the
TIME and PRIOR columns located by TTYPE name, and the FITS DATASUM (32-bit
ones-complement sum of the data unit).
"""
from __future__ import annotations

import array
import re
import sys

BLOCK = 2880
TFORM_WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8,
               "C": 8, "M": 16, "P": 8, "Q": 16}
TFORM_RE = re.compile(r"(\d*)([LXBIJKAEDCMPQ])(\(\d+\))?")

# Regime pins shared by discovery, download validation and build.
SOFTVER = "Hea_12Mar2025_V6.35_nustardas_11Mar25_v2.1.5"
CALDBVER = "20250317"
MIN_EVENTS = 1000
MAX_GZ_BYTES = 50_000_000
COLUMNS = ("TIME", "PRIOR")


class FitsError(ValueError):
    pass


def _value(card: str) -> str:
    v = card[10:].strip()
    if v.startswith("'"):
        # string value: up to the closing quote ('' is an escaped quote)
        out, i = [], 1
        while i < len(v):
            if v[i] == "'":
                if i + 1 < len(v) and v[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(v[i])
            i += 1
        return "".join(out).rstrip()
    return v.split("/")[0].strip()


def read_header(buf, pos: int):
    """Parse one header starting at byte pos. Returns (cards, data_offset).

    Raises FitsError('truncated') when buf ends before the END card.
    Keywords keep their first occurrence.
    """
    cards: dict[str, str] = {}
    while True:
        block = bytes(buf[pos:pos + BLOCK])
        if len(block) < BLOCK:
            raise FitsError("truncated")
        pos += BLOCK
        for k in range(36):
            card = block[80 * k:80 * k + 80].decode("ascii", "strict")
            key = card[:8].strip()
            if key == "END" and not card[3:].strip():
                return cards, pos
            if card[8:10] == "= " and key not in cards:
                cards[key] = _value(card)


def data_size(cards: dict) -> int:
    naxis = int(cards.get("NAXIS", "0"))
    if naxis == 0:
        return 0
    n = 1
    for i in range(1, naxis + 1):
        n *= int(cards[f"NAXIS{i}"])
    bitpix = abs(int(cards["BITPIX"]))
    gcount = int(cards.get("GCOUNT", "1"))
    pcount = int(cards.get("PCOUNT", "0"))
    return bitpix // 8 * gcount * (pcount + n)


def padded(n: int) -> int:
    return -(-n // BLOCK) * BLOCK


def columns(cards: dict):
    """Return [(ttype, tform, offset, nbytes)] and check they sum to NAXIS1."""
    out, off = [], 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        tform = cards[f"TFORM{i}"].strip()
        m = TFORM_RE.fullmatch(tform)
        if m is None or (m.group(3) and m.group(2) not in "PQ"):
            raise FitsError(f"unsupported TFORM{i}={tform!r}")
        rep = int(m.group(1) or 1)
        nb = -(-rep // 8) if m.group(2) == "X" else rep * TFORM_WIDTH[m.group(2)]
        out.append((cards.get(f"TTYPE{i}", "").strip(), tform, off, nb))
        off += nb
    if off != int(cards["NAXIS1"]):
        raise FitsError(f"TFORM widths sum to {off}, NAXIS1={cards['NAXIS1']}")
    return out


def find_events(buf):
    """Walk HDUs from offset 0 until EXTNAME=EVENTS.

    Returns (primary_cards, events_cards, events_data_offset).  Raises
    FitsError('truncated') if buf ends before the EVENTS header is complete.
    """
    prim, pos = read_header(buf, 0)
    if prim.get("SIMPLE") != "T":
        raise FitsError("not a FITS file (SIMPLE != T)")
    pos += padded(data_size(prim))
    for _ in range(16):
        if bytes(buf[pos:pos + 8]) != b"XTENSION":
            if len(buf) < pos + 8:
                raise FitsError("truncated")
            raise FitsError("EVENTS extension not found")
        cards, dpos = read_header(buf, pos)
        if cards.get("EXTNAME") == "EVENTS":
            return prim, cards, dpos
        pos = dpos + padded(data_size(cards))
    raise FitsError("EVENTS extension not found within 16 HDUs")


def scalar_d_offsets(ev: dict):
    """Validate the EVENTS table geometry and return
    ({'TIME': off, 'PRIOR': off}, naxis1, naxis2).

    Both columns are located by TTYPE name (never by position), must be
    unique scalar '1D' columns in seconds, without TZERO/TSCAL/TNULL.
    """
    if ev.get("XTENSION") != "BINTABLE":
        raise FitsError(f"EVENTS XTENSION={ev.get('XTENSION')!r}")
    if ev.get("NAXIS") != "2" or ev.get("BITPIX") != "8":
        raise FitsError("EVENTS is not a 2-D 8-bit binary table")
    cols = columns(ev)
    names = [c[0] for c in cols]
    offs = {}
    for want in COLUMNS:
        if names.count(want) != 1:
            raise FitsError(f"EVENTS has no unique {want} column")
        idx = names.index(want)
        _, tform, off, nb = cols[idx]
        if tform != "1D" or nb != 8:
            raise FitsError(f"{want} is not scalar 1D (TFORM={tform!r})")
        for k in ("TZERO", "TSCAL", "TNULL"):
            if f"{k}{idx + 1}" in ev:
                raise FitsError(f"{want} carries {k}{idx + 1}")
        if ev.get(f"TUNIT{idx + 1}", "").strip() != "s":
            raise FitsError(f"{want} unit is not s")
        offs[want] = off
    return offs, int(ev["NAXIS1"]), int(ev["NAXIS2"])


def regime_problems(prim: dict, ev: dict, obsid: str) -> list[str]:
    """Header-level regime checks shared by discovery, download and build."""
    want = {
        "TELESCOP": "NuSTAR", "INSTRUME": "FPMA", "OBS_ID": obsid, "SOFTVER": SOFTVER,
        "CALDBVER": CALDBVER, "HDUCLAS1": "EVENTS", "OBSMODE": "SCIENCE",
        "DEPTHCUT": "NOMINAL", "DSVAL1": "0:26", "TIMESYS": "TT", "CLOCKAPP": "F",
        "TSORTKEY": "TIME",
    }
    bad = []
    for k, v in want.items():
        if ev.get(k, "").strip() != v:
            bad.append(f"{k}={ev.get(k)!r}!={v!r}")
    for k in ("SOFTVER", "CALDBVER", "CLOCKAPP", "INSTRUME"):
        if prim.get(k, "").strip() != want[k]:
            bad.append(f"primary {k}={prim.get(k)!r}")
    try:
        float(ev["TSTART"]), float(ev["TSTOP"])
    except (KeyError, ValueError):
        bad.append("TSTART/TSTOP missing")
    return bad


def datasum(data) -> int:
    """FITS DATASUM: 32-bit ones-complement sum of the big-endian data words."""
    mv = memoryview(data)
    if len(mv) % 4:
        raise FitsError("data unit length not a multiple of 4")
    words = array.array("H")
    words.frombytes(bytes(mv))
    if sys.byteorder == "little":
        words.byteswap()
    # Sum the high and low 16-bit halves separately, then fold carries
    # end-around (FITS checksum convention, Seaman et al.).
    hi = sum(words[0::2])
    lo = sum(words[1::2])
    while (hi >> 16) or (lo >> 16):
        hicarry, locarry = hi >> 16, lo >> 16
        hi = (hi & 0xFFFF) + locarry
        lo = (lo & 0xFFFF) + hicarry
    return (hi << 16) | lo


def extract_d(raw, dpos: int, naxis1: int, naxis2: int, off: int) -> array.array:
    """Return one scalar 1D column as array('d') in native byte order."""
    if dpos + naxis1 * naxis2 > len(raw):
        raise FitsError("EVENTS table truncated")
    table = memoryview(raw)[dpos:dpos + naxis1 * naxis2]
    be = b"".join(bytes(table[i * naxis1 + off:i * naxis1 + off + 8]) for i in range(naxis2))
    vals = array.array("d")
    vals.frombytes(be)
    if sys.byteorder == "little":
        vals.byteswap()  # FITS stores big-endian
    return vals
