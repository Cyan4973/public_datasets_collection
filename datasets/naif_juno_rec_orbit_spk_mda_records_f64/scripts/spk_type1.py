#!/usr/bin/env python3
"""Pure-stdlib NAIF DAF/SPK reader for SPK data type 1 (modified difference arrays).

DAF layout (NAIF "DAF Required Reading"): 1024-byte records. Record 1 is the
file record: LOCIDW "DAF/SPK " (bytes 0-7), ND and NI (int32, bytes 8-15),
LOCIFN (16-75), FWARD, BWARD, FREE (int32, 76-87), LOCFMT "BIG-IEEE" or
"LTL-IEEE" (88-95), and the FTP validation string at byte 699. Summary
records form a doubly linked list starting at FWARD and ending at BWARD:
words NEXT, PREV, NSUM (stored as doubles) followed by NSUM summaries of
ND doubles + NI int32 (packed into (NI+1)//2 doubles). For SPK, ND=2
(ET begin, ET end in TDB seconds past J2000) and NI=6 (target, center,
frame, data type, begin word address, end word address; addresses are
1-based 8-byte words).

SPK type 1 segment (SPICE spke01.f / spkr01.f): N records of 71 doubles,
then N record epochs (strictly increasing), then floor(N/100) directory
epochs (every 100th epoch), then N itself. Each 71-word record is a JPL
DPODP "modified difference array":
    word 1       TL      reference epoch (TDB s past J2000)
    words 2-16   G(15)   step-size function vector (unused tail = -1.0, or 0.0 in every record of the first seven files)
    words 17-22  REFPOS/REFVEL interleaved: x, vx, y, vy, z, vz (km, km/s)
    words 23-67  DT(15,3) modified divided-difference table, Fortran
                 column-major: 15 for x, then 15 for y, then 15 for z
    word 68      KQMAX1  maximum integration order plus 1
    words 69-71  KQ(3)   integration order per component
"""
from __future__ import annotations

from array import array
import math
import struct
import sys

RECORD_BYTES = 1024
WORDS_PER_RECORD = 128
MDA_WORDS = 71
FTPSTR = b"FTPSTR:\r:\n:\r\n:\r\x00:\x81:\x10\xce:ENDFTP"
# Floor for |REFPOS| (km from the Jupiter barycenter): Jupiter polar radius
# 66,854 km minus ~850 km margin for the barycenter-to-center offset (moons).
# The equatorial radius (71,492 km) is too strict: Juno's late-mission
# perijoves are at high northern latitude over the oblate planet.
JUPITER_MIN_RADIUS_KM = 66000.0


class SPKError(ValueError):
    pass


def parse_file_record(rec: bytes) -> dict:
    if len(rec) != RECORD_BYTES:
        raise SPKError(f"file record has {len(rec)} bytes, expected 1024")
    if rec[0:8] != b"DAF/SPK ":
        raise SPKError(f"not a DAF/SPK file: LOCIDW={rec[0:8]!r}")
    fmt = rec[88:96]
    if fmt == b"BIG-IEEE":
        endian = ">"
    elif fmt == b"LTL-IEEE":
        endian = "<"
    else:
        raise SPKError(f"unsupported binary format {fmt!r}")
    nd, ni = struct.unpack(endian + "2i", rec[8:16])
    fward, bward, free = struct.unpack(endian + "3i", rec[76:88])
    if (nd, ni) != (2, 6):
        raise SPKError(f"SPK must have ND=2, NI=6; got {nd}, {ni}")
    if rec.find(FTPSTR) != 699:
        raise SPKError("FTP validation string missing or displaced (transfer corruption)")
    if not (2 <= fward <= bward) or free <= (bward * WORDS_PER_RECORD):
        raise SPKError(f"implausible FWARD/BWARD/FREE {fward}/{bward}/{free}")
    return {
        "endian": endian,
        "format": fmt.decode("ascii"),
        "nd": nd,
        "ni": ni,
        "ifname": rec[16:76].decode("ascii", "replace").rstrip(),
        "fward": fward,
        "bward": bward,
        "free": free,
    }


def parse_summary_record(rec: bytes, endian: str) -> tuple[int, int, list[dict]]:
    if len(rec) != RECORD_BYTES:
        raise SPKError(f"summary record has {len(rec)} bytes")
    nxt, prv, nsum = struct.unpack(endian + "3d", rec[:24])
    for v in (nxt, prv, nsum):
        if v != int(v) or v < 0:
            raise SPKError(f"non-integral summary control word {v}")
    nsum = int(nsum)
    if nsum > 25:  # (128 - 3) // (ND + (NI + 1) // 2) = 125 // 5
        raise SPKError(f"NSUM {nsum} exceeds 25")
    out = []
    for k in range(nsum):
        off = 24 + 40 * k
        et0, et1 = struct.unpack(endian + "2d", rec[off : off + 16])
        target, center, frame, dtype, begin, end = struct.unpack(endian + "6i", rec[off + 16 : off + 40])
        out.append({
            "slot": k,
            "et_begin": et0,
            "et_end": et1,
            "target": target,
            "center": center,
            "frame": frame,
            "type": dtype,
            "begin": begin,
            "end": end,
        })
    return int(nxt), int(prv), out


def walk_summaries(fr: dict, get_record) -> list[dict]:
    """Follow the summary chain FWARD -> NEXT ... -> 0, checking PREV links and BWARD.

    get_record(n) returns the 1024 bytes of 1-based record n.
    Returns every summary in file order, each tagged with its record number
    and a file-wide ordinal.
    """
    endian = fr["endian"]
    rec_no, prev_expected = fr["fward"], 0
    seen: set[int] = set()
    summaries: list[dict] = []
    last = 0
    while rec_no:
        if rec_no in seen:
            raise SPKError(f"summary chain loops at record {rec_no}")
        if rec_no < 2 or (rec_no - 1) * WORDS_PER_RECORD >= fr["free"]:
            raise SPKError(f"summary record {rec_no} outside the file")
        seen.add(rec_no)
        nxt, prv, items = parse_summary_record(get_record(rec_no), endian)
        if prv != prev_expected:
            raise SPKError(f"summary record {rec_no}: PREV={prv}, expected {prev_expected}")
        for item in items:
            item["summary_record"] = rec_no
            item["ordinal"] = len(summaries)
            if not (1 <= item["begin"] <= item["end"] < fr["free"]):
                raise SPKError(f"summary {item['ordinal']}: bad word range {item['begin']}..{item['end']}")
            if not (math.isfinite(item["et_begin"]) and math.isfinite(item["et_end"]) and item["et_begin"] < item["et_end"]):
                raise SPKError(f"summary {item['ordinal']}: bad ET coverage")
            summaries.append(item)
        last, prev_expected, rec_no = rec_no, rec_no, nxt
    if last != fr["bward"]:
        raise SPKError(f"summary chain ends at record {last}, BWARD={fr['bward']}")
    return summaries


def type1_record_count(nwords: int) -> int:
    """Solve 72*N + N//100 + 1 == nwords for N (SPK type-1 segment length)."""
    guess = max(1, int((nwords - 1) / 72.01))
    for n in range(max(1, guess - 3), guess + 4):
        if 72 * n + n // 100 + 1 == nwords:
            return n
    raise SPKError(f"{nwords} words is not a valid SPK type-1 segment length")


def split_type1(raw: bytes, endian: str, et_begin: float, et_end: float, label: str = "segment") -> dict:
    """Validate one SPK type-1 segment array and return its MDA block as little-endian bytes."""
    if len(raw) % 8:
        raise SPKError(f"{label}: byte length {len(raw)} not a multiple of 8")
    nwords = len(raw) // 8
    n = type1_record_count(nwords)
    words = array("d", raw)
    if endian == ">" and sys.byteorder == "little" or endian == "<" and sys.byteorder == "big":
        words.byteswap()
    if words[-1] != float(n):
        raise SPKError(f"{label}: trailer N={words[-1]} disagrees with length-derived N={n}")
    for i, v in enumerate(words):
        if not math.isfinite(v):
            raise SPKError(f"{label}: non-finite word at offset {i}")
    epochs = words[MDA_WORDS * n : 72 * n]
    for i in range(1, n):
        if not epochs[i] > epochs[i - 1]:
            raise SPKError(f"{label}: epochs not strictly increasing at {i}")
    if not (epochs[-1] >= et_end and epochs[0] <= et_end):
        raise SPKError(f"{label}: epochs {epochs[0]}..{epochs[-1]} do not cover descriptor end {et_end}")
    directory = words[72 * n : 72 * n + n // 100]
    for j, v in enumerate(directory):
        if v != epochs[100 * (j + 1) - 1]:
            raise SPKError(f"{label}: epoch directory entry {j} mismatch")
    tl_eq_epoch = g_pad_ok = dt_tail_ok = 0
    max_order = 0
    for i in range(n):
        r = words[MDA_WORDS * i : MDA_WORDS * (i + 1)]
        kqmax1 = r[67]
        kq = r[68:71]
        if kqmax1 != int(kqmax1) or not (2 <= kqmax1 <= 16):
            raise SPKError(f"{label}: record {i} KQMAX1={kqmax1} invalid")
        for q in kq:
            if q != int(q) or not (1 <= q <= kqmax1 - 1):
                raise SPKError(f"{label}: record {i} KQ={tuple(kq)} invalid for KQMAX1={kqmax1}")
        radius = math.sqrt(r[16] ** 2 + r[18] ** 2 + r[20] ** 2)
        if radius <= JUPITER_MIN_RADIUS_KM:
            raise SPKError(f"{label}: record {i} reference position {radius} km is inside Jupiter")
        max_order = max(max_order, int(kqmax1))
        if r[0] == epochs[i]:
            tl_eq_epoch += 1
        nvalid = int(kqmax1) - 1
        g = r[1:16]
        if all(x > 0 for x in g[:nvalid]) and all(x == -1.0 for x in g[nvalid:]):
            g_pad_ok += 1
        dt = r[22:67]
        if all(all(x == 0.0 for x in dt[15 * c + int(kq[c]) + 1 : 15 * c + 15]) for c in range(3)):
            dt_tail_ok += 1
    mda = words[: MDA_WORDS * n]
    if sys.byteorder == "big":
        mda.byteswap()
    return {
        "n": n,
        "mda_le": mda.tobytes(),
        "epoch_first": epochs[0],
        "epoch_last": epochs[-1],
        "tl_equals_epoch": tl_eq_epoch,
        "g_padding_consistent": g_pad_ok,
        "dt_tail_zero_consistent": dt_tail_ok,
        "max_kqmax1": max_order,
    }
