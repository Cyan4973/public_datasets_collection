"""Minimal pure-stdlib FITS helpers for Swift BAT survey DPH files.

Used by discover.py, check_payload.py and build.py (verify.sh carries its own
independent reader).  Only what the recipe needs: 2880-byte header blocks,
BINTABLE column geometry from TFORMn (incl. rAw string columns), the BAT_DPH
HDU located by EXTNAME, the FITS DATASUM, and the per-row DPH_COUNTS decode.

DPH_COUNTS is TFORM '3958240I' with TDIM (80,286,173): FITS TDIM lists the
fastest axis first, so in storage order the energy channel (80) varies
fastest, then DETX (286), then DETY (173).  Each value is a big-endian int16
holding an onboard 8-bit histogram counter (0..255; TNULL -32768).
"""
from __future__ import annotations

import array
import re
import sys

BLOCK = 2880
TFORM_WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8,
               "C": 8, "M": 16}
TFORM_RE = re.compile(r"(\d*)([LXBIJKAEDCM])(\d*)")

# Regime pins shared by discovery, download validation, build (verify has its own copy).
NCHAN, NDETX, NDETY = 80, 286, 173
NVAL = NCHAN * NDETX * NDETY            # 3,958,240 int16 per row
KEEP_CHANNELS = range(1, 79)            # drop 0 (underflow) and 79 (overflow), which wrap mod 256
NKEEP = len(KEEP_CHANNELS)              # 78
OUT_VALUES = NKEEP * NDETX * NDETY      # 3,859,284 uint8 per row
NAXIS1 = 7916758
LAYOUT = ("TIME:1D,EXPOSURE:1D,DPH_COUNTS:3958240I,DATA_FLAGS:1I,GAIN_INDEX:1J,"
          "OFFSET_INDEX:1J,LDPNAME:240A15,BLOCK_MAP:1I,NUM_DETS:1J,APID:1I,LDP:1J")
MAX_ROWS = 8
# A row is dropped (not clipped) when any kept in-band value reaches this
# level: an onboard 8-bit bin that wrapped must have passed 255, so a row
# whose in-band population comes this close to the ceiling cannot be
# certified wrap-free.  Rows below it have a clean, sparse upper tail.
WRAP_GUARD = 250
# Snapshots shorter than this are truncated fragments (e.g. a slew or SAA
# entry cutting the snapshot after a few seconds): nearly all-zero planes that
# are not a representative survey histogram.  Dropped, not merged.
MIN_EXPOSURE_S = 20.0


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

    Raises FitsError('truncated') when buf ends before the END card.
    """
    cards: dict = {}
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
        if m is None or (m.group(3) and m.group(2) != "A"):
            raise FitsError(f"unsupported TFORM{i}={tform!r}")
        rep = int(m.group(1) or 1)
        nb = -(-rep // 8) if m.group(2) == "X" else rep * TFORM_WIDTH[m.group(2)]
        out.append((cards.get(f"TTYPE{i}", "").strip(), tform, off, nb))
        off += nb
    if off != int(cards["NAXIS1"]):
        raise FitsError(f"TFORM widths sum to {off}, NAXIS1={cards['NAXIS1']}")
    return out


def layout(cards: dict) -> str:
    return ",".join(f"{n}:{t}" for n, t, _, _ in columns(cards))


def find_hdu(buf, extname: str = "BAT_DPH"):
    """Walk HDUs from offset 0 until EXTNAME matches.

    Returns (primary_cards, ext_cards, ext_data_offset).
    """
    prim, pos = read_header(buf, 0)
    if prim.get("SIMPLE") != "T":
        raise FitsError("not a FITS file (SIMPLE != T)")
    pos += padded(data_size(prim))
    for _ in range(16):
        if bytes(buf[pos:pos + 8]) != b"XTENSION":
            if len(buf) < pos + 8:
                raise FitsError("truncated")
            raise FitsError(f"{extname} extension not found")
        cards, dpos = read_header(buf, pos)
        if cards.get("EXTNAME") == extname:
            return prim, cards, dpos
        pos = dpos + padded(data_size(cards))
    raise FitsError(f"{extname} extension not found within 16 HDUs")


def column_offsets(cards: dict) -> dict:
    return {n: (off, nb) for n, _, off, nb in columns(cards)}


def regime_problems(prim: dict, dph: dict, obsid: str) -> list[str]:
    """Header-level regime checks shared by discovery, download and build."""
    want = {
        "XTENSION": "BINTABLE", "BITPIX": "8", "NAXIS": "2", "NAXIS1": str(NAXIS1),
        "PCOUNT": "0", "GCOUNT": "1", "TFIELDS": "11",
        "TELESCOP": "SWIFT", "INSTRUME": "BAT", "DATAMODE": "Survey_80",
        "LDPEBINS": "80", "OBS_ID": obsid, "OBS_MODE": "POINTING",
        "TTYPE3": "DPH_COUNTS", "TFORM3": "3958240I", "TDIM3": "(80,286,173)",
        "TNULL3": "-32768", "1CTYP3": "CHANNEL", "2CTYP3": "DETX", "3CTYP3": "DETY",
    }
    bad = []
    for k, v in want.items():
        if dph.get(k, "").strip() != v:
            bad.append(f"{k}={dph.get(k)!r}!={v!r}")
    for k in ("TZERO3", "TSCAL3"):
        if k in dph:
            bad.append(f"DPH_COUNTS carries {k}")
    if prim.get("TELESCOP", "").strip() != "SWIFT" or prim.get("INSTRUME", "").strip() != "BAT":
        bad.append("primary TELESCOP/INSTRUME not SWIFT/BAT")
    try:
        lay = layout(dph)
    except (FitsError, KeyError, ValueError) as exc:
        lay = f"error:{exc}"
    if lay != LAYOUT:
        bad.append(f"layout={lay!r}")
    try:
        n2 = int(dph.get("NAXIS2", "0"))
    except ValueError:
        n2 = 0
    if not 1 <= n2 <= MAX_ROWS:
        bad.append(f"NAXIS2={dph.get('NAXIS2')!r} outside 1..{MAX_ROWS}")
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


def check_datasum(raw, cards: dict, dpos: int) -> None:
    n = data_size(cards)
    unit = bytes(raw[dpos:dpos + padded(n)])
    if len(unit) < n:
        raise FitsError("data unit truncated")
    unit += b"\0" * (padded(n) - len(unit))   # trailing pad is zeros by standard
    want = cards.get("DATASUM", "").strip()
    if not want.isdigit():
        raise FitsError("BAT_DPH has no numeric DATASUM")
    got = datasum(unit)
    if got != int(want):
        raise FitsError(f"BAT_DPH DATASUM mismatch: header {want}, computed {got}")


def decode_row(row: bytes) -> dict:
    """Decode one BAT_DPH row (NAXIS1 bytes) under the pinned layout.

    Returns dict with time, exposure, data_flags, gain_index, offset_index,
    num_dets, has_null and, when every value is in 0..255, the kept-channel
    uint8 payload 'kept' (channels 1..78, stored DETY, DETX, channel order)
    plus edge-channel and in-band statistics.  Raises FitsError on any value
    outside 0..255 that is not the TNULL sentinel.
    """
    import struct
    if len(row) != NAXIS1:
        raise FitsError("row length mismatch")
    t, e = struct.unpack_from(">dd", row, 0)
    counts = memoryview(row)[16:16 + 2 * NVAL]
    p = 16 + 2 * NVAL
    flags, gain, off = struct.unpack_from(">hii", row, p)
    num_dets, = struct.unpack_from(">i", row, p + 2 + 4 + 4 + 240 + 2)
    hi = bytes(counts[0::2])
    lo = bytes(counts[1::2])
    out = {"time": t, "exposure": e, "data_flags": flags, "gain_index": gain,
           "offset_index": off, "num_dets": num_dets, "has_null": False, "kept": None}
    nz = len(hi) - hi.count(0)
    if nz:
        # Any non-zero high byte is a value < 0 or > 255.  Only the declared
        # TNULL (-32768 = 0x8000) is tolerated (row then dropped as missing).
        nnull = 0
        for i in range(len(hi)):
            if hi[i]:
                if hi[i] == 0x80 and lo[i] == 0:
                    nnull += 1
                else:
                    v = int.from_bytes(bytes((hi[i], lo[i])), "big", signed=True)
                    raise FitsError(f"DPH_COUNTS value {v} outside 0..255 at index {i}")
        out["has_null"] = True
        out["null_count"] = nnull
        return out
    kept = bytearray(OUT_VALUES)
    for j, ch in enumerate(KEEP_CHANNELS):
        kept[j::NKEEP] = lo[ch::NCHAN]
    out["kept"] = bytes(kept)
    out["edge_max"] = [max(lo[0::NCHAN]), max(lo[NCHAN - 1::NCHAN])]
    out["inband_max"] = max(kept)
    return out


def row_decision(d: dict) -> str:
    """'keep' or the drop reason for a decoded row."""
    if d["has_null"]:
        return "null_values"
    if d["data_flags"] != 0:
        return f"data_flags_{d['data_flags']}"
    if not d["exposure"] > 0:
        return "nonpositive_exposure"
    if d["exposure"] < MIN_EXPOSURE_S:
        return f"short_exposure_lt_{MIN_EXPOSURE_S:g}s"
    if d["inband_max"] >= WRAP_GUARD:
        return f"inband_max_{d['inband_max']}_ge_{WRAP_GUARD}"
    return "keep"
