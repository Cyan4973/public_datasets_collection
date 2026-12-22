#!/usr/bin/env python3
"""Pure-stdlib reader for raw PIONIER PICNIC-era FRINGE,OBJECT FITS files (decompressed).

Layout enforced (the recipe's single regime):
  primary HDU  NAXIS 0, INSTRUME PIONIER, DPR CATG/TYPE SCIENCE / FRINGE,OBJECT,
               DET READOUT MODE FOWLER, NSAMPPIX 4, INS OPTI3 NAME SMALL, DET NDIT 100,
               DET SCAN NREADS 512, DET SAT F
  extensions   BINTABLEs; one of them EXTNAME IMAGING_DATA with NAXIS1 658, NAXIS2 51200,
               TFIELDS 30, columns FRAMECNT J, TIME D, EXPTIME E, STEPPING_PHASE I, OPD 4D,
               LOCALOPD 4D, DATA1..DATA24 12I with TDIM (1,3,4), no TZERO/TSCAL on any DATAn
               column. Other extensions (IMAGING_DETECTOR, ...) are parsed and skipped.

DATAn cell = 12 big-endian int16: TDIM (1,3,4) -> FITS order, first axis fastest:
  value index = 3*s + p  (p = spectral pixel 0..2, s = Fowler sample 0..3).
The emitted stream of one output is the central spectral pixel p = 1 for every row, the 4
Fowler samples of a row in read order: [row0 s0..s3, row1 s0..s3, ...]. A sample file is
DATA1 stream, then DATA2, ..., DATA24 (output-major).

CLI:
  check-prefix FILE   partial decompressed FITS (header probe): regime facts + prefix stats
  check-stream        full decompressed FITS on stdin: full layout check + stats
"""
from __future__ import annotations

import hashlib
import re
import sys
from array import array

BLOCK = 2880
N_OUT = 24
N_ROWS = 51200
ROW_BYTES = 658
ROW_SHORTS = ROW_BYTES // 2  # 329
DATA_OFFSET_BYTES = 82  # J + D + E + I + 4D + 4D
CENTRAL = 1
NSAMP = 4

PRIMARY_EXPECT = {
    "SIMPLE": True,
    "NAXIS": 0,
    "INSTRUME": "PIONIER",
    "ESO DPR CATG": "SCIENCE",
    "ESO DPR TYPE": "FRINGE,OBJECT",
    "ESO DPR TECH": "INTERFEROMETRY",
    "ESO DET READOUT MODE": "FOWLER",
    "ESO DET READOUT NSAMPPIX": 4,
    "ESO INS OPTI3 NAME": "SMALL",
    "ESO DET NDIT": 100,
    "ESO DET SCAN NREADS": 512,
    "ESO DET SAT": False,
}

LEAD_COLUMNS = [("FRAMECNT", "J"), ("TIME", "D"), ("EXPTIME", "E"), ("STEPPING_PHASE", "I"),
                ("OPD", "4D"), ("LOCALOPD", "4D")]
TFORM_BYTES = {"L": 1, "X": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}


class RegimeError(ValueError):
    pass


def parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1 : end + 2] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip()
    raw = raw.split("/", 1)[0].strip()
    if raw == "T":
        return True
    if raw == "F":
        return False
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def parse_card(card: str):
    if card.startswith("HIERARCH "):
        if "=" not in card:
            return None, None
        key, val = card[9:].split("=", 1)
        return key.strip(), parse_value(val)
    if card[8:10] == "= ":
        return card[:8].strip(), parse_value(card[10:])
    return None, None


def read_header(buf: bytes, pos: int) -> tuple[dict, int, bytes]:
    """Return (cards, new_pos, raw header bytes) for the header starting at pos."""
    cards: dict = {}
    start = pos
    while True:
        blk = buf[pos : pos + BLOCK]
        if len(blk) < BLOCK:
            raise RegimeError(f"truncated header at byte {pos}")
        pos += BLOCK
        for i in range(36):
            text = blk[i * 80 : (i + 1) * 80].decode("ascii", "replace")
            if text.startswith("END") and text[3:].strip() == "":
                return cards, pos, buf[start:pos]
            key, val = parse_card(text)
            if key is not None and key not in cards:
                cards[key] = val


def check_primary(cards: dict) -> dict:
    for key, want in PRIMARY_EXPECT.items():
        got = cards.get(key)
        if isinstance(want, bool):
            ok = got is want
        else:
            ok = got == want
        if not ok:
            raise RegimeError(f"primary {key}={got!r}, expected {want!r}")
    return {
        "date_obs": str(cards.get("DATE-OBS", "")),
        "object": str(cards.get("OBJECT", "")).replace(" ", "_"),
        "prog_id": str(cards.get("ESO OBS PROG ID", "")),
        "dit": str(cards.get("ESO DET DIT", "")),
    }


def tform_bytes(tform: str) -> int:
    m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])(.*)", tform.strip())
    if not m:
        raise RegimeError(f"unsupported TFORM {tform!r}")
    rep = int(m.group(1) or 1)
    if m.group(2) == "X":
        return (rep + 7) // 8
    if m.group(2) in "PQ":
        raise RegimeError("variable-length columns are not expected")
    return rep * TFORM_BYTES[m.group(2)]


def check_imaging(cards: dict) -> None:
    expect = {"XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": ROW_BYTES, "NAXIS2": N_ROWS,
              "PCOUNT": 0, "GCOUNT": 1, "TFIELDS": 6 + N_OUT}
    for key, want in expect.items():
        if cards.get(key) != want:
            raise RegimeError(f"IMAGING_DATA {key}={cards.get(key)!r}, expected {want!r}")
    offset = 0
    for i, (name, form) in enumerate(LEAD_COLUMNS, start=1):
        if cards.get(f"TTYPE{i}") != name or cards.get(f"TFORM{i}") != form:
            raise RegimeError(f"IMAGING_DATA column {i}: {cards.get(f'TTYPE{i}')!r} {cards.get(f'TFORM{i}')!r}")
        offset += tform_bytes(form)
    if offset != DATA_OFFSET_BYTES:
        raise RegimeError("lead column width mismatch")
    for n in range(1, N_OUT + 1):
        i = 6 + n
        if cards.get(f"TTYPE{i}") != f"DATA{n}" or cards.get(f"TFORM{i}") != "12I":
            raise RegimeError(f"IMAGING_DATA column {i}: {cards.get(f'TTYPE{i}')!r} {cards.get(f'TFORM{i}')!r}")
        if str(cards.get(f"TDIM{i}", "")).replace(" ", "") != "(1,3,4)":
            raise RegimeError(f"DATA{n} TDIM {cards.get(f'TDIM{i}')!r}")
        for scale in ("TZERO", "TSCAL", "TNULL"):
            if f"{scale}{i}" in cards:
                raise RegimeError(f"DATA{n} carries {scale}")
        offset += 24
    if offset != ROW_BYTES:
        raise RegimeError("row width mismatch")


def hdu_data_bytes(cards: dict) -> int:
    naxis = int(cards.get("NAXIS", 0))
    if naxis == 0:
        return 0
    size = abs(int(cards.get("BITPIX", 8))) // 8
    for k in range(1, naxis + 1):
        size *= int(cards[f"NAXIS{k}"])
    return size + int(cards.get("PCOUNT", 0))


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def walk(buf: bytes, partial: bool = False) -> dict:
    """Walk the HDUs. Returns facts incl. 'imaging_pos' (byte offset of the IMAGING_DATA rows)."""
    prim, pos, raw = read_header(buf, 0)
    facts = check_primary(prim)
    facts["primary_header_bytes"] = len(raw)
    facts["primary_header_sha256"] = hashlib.sha256(raw).hexdigest()
    pos += padded(hdu_data_bytes(prim))
    names = []
    imaging_pos = None
    while pos < len(buf):
        cards, dpos, _ = read_header(buf, pos)
        if cards.get("XTENSION") not in ("BINTABLE", "IMAGE", "TABLE"):
            raise RegimeError(f"unexpected HDU at byte {pos}: XTENSION={cards.get('XTENSION')!r}")
        name = str(cards.get("EXTNAME", ""))
        names.append(name)
        if name == "IMAGING_DATA":
            if imaging_pos is not None:
                raise RegimeError("two IMAGING_DATA extensions")
            check_imaging(cards)
            imaging_pos = dpos
            if partial:
                break
        end = dpos + hdu_data_bytes(cards)
        pend = dpos + padded(hdu_data_bytes(cards))
        if not partial:
            if end > len(buf):
                raise RegimeError(f"HDU {name!r} truncated")
            if pend > len(buf) or buf[end:pend].strip(b"\x00"):
                raise RegimeError(f"HDU {name!r} data padding missing or non-zero")
        pos = pend
    if imaging_pos is None:
        raise RegimeError("no IMAGING_DATA extension")
    if not partial and pos != len(buf):
        raise RegimeError("trailing bytes after the last HDU")
    facts["hdus"] = ",".join(names)
    facts["imaging_pos"] = imaging_pos
    return facts


def central_streams(buf: bytes, imaging_pos: int, nrows: int = N_ROWS) -> list[array]:
    """Return 24 native-order int16 arrays (one per output), each nrows*4 values long."""
    table = array("h")
    table.frombytes(buf[imaging_pos : imaging_pos + nrows * ROW_BYTES])
    if sys.byteorder == "little":
        table.byteswap()
    out = []
    for n in range(N_OUT):
        stream = array("h", bytes(2 * NSAMP * nrows))
        for s in range(NSAMP):
            col = DATA_OFFSET_BYTES // 2 + 12 * n + 3 * s + CENTRAL
            stream[s::NSAMP] = table[col::ROW_SHORTS]
        out.append(stream)
    return out


SCAN_ROWS = 512


def scan_ramp(stream: array) -> int:
    """Median over complete 512-row OPD scans of (read 0 of the last row - read 0 of the first row).

    The detector is reset once per scan and integrates through it, so a pixel receiving flux
    ramps up by hundreds to tens of thousands of codes per scan; a dark pixel stays flat.
    """
    nscan = len(stream) // (NSAMP * SCAN_ROWS)
    ramps = sorted(stream[(k * SCAN_ROWS + SCAN_ROWS - 1) * NSAMP] - stream[k * SCAN_ROWS * NSAMP] for k in range(nscan))
    return ramps[len(ramps) // 2]


def stream_stats(streams: list[array]) -> dict:
    lo = min(min(s) for s in streams)
    hi = max(max(s) for s in streams)
    rails = sum(s.count(-32768) + s.count(32767) for s in streams)
    ramps = [scan_ramp(s) for s in streams]
    floors = [min(s) for s in streams]
    return {"min": lo, "max": hi, "rails": rails,
            "floor_min": min(floors), "floor_max": max(floors),
            "ramp_min": min(ramps), "ramp_median": sorted(ramps)[len(ramps) // 2], "ramp_max": max(ramps)}


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "check-prefix":
        buf = open(sys.argv[2], "rb").read()
        facts = walk(buf, partial=True)
        nrows = min(N_ROWS, (len(buf) - facts["imaging_pos"]) // ROW_BYTES)
        if nrows < 64:
            raise RegimeError(f"prefix holds only {nrows} IMAGING_DATA rows")
        facts["prefix_rows"] = nrows
        facts.update({f"prefix_{k}": v for k, v in stream_stats(central_streams(buf, facts["imaging_pos"], nrows)).items()})
        print("\t".join(f"{k}={v}" for k, v in facts.items()))
        return 0
    if len(sys.argv) == 2 and sys.argv[1] == "check-stream":
        buf = sys.stdin.buffer.read()
        facts = walk(buf)
        facts.update(stream_stats(central_streams(buf, facts["imaging_pos"])))
        facts["fits_bytes"] = len(buf)
        facts["fits_sha256"] = hashlib.sha256(buf).hexdigest()
        print(" ".join(f"{k}={v}" for k, v in facts.items()) + " ")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RegimeError as exc:
        print(f"REGIME_FAIL {exc}")
        raise SystemExit(3)
