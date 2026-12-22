#!/usr/bin/env python3
"""Pure-stdlib reader for XRISM Resolve cleaned event files
(xa<obsid>rsl_p0px1000_cl.evt.gz: gzip'd FITS, primary HDU + BINTABLE EVENTS + GTI ...).

Used by download.sh (payload validation) and build.sh (extraction). verify.sh
uses its own independent walker (verify_cl.py).

Commands:
  check    <file.evt.gz> <obsid>   validate a complete downloaded file
  selftest                         synthetic FITS round trip
"""
from __future__ import annotations

import gzip
import re
import struct
import sys
import zlib

BLOCK = 2880
MIN_ROWS = 1000
MAX_ITYPE = 7  # 0:Hp 1:Mp 2:Ms 3:Lp 4:Ls 5:BL 6:EL 7:--
TYPE_SIZES = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8,
              "C": 8, "M": 16, "P": 8, "Q": 16}


class FitsError(ValueError):
    pass


def gunzip_full(raw: bytes) -> bytes:
    """Decompress a complete (possibly multi-member) gzip file; truncation is fatal."""
    out = []
    data = raw
    if data[:2] != b"\x1f\x8b":
        raise FitsError("not a gzip stream")
    while data:
        if data[:2] != b"\x1f\x8b":
            if data.strip(b"\x00"):
                raise FitsError("trailing non-gzip bytes")
            break
        d = zlib.decompressobj(31)
        try:
            out.append(d.decompress(data))
        except zlib.error as exc:
            raise FitsError(f"gzip decode error: {exc}") from exc
        if not d.eof:
            raise FitsError("truncated gzip stream")
        data = d.unused_data
    return b"".join(out)


def _value(card: str):
    s = card[10:].lstrip()
    if s.startswith("'"):
        m = re.match(r"'((?:[^']|'')*)'", s)
        if not m:
            raise FitsError(f"bad string card {card!r}")
        return m.group(1).replace("''", "'").rstrip()
    v = s.split("/", 1)[0].strip()
    if v in ("T", "F"):
        return v == "T"
    try:
        return int(v)
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


def read_header(buf: bytes, off: int) -> tuple[dict, int]:
    cards: dict = {}
    while True:
        if off + BLOCK > len(buf):
            raise FitsError("header truncated")
        blk = buf[off:off + BLOCK]
        off += BLOCK
        for j in range(0, BLOCK, 80):
            card = blk[j:j + 80].decode("ascii", errors="strict")
            key = card[:8].rstrip()
            if key == "END":
                return cards, off
            if card[8:10] == "= ":
                if key in cards:
                    raise FitsError(f"duplicate keyword {key}")
                cards[key] = _value(card)


def data_size(h: dict) -> int:
    naxis = int(h.get("NAXIS", 0))
    if naxis == 0:
        return 0
    n = abs(int(h["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        n *= int(h[f"NAXIS{i}"])
    return int(h.get("GCOUNT", 1)) * (n + int(h.get("PCOUNT", 0)))


def column_layout(h: dict) -> dict[str, dict]:
    """Byte offsets of every column, in TFORMn number order (not header card order)."""
    cols: dict[str, dict] = {}
    off = 0
    for i in range(1, int(h["TFIELDS"]) + 1):
        tform = str(h[f"TFORM{i}"]).strip()
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])(.*)", tform)
        if not m:
            raise FitsError(f"unsupported TFORM{i} {tform!r}")
        rep = int(m.group(1) or 1)
        t = m.group(2)
        nbytes = (rep + 7) // 8 if t == "X" else rep * TYPE_SIZES[t]
        name = str(h[f"TTYPE{i}"]).strip()
        if name in cols:
            raise FitsError(f"duplicate column {name}")
        cols[name] = {"offset": off, "type": t, "repeat": rep, "nbytes": nbytes, "index": i,
                      "tform": tform}
        off += nbytes
    if off != int(h["NAXIS1"]):
        raise FitsError(f"column widths sum to {off}, NAXIS1={h['NAXIS1']}")
    return cols


def open_events(buf: bytes, obsid: str | None = None) -> tuple[dict, dict, dict, int]:
    """Return (primary_header, events_header, itype_column, data_offset)."""
    if not buf.startswith(b"SIMPLE  =                    T"):
        raise FitsError("missing FITS 'SIMPLE  =  T' primary card")
    h0, off = read_header(buf, 0)
    if h0.get("TELESCOP") != "XRISM" or h0.get("INSTRUME") != "RESOLVE":
        raise FitsError(f"TELESCOP/INSTRUME {h0.get('TELESCOP')!r}/{h0.get('INSTRUME')!r}")
    if obsid is not None and str(h0.get("OBS_ID")) != obsid:
        raise FitsError(f"OBS_ID {h0.get('OBS_ID')!r} != {obsid}")
    off += (data_size(h0) + BLOCK - 1) // BLOCK * BLOCK
    events = []
    while off < len(buf):
        h, doff = read_header(buf, off)
        size = data_size(h)
        if doff + size > len(buf):
            raise FitsError(f"HDU {h.get('EXTNAME')!r} data truncated")
        if h.get("EXTNAME") == "EVENTS":
            events.append((h, doff))
        off = doff + (size + BLOCK - 1) // BLOCK * BLOCK
    if len(events) != 1:
        raise FitsError(f"{len(events)} EVENTS HDUs")
    h1, doff = events[0]
    if h1.get("XTENSION") != "BINTABLE" or int(h1.get("BITPIX", 0)) != 8 or int(h1.get("NAXIS", 0)) != 2:
        raise FitsError("EVENTS is not an 8-bit 2-axis BINTABLE")
    if h1.get("TELESCOP") != "XRISM" or h1.get("INSTRUME") != "RESOLVE":
        raise FitsError("EVENTS TELESCOP/INSTRUME mismatch")
    if h1.get("DATAMODE") != "PX_NORMAL":
        raise FitsError(f"DATAMODE {h1.get('DATAMODE')!r} != 'PX_NORMAL'")
    cols = column_layout(h1)
    c = cols.get("ITYPE")
    if c is None or c["type"] != "B" or c["repeat"] != 1:
        raise FitsError(f"ITYPE column missing or not 1B: {c}")
    i = c["index"]
    for k in (f"TZERO{i}", f"TSCAL{i}"):
        if k in h1 and float(h1[k]) != (1.0 if k.startswith("TSCAL") else 0.0):
            raise FitsError(f"ITYPE has {k}={h1[k]}")
    if int(h1["NAXIS2"]) < MIN_ROWS:
        raise FitsError(f"NAXIS2 {h1['NAXIS2']} < {MIN_ROWS}")
    return h0, h1, c, doff


def extract(buf: bytes, obsid: str | None = None):
    """Return (h0, h1, itype_bytes, counts, time_sorted, itype_offset)."""
    h0, h1, c, doff = open_events(buf, obsid)
    naxis1, naxis2 = int(h1["NAXIS1"]), int(h1["NAXIS2"])
    table = buf[doff:doff + naxis1 * naxis2]
    if len(table) != naxis1 * naxis2:
        raise FitsError("EVENTS table shorter than NAXIS1*NAXIS2")
    it = table[c["offset"]::naxis1]
    if len(it) != naxis2:
        raise FitsError(f"extracted {len(it)} ITYPE bytes != NAXIS2 {naxis2}")
    counts = [it.count(bytes([v])) for v in range(256)]
    bad = sum(counts[MAX_ITYPE + 1:])
    if bad:
        raise FitsError(f"{bad} ITYPE values > {MAX_ITYPE}")
    time_sorted = None
    tc = column_layout(h1).get("TIME")
    if tc is not None and tc["type"] == "D" and tc["repeat"] == 1:
        prev = float("-inf")
        time_sorted = True
        for r in range(naxis2):
            t = struct.unpack_from(">d", table, r * naxis1 + tc["offset"])[0]
            if t < prev:
                time_sorted = False
                break
            prev = t
    return h0, h1, bytes(it), counts[:MAX_ITYPE + 1], time_sorted, c["offset"]


# ----------------------------------------------------------------------------- self-test

def _card(k: str, v) -> bytes:
    if isinstance(v, str):
        s = f"{k:<8}= '{v:<8}'"
    elif isinstance(v, bool):
        s = f"{k:<8}= {'T' if v else 'F':>20}"
    else:
        s = f"{k:<8}= {v:>20}"
    return s.ljust(80).encode()


def _header(cards: list) -> bytes:
    b = b"".join(_card(k, v) for k, v in cards) + b"END".ljust(80)
    return b + b" " * (-len(b) % BLOCK)


def synthetic_file(itypes: list[int], obsid: str = "123456789", datamode: str = "PX_NORMAL") -> bytes:
    """XRISM-like FITS: primary + EVENTS (TFORM21 card placed late, X bits, bare 'I')
    + GTI. ITYPE sits at byte 45 as in PROCVER 03.00 files."""
    spec = [("TIME", "1D"), ("TRIGTIME", "1D"), ("S_TIME", "1D"), ("L32TI", "1J"), ("CATEGORY", "1B"),
            ("ADU_CNT", "1B"), ("PSP_ID", "1B"), ("FORMAT_VER", "1B"), ("WFRB_WRITE_LP", "1J"),
            ("WFRB_SAMPLE_CNT", "1J"), ("NUM_ELEM", "1B"), ("SUM_LOST_CNT", "1J"), ("ITYPE", "1B"),
            ("TYPE", "2A"), ("PIXEL", "1B"), ("QUICK_DOUBLE", "1X"), ("SLOPE_DIFFER", "1X"),
            ("FLAG_CLIPPED", "1X"), ("PHA", "1J"), ("EPI", "1E"), ("CTMULT2", "I"), ("STATUS", "16X"),
            ("PROC_STATUS", "32X")]
    widths = []
    for _, t in spec:
        m = re.fullmatch(r"(\d*)([A-Z])", t)
        rep, ty = int(m.group(1) or 1), m.group(2)
        widths.append((rep + 7) // 8 if ty == "X" else rep * TYPE_SIZES[ty])
    naxis1 = sum(widths)
    p0 = _header([("SIMPLE", True), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", True),
                  ("TELESCOP", "XRISM"), ("INSTRUME", "RESOLVE"), ("OBS_ID", obsid)])
    cards = [("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", naxis1),
             ("NAXIS2", len(itypes)), ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", len(spec))]
    late = []
    for i, (n, t) in enumerate(spec, 1):
        pair = [(f"TTYPE{i}", n), (f"TFORM{i}", t)]
        if n == "FLAG_CLIPPED":
            late += pair  # real files list TTYPE21/TFORM21 after the other keywords
        else:
            cards += pair
    cards += [("TELESCOP", "XRISM"), ("INSTRUME", "RESOLVE"), ("DATAMODE", datamode),
              ("EXTNAME", "EVENTS")] + late
    p1 = _header(cards)
    body = bytearray()
    for r, v in enumerate(itypes):
        rec = struct.pack(">ddd", 1000.0 + r, 999.0 + r, 5.0) + struct.pack(">i", 7) + bytes([1, 2, 3, 4])
        rec += struct.pack(">ii", 0x0A0B0C0D, -1) + bytes([9]) + struct.pack(">i", 0x7FFFFFFF)
        assert len(rec) == 45
        rec += bytes([v]) + b"Hp" + bytes([r % 36]) + b"\x80\x40\x20"
        rec += struct.pack(">i", 4242) + struct.pack(">f", 6.4) + struct.pack(">h", 1) + b"\xff\xff" + b"\x0f" * 4
        assert len(rec) == naxis1, (len(rec), naxis1)
        body += rec
    body += b"\x00" * (-len(body) % BLOCK)
    p2 = _header([("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 16), ("NAXIS2", 2),
                  ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", 2), ("TTYPE1", "START"), ("TFORM1", "1D"),
                  ("TTYPE2", "STOP"), ("TFORM2", "1D"), ("EXTNAME", "GTI")])
    gti = struct.pack(">dddd", 0.0, 1.0, 2.0, 3.0)
    return p0 + p1 + bytes(body) + p2 + gti + b"\x00" * (-len(gti) % BLOCK)


def selftest() -> None:
    import random
    rng = random.Random(11)
    itypes = [rng.choice([0, 0, 0, 0, 1, 2, 3, 4]) for _ in range(2500)]
    fits = synthetic_file(itypes)
    gz = gzip.compress(fits, 6)
    buf = gunzip_full(gz)
    assert buf == fits
    h0, h1, it, counts, srt, ioff = extract(buf, "123456789")
    assert ioff == 45, ioff
    assert list(it) == itypes
    assert counts[:5] == [itypes.count(v) for v in range(5)] and sum(counts) == 2500
    assert srt is True
    # multi-member gzip
    assert gunzip_full(gzip.compress(fits[:7000]) + gzip.compress(fits[7000:])) == fits
    # truncated gzip is fatal
    for bad_raw in (gz[: len(gz) // 2], b"PK\x03\x04" + gz):
        try:
            gunzip_full(bad_raw)
            raise AssertionError("truncation/garbage not detected")
        except FitsError:
            pass
    # semantic rejections
    cases = [
        (synthetic_file(itypes[:999]), "123456789"),                      # too few rows
        (synthetic_file(itypes[:1500] + [8] + itypes[1500:]), "123456789"),  # ITYPE > 7
        (synthetic_file(itypes, datamode="PX_PULSEREC"), "123456789"),    # wrong mode
        (fits, "000000000"),                                              # wrong OBS_ID
        (fits.replace(b"'RESOLVE '", b"'XTEND   '", 1), "123456789"),     # wrong instrument
        (fits.replace(b"'1B      '", b"'1I      '", 13), "123456789"),    # ITYPE not 1B (widths break)
        (fits[: len(fits) - 4 * BLOCK - 100], "123456789"),               # truncated table
    ]
    for k, (b, o) in enumerate(cases):
        try:
            extract(b, o)
            raise AssertionError(f"case {k} not rejected")
        except FitsError:
            pass
    print("xrism_cl selftest OK")


def cmd_check(path: str, obsid: str) -> int:
    try:
        buf = gunzip_full(open(path, "rb").read())
        h0, h1, it, counts, srt, ioff = extract(buf, obsid)
    except (FitsError, KeyError, ValueError, UnicodeDecodeError) as exc:
        print(f"INVALID {path}: {exc}")
        return 1
    print(f"ok obsid={obsid} NAXIS2={h1['NAXIS2']} NAXIS1={h1['NAXIS1']} itype_offset={ioff} "
          f"counts={counts} time_sorted={srt} object={h1.get('OBJECT', h0.get('OBJECT'))!r} PROCVER={h1.get('PROCVER')}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "selftest":
        selftest()
    elif len(sys.argv) == 4 and sys.argv[1] == "check":
        sys.exit(cmd_check(sys.argv[2], sys.argv[3]))
    else:
        sys.exit(__doc__)
