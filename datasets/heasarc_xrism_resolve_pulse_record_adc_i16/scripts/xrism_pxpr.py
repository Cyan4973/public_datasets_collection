#!/usr/bin/env python3
"""Pure-stdlib reader for bounded gzip prefixes of XRISM Resolve pulse-record
event files (xa<obsid>rsl_a0pxpr_uf.evt.gz, FITS primary HDU + BINTABLE EVENTS).

Used by download.sh (payload validation) and build.sh (extraction). verify.sh
uses its own independent walker (verify_pxpr.py).

Commands:
  check    <prefix.gz> <N>         validate a downloaded prefix, need >= N kept rows
  selftest                         synthetic BINTABLE + truncated gzip round trip
"""
from __future__ import annotations

import gzip
import io
import re
import struct
import sys
import zlib

BLOCK = 2880
EXPECT_NAXIS1 = 3898
PULSEREC_LEN = 1040
KEEP_MODE = 0           # PULSEREC_MODE 0 = adc_sample (1 = deriv, 2/3 = history)
KEEP_RECORD_LEN = 1024  # RECORD_LEN 1024 (1K records; 2K records excluded)
KEEP_ITYPES = (0, 1, 2, 3, 4)  # Hp Mp Ms Lp Ls (BL=5, EL=6, Rj/--=7 excluded)
TYPE_SIZES = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8,
              "C": 8, "M": 16, "P": 8, "Q": 16}


class FitsError(ValueError):
    pass


def gunzip_prefix(raw: bytes) -> bytes:
    """Decompress a (possibly truncated) gzip byte prefix, following members."""
    out = []
    data = raw
    while data:
        if data[:2] != b"\x1f\x8b":
            if not out:
                raise FitsError("not a gzip stream")
            break  # trailing garbage after a complete member is ignored
        d = zlib.decompressobj(31)
        try:
            out.append(d.decompress(data))
        except zlib.error as exc:
            raise FitsError(f"gzip decode error: {exc}") from exc
        if not d.eof:
            break  # truncated prefix: keep what decoded
        data = d.unused_data
    return b"".join(out)


def _value(card: str):
    body = card[10:]
    s = body.lstrip()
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
            if card[8:10] == "= " and key not in cards:
                cards[key] = _value(card)


def column_layout(h: dict) -> dict[str, dict]:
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
        cols[name] = {"offset": off, "type": t, "repeat": rep, "nbytes": nbytes,
                      "tzero": h.get(f"TZERO{i}", 0), "index": i}
        off += nbytes
    if off != int(h["NAXIS1"]):
        raise FitsError(f"column widths sum to {off}, NAXIS1={h['NAXIS1']}")
    return cols


def open_events(buf: bytes) -> tuple[dict, dict, dict, int]:
    """Return (primary_header, events_header, columns, data_offset)."""
    if not buf.startswith(b"SIMPLE  =                    T"):
        raise FitsError("missing FITS 'SIMPLE  =  T' primary card")
    h0, off = read_header(buf, 0)
    if h0.get("TELESCOP") != "XRISM" or h0.get("INSTRUME") != "RESOLVE":
        raise FitsError(f"TELESCOP/INSTRUME {h0.get('TELESCOP')!r}/{h0.get('INSTRUME')!r}")
    if int(h0.get("NAXIS", -1)) != 0:
        raise FitsError("primary HDU has data (NAXIS != 0)")
    h1, off = read_header(buf, off)
    if h1.get("XTENSION") != "BINTABLE" or h1.get("EXTNAME") != "EVENTS":
        raise FitsError(f"second HDU is {h1.get('XTENSION')!r}/{h1.get('EXTNAME')!r}")
    if h1.get("TELESCOP") != "XRISM" or h1.get("INSTRUME") != "RESOLVE":
        raise FitsError("EVENTS TELESCOP/INSTRUME mismatch")
    if h1.get("DATAMODE") != "PX_PULSEREC":
        raise FitsError(f"DATAMODE {h1.get('DATAMODE')!r}")
    if int(h1["NAXIS1"]) != EXPECT_NAXIS1:
        raise FitsError(f"NAXIS1 {h1['NAXIS1']} != {EXPECT_NAXIS1}")
    cols = column_layout(h1)
    need = {"PULSEREC": ("I", PULSEREC_LEN), "PULSEREC_MODE": ("B", 1), "RECORD_LEN": ("I", 1),
            "ERR_CNT": ("I", 1), "EXP_WORD_LEN": ("I", 1), "ITYPE": ("B", 1), "PIXEL": ("B", 1)}
    for name, (t, rep) in need.items():
        c = cols.get(name)
        if c is None or c["type"] != t or c["repeat"] != rep:
            raise FitsError(f"column {name} missing or not {rep}{t}")
    if cols["ERR_CNT"]["tzero"] != 32768:
        raise FitsError("ERR_CNT TZERO != 32768")
    return h0, h1, cols, off


def iter_rows(buf: bytes, cols: dict, data_off: int, naxis1: int, naxis2: int):
    """Yield (row_index, fields, pulserec_be_bytes) for every COMPLETE row in the prefix."""
    avail = (len(buf) - data_off) // naxis1
    n = min(avail, naxis2)
    c = {k: cols[k]["offset"] for k in ("PULSEREC_MODE", "RECORD_LEN", "ERR_CNT", "EXP_WORD_LEN", "ITYPE", "PIXEL", "PULSEREC")}
    for r in range(n):
        base = data_off + r * naxis1
        f = {
            "mode": buf[base + c["PULSEREC_MODE"]],
            "record_len": struct.unpack_from(">h", buf, base + c["RECORD_LEN"])[0],
            "err_cnt": struct.unpack_from(">h", buf, base + c["ERR_CNT"])[0] + 32768,
            "exp_word_len": struct.unpack_from(">h", buf, base + c["EXP_WORD_LEN"])[0],
            "itype": buf[base + c["ITYPE"]],
            "pixel": buf[base + c["PIXEL"]],
        }
        p = base + c["PULSEREC"]
        yield r, f, buf[p:p + 2 * PULSEREC_LEN]


def reject_reason(f: dict, be: bytes) -> str:
    if f["mode"] != KEEP_MODE:
        return "pulserec_mode"
    if f["record_len"] != KEEP_RECORD_LEN:
        return "record_len"
    if f["exp_word_len"] != PULSEREC_LEN:
        return "exp_word_len"
    if f["err_cnt"] != 0:
        return "err_cnt"
    if f["itype"] not in KEEP_ITYPES:
        return "itype"
    if be == be[:2] * PULSEREC_LEN:
        return "constant"
    return ""


def be_to_le(be: bytes) -> bytes:
    vals = struct.unpack(f">{PULSEREC_LEN}h", be)
    return struct.pack(f"<{PULSEREC_LEN}h", *vals)


def select(buf: bytes, n_keep: int):
    """Return (h0, h1, kept[(row, fields, le_bytes)], reject_counts, rows_scanned, complete_rows)."""
    h0, h1, cols, off = open_events(buf)
    naxis1, naxis2 = int(h1["NAXIS1"]), int(h1["NAXIS2"])
    kept, rejects, scanned = [], {}, 0
    complete = min((len(buf) - off) // naxis1, naxis2)
    for r, f, be in iter_rows(buf, cols, off, naxis1, naxis2):
        if len(kept) >= n_keep:
            break
        scanned += 1
        why = reject_reason(f, be)
        if why:
            rejects[why] = rejects.get(why, 0) + 1
            continue
        kept.append((r, f, be_to_le(be)))
    return h0, h1, kept, rejects, scanned, complete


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


def synthetic_file(rows: list[dict]) -> bytes:
    """Build a small XRISM-like FITS with a BINTABLE whose layout mimics the real one,
    padded with filler columns (incl. X bit fields) to NAXIS1 = 3898."""
    spec = [("TIME", "1D"), ("FLG_COMPRESS", "1X"), ("FLG_AVGPULSE", "1X"), ("RECORD_LEN", "1I"),
            ("ERR_CNT", "1I"), ("EXP_WORD_LEN", "1I"), ("ITYPE", "1B"), ("TYPE", "2A"),
            ("PIXEL", "1B"), ("PULSEREC_MODE", "1B"), ("PULSEREC", "1040I"), ("COMPDATA", "1664B"),
            ("STATUS", "16X"), ("PROC_STATUS", "32X")]
    width = 0
    for _, t in spec:
        m = re.fullmatch(r"(\d+)([A-Z])", t)
        rep, ty = int(m.group(1)), m.group(2)
        width += (rep + 7) // 8 if ty == "X" else rep * TYPE_SIZES[ty]
    spec.append(("FILLER", f"{EXPECT_NAXIS1 - width}B"))
    p0 = _header([("SIMPLE", True), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", True),
                  ("TELESCOP", "XRISM"), ("INSTRUME", "RESOLVE")])
    cards = [("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", EXPECT_NAXIS1),
             ("NAXIS2", len(rows)), ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", len(spec))]
    for i, (n, t) in enumerate(spec, 1):
        cards += [(f"TTYPE{i}", n), (f"TFORM{i}", t)]
        if n == "ERR_CNT":
            cards.append((f"TZERO{i}", 32768))
    cards += [("TELESCOP", "XRISM"), ("INSTRUME", "RESOLVE"), ("DATAMODE", "PX_PULSEREC"), ("EXTNAME", "EVENTS")]
    p1 = _header(cards)
    body = bytearray()
    for r in rows:
        rec = struct.pack(">d", 1.0) + b"\x80" + b"\x00"
        rec += struct.pack(">hhh", r["record_len"], r["err_cnt"] - 32768, r["exp_word_len"])
        rec += bytes([r["itype"]]) + b"Hp" + bytes([r["pixel"], r["mode"]])
        rec += struct.pack(">1040h", *r["pulse"]) + b"\xaa" * 1664 + b"\xff" * 2 + b"\x0f" * 4
        rec += b"\x55" * (EXPECT_NAXIS1 - len(rec))
        assert len(rec) == EXPECT_NAXIS1
        body += rec
    return p0 + p1 + bytes(body)


def selftest() -> None:
    import random
    rng = random.Random(7)
    rows = []
    for i in range(12):
        pulse = [rng.randint(-8192, 8191) for _ in range(PULSEREC_LEN)]
        rows.append({"record_len": 1024, "err_cnt": 0, "exp_word_len": 1040, "itype": i % 5,
                     "pixel": i % 36, "mode": 0, "pulse": pulse})
    rows[2]["mode"] = 1
    rows[3]["record_len"] = 2048
    rows[4]["err_cnt"] = 3
    rows[5]["itype"] = 5
    rows[6]["pulse"] = [-4060] * PULSEREC_LEN
    fits = synthetic_file(rows)
    gz = gzip.compress(fits, 6)
    buf = gunzip_prefix(gz)
    assert buf == fits
    _, h1, kept, rej, scanned, complete = select(buf, 100)
    assert complete == 12 and scanned == 12, (complete, scanned)
    assert [k[0] for k in kept] == [0, 1, 7, 8, 9, 10, 11], [k[0] for k in kept]
    assert rej == {"pulserec_mode": 1, "record_len": 1, "err_cnt": 1, "itype": 1, "constant": 1}, rej
    for r, f, le in kept:
        assert list(struct.unpack("<1040h", le)) == rows[r]["pulse"]
        assert f["pixel"] == rows[r]["pixel"]
    # n_keep stops early
    _, _, kept3, _, scanned3, _ = select(buf, 3)
    assert [k[0] for k in kept3] == [0, 1, 7] and scanned3 == 8
    # truncated gzip: cut in the middle of row 9 -> rows 0..8 complete
    hdr_len = len(fits) - 12 * EXPECT_NAXIS1
    for cut_rows in (9.5, 4.2):
        target = hdr_len + int(cut_rows * EXPECT_NAXIS1)
        c = zlib.compressobj(6, zlib.DEFLATED, 31)
        stream = c.compress(fits) + c.flush()
        # find a compressed prefix whose decompression covers at least target bytes
        lo = 1
        for L in range(200, len(stream), 200):
            if len(zlib.decompressobj(31).decompress(stream[:L])) >= target:
                lo = L
                break
        part = gunzip_prefix(stream[:lo])
        assert fits.startswith(part)
        _, _, k2, _, _, comp2 = select(part, 100)
        assert comp2 == (len(part) - hdr_len) // EXPECT_NAXIS1 < 12
        assert k2 and all(list(struct.unpack("<1040h", le)) == rows[r]["pulse"] for r, _, le in k2)
        assert max(r for r, _, _ in k2) < comp2
    # multi-member gzip
    two = gzip.compress(fits[:5000]) + gzip.compress(fits[5000:])
    assert gunzip_prefix(two) == fits
    # wrong instrument rejected
    bad = fits.replace(b"'RESOLVE '", b"'XTEND   '", 1)
    try:
        open_events(bad)
        raise AssertionError("instrument check failed")
    except FitsError:
        pass
    print("xrism_pxpr selftest OK")


def cmd_check(path: str, n_keep: int) -> int:
    raw = open(path, "rb").read()
    try:
        buf = gunzip_prefix(raw)
        h0, h1, kept, rej, scanned, complete = select(buf, n_keep)
    except (FitsError, KeyError, UnicodeDecodeError) as exc:
        print(f"INVALID {path}: {exc}")
        return 1
    print(f"ok complete_rows={complete} scanned={scanned} kept={len(kept)} rejects={rej} "
          f"NAXIS2={h1['NAXIS2']} OBS_ID={h0.get('OBS_ID', h1.get('OBS_ID'))} PROCVER={h1.get('PROCVER', h0.get('PROCVER'))}")
    if len(kept) < n_keep:
        print(f"INVALID {path}: only {len(kept)} kept rows < {n_keep}")
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "selftest":
        selftest()
    elif len(sys.argv) == 4 and sys.argv[1] == "check":
        sys.exit(cmd_check(sys.argv[2], int(sys.argv[3])))
    else:
        sys.exit(__doc__)
