"""Minimal pure-stdlib FITS helpers for Swift XRT PC unfiltered event files.

Used by discover.py, check_payload.py and build.py (verify.sh carries its own
independent reader).  Only what the recipe needs: 2880-byte header blocks,
BINTABLE column geometry from TFORMn (incl. nX bit columns and repeat-count
arrays such as 9I), the EVENTS HDU located by EXTNAME, the HISTORY parameter
list of the last xrtpcgrade run (the grade setting actually applied), and
the FITS DATASUM (32-bit ones-complement sum of the data unit).
"""
from __future__ import annotations

import re
import sys
import array

BLOCK = 2880
TFORM_WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8,
               "C": 8, "M": 16, "P": 8, "Q": 16}
TFORM_RE = re.compile(r"(\d*)([LXBIJKAEDCMPQ])(\(\d+\))?")

# Regime pins shared by discovery, download validation and build.
PROCVER = "3.17.04"
MIN_EVENTS = 1000
TIMEDEL = 2.5073
GRADE_MIN, GRADE_MAX = 0, 32
# Parameters of the LAST xrtpcgrade run recorded in the EVENTS HISTORY (the
# run that wrote the GRADE column of the unfiltered file).
XRTPCGRADE_PINS = {"gradefile": "CALDB", "thrfile": "CALDB", "split": "40", "ascagrade": "no"}
# The single EVENTS table layout accepted (TTYPE:TFORM in column order).
LAYOUT = ("TIME:1D,CCDFrame:1J,X:1I,Y:1I,RAWX:1I,RAWY:1I,DETX:1I,DETY:1I,PHAS:9I,Amp:1B,"
          "PHA:1J,PI:1J,GRADE:1I,PixsAbove:1I,STATUS:16X,PHASO:9I")
NAXIS1 = 75


class FitsError(ValueError):
    pass


def _value(card: str) -> str:
    v = card[10:].strip()
    if v.startswith("'"):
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

    cards maps keyword -> first value; cards['__HISTORY__'] holds the list of
    HISTORY card texts in order.  Raises FitsError('truncated') when buf ends
    before the END card.
    """
    cards: dict = {"__HISTORY__": []}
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
            if key == "HISTORY":
                cards["__HISTORY__"].append(card[8:].strip())
            elif card[8:10] == "= " and key not in cards:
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

    Returns (primary_cards, events_cards, events_data_offset).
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


def grade_column(ev: dict):
    """Validate the EVENTS table geometry; return (grade_offset, naxis1, naxis2).

    The GRADE offset is computed from the TFORMn/TTYPEn list (never assumed).
    """
    if ev.get("XTENSION") != "BINTABLE":
        raise FitsError(f"EVENTS XTENSION={ev.get('XTENSION')!r}")
    if ev.get("NAXIS") != "2" or ev.get("BITPIX") != "8":
        raise FitsError("EVENTS is not a 2-D 8-bit binary table")
    if ev.get("PCOUNT", "0") != "0" or ev.get("GCOUNT", "1") != "1":
        raise FitsError("EVENTS has a heap or GCOUNT != 1")
    cols = columns(ev)
    names = [c[0] for c in cols]
    if names.count("GRADE") != 1:
        raise FitsError("EVENTS has no unique GRADE column")
    idx = names.index("GRADE") + 1
    _, tform, off, nb = cols[idx - 1]
    if tform != "1I" or nb != 2:
        raise FitsError(f"GRADE is not scalar 1I (TFORM={tform!r})")
    for k in ("TZERO", "TSCAL", "TNULL"):
        if f"{k}{idx}" in ev:
            raise FitsError(f"GRADE carries {k}{idx}")
    if (ev.get(f"TLMIN{idx}"), ev.get(f"TLMAX{idx}")) != (str(GRADE_MIN), str(GRADE_MAX)):
        raise FitsError(f"GRADE TLMIN/TLMAX {ev.get(f'TLMIN{idx}')}/{ev.get(f'TLMAX{idx}')} != 0/32")
    return off, int(ev["NAXIS1"]), int(ev["NAXIS2"])


def layout(ev: dict) -> str:
    """Compact TTYPE:TFORM signature of the EVENTS table (pinned per file)."""
    return ",".join(f"{n}:{t}" for n, t, _, _ in columns(ev))


def last_param_list(history: list[str], task: str) -> dict:
    """Parameters of the last 'START PARAMETER list for <task>_x.y' block."""
    blocks, cur = [], None
    for h in history:
        if h.startswith(f"START PARAMETER list for {task}_"):
            cur = {}
            blocks.append(cur)
        elif h.startswith("END PARAMETER list"):
            cur = None
        elif cur is not None:
            m = re.match(r"P\d+\s+(\w+)\s*=\s*(.*)$", h)
            if m:
                cur[m.group(1)] = m.group(2).strip()
    return blocks[-1] if blocks else {}


def regime_problems(prim: dict, ev: dict, obsid: str) -> list[str]:
    """Header-level regime checks shared by discovery, download and build."""
    want = {
        "TELESCOP": "SWIFT", "INSTRUME": "XRT", "DATAMODE": "PHOTON",
        "OBS_MODE": "POINTING", "OBS_ID": obsid, "PROCVER": PROCVER,
        "HDUCLAS1": "EVENTS", "DSTYP1": "GRADE", "DSVAL1": "0:32",
        "WHALFWD": "300", "WHALFHT": "300", "TIMESYS": "TT", "XRTPHA": "T",
    }
    bad = []
    for k, v in want.items():
        if ev.get(k, "").strip() != v:
            bad.append(f"{k}={ev.get(k)!r}!={v!r}")
    if "DSTYP2" in ev:
        bad.append("extra data-subspace keyword DSTYP2 (screened file?)")
    if prim.get("PROCVER", "").strip() != PROCVER:
        bad.append(f"primary PROCVER={prim.get('PROCVER')!r}")
    try:
        lay = layout(ev)
    except (FitsError, KeyError) as exc:
        lay = f"error:{exc}"
    if lay != LAYOUT:
        bad.append(f"layout={lay!r}")
    if ev.get("NAXIS1") != str(NAXIS1):
        bad.append(f"NAXIS1={ev.get('NAXIS1')!r}")
    params = last_param_list(ev.get("__HISTORY__", []), "xrtpcgrade")
    for k, v in XRTPCGRADE_PINS.items():
        if params.get(k) != v:
            bad.append(f"xrtpcgrade {k}={params.get(k)!r}!={v!r}")
    try:
        if abs(float(ev["TIMEDEL"]) - TIMEDEL) > 1e-6:
            bad.append(f"TIMEDEL={ev['TIMEDEL']}")
    except (KeyError, ValueError):
        bad.append("TIMEDEL missing")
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
    hi = sum(words[0::2])
    lo = sum(words[1::2])
    while (hi >> 16) or (lo >> 16):
        hicarry, locarry = hi >> 16, lo >> 16
        hi = (hi & 0xFFFF) + locarry
        lo = (lo & 0xFFFF) + hicarry
    return (hi << 16) | lo


def extract_grade(raw, dpos: int, naxis1: int, naxis2: int, goff: int) -> bytes:
    """Return GRADE of every row, in table order, as uint8 bytes.

    Reads each big-endian int16 and raises FitsError on any value outside
    [0, 32] (never clips).
    """
    if dpos + naxis1 * naxis2 > len(raw):
        raise FitsError("EVENTS table truncated")
    table = memoryview(raw)[dpos:dpos + naxis1 * naxis2]
    hi = bytes(table[goff::naxis1])
    lo = bytes(table[goff + 1::naxis1])
    if len(hi) != naxis2 or len(lo) != naxis2:
        raise FitsError("GRADE slice length mismatch")
    # Big-endian int16 v = hi*256 + lo (signed); valid iff hi == 0 and lo <= 32.
    if hi.count(0) != naxis2:
        bad = next(i for i, b in enumerate(hi) if b)
        v = int.from_bytes(bytes((hi[bad], lo[bad])), "big", signed=True)
        raise FitsError(f"GRADE out of range at row {bad}: {v}")
    if max(lo) > GRADE_MAX:
        bad = next(i for i, b in enumerate(lo) if b > GRADE_MAX)
        raise FitsError(f"GRADE out of range at row {bad}: {lo[bad]}")
    return lo
