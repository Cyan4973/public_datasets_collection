#!/usr/bin/env python3
"""Self-test of xte_fits on a synthetic gzip'ed Standard-1b FITS file.

Builds a primary HDU + XTE_SA BINTABLE (the exact pinned 41-column layout,
CONTINUE long-string card, quoted strings with embedded '') + a GTI table,
with known XeCntPcu2 values covering 0, 32767-offset extremes and a dead
(all-zero) row; build.py drops rows with max <= 1, writes valid FITS CHECKSUM/DATASUM cards, then checks that
the reader recovers the layout, offsets, values, checksums and regime.
"""
from __future__ import annotations

import gzip
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xte_fits as xf  # noqa: E402


def card(key: str, val) -> bytes:
    if isinstance(val, str):
        v = "'" + val.replace("'", "''").ljust(8) + "'"
        s = f"{key:<8}= {v}"
    elif isinstance(val, bool):
        s = f"{key:<8}= {'T' if val else 'F':>20}"
    else:
        s = f"{key:<8}= {val:>20}"
    assert len(s) <= 80, s
    return s.ljust(80).encode("ascii")


def header(cards: list[bytes]) -> bytes:
    h = b"".join(cards) + b"END".ljust(80)
    return h + b" " * (xf.padded(len(h)) - len(h))


def encode_checksum(value: int) -> str:
    """FITS checksum ASCII encoding (Seaman et al.) of the complement."""
    excl = set(range(0x3A, 0x41)) | set(range(0x5B, 0x61))
    value = (~value) & 0xFFFFFFFF
    asc = [0] * 16
    for i in range(4):
        byte = (value >> (24 - 8 * i)) & 0xFF
        quot, rem = byte // 4 + 0x30, byte % 4
        ch = [quot + (rem if j == 0 else 0) for j in range(4)]
        while True:
            changed = False
            for j in range(0, 4, 2):
                while ch[j] in excl or ch[j + 1] in excl:
                    ch[j] += 1
                    ch[j + 1] -= 1
                    changed = True
            if not changed:
                break
        for j in range(4):
            asc[4 * j + i] = ch[j]
    s = bytes(asc[-1:] + asc[:-1]).decode("ascii")
    return s


def with_checksum(cards: list[bytes], data: bytes) -> bytes:
    pdata = data + b"\0" * (xf.padded(len(data)) - len(data))
    dsum = xf.ones_sum(pdata)
    cards = cards + [card("CHECKSUM", "0000000000000000"), card("DATASUM", str(dsum))]
    h = header(cards)
    total = xf.ones_sum(h + pdata)
    enc = encode_checksum(total)
    cards[-2] = card("CHECKSUM", enc)
    return header(cards) + pdata


def build_file(rows: list[tuple[float, list[int]]]) -> bytes:
    prim = header([card("SIMPLE", True), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", True),
                   card("OBJECT", "GRS1915+10")])
    cols = []
    for item in xf.LAYOUT:
        n, f = item.split(":")
        cols.append((n, f))
    c = [card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2),
         card("NAXIS1", xf.NAXIS1), card("NAXIS2", len(rows)), card("PCOUNT", 0), card("GCOUNT", 1),
         card("TFIELDS", len(cols)), card("EXTNAME", "XTE_SA"), card("HDUCLAS1", "ARRAY"),
         card("HDUCLAS2", "TOTAL"), card("HDUCLAS3", "COUNT"), card("OBJECT", "GRS1915+10"),
         card("OBS_ID", "10408-01-01-00"), card("TELESCOP", "XTE"), card("INSTRUME", "PCA"),
         card("OBS_MODE", "POINTING"), card("DATAMODE", "Standard1b"), card("TIMEDEL", "128.00"),
         card("OBSERVER", "O'NEIL"), card("TSTART", "7.170313600000000E+07"),
         card("TSTOP", "7.170403200000000E+07"), card("MJDREFI", 49353),
         card("MJDREFF", "0.000696574074"), card("TIMEZERO", "3.37843167E+00")]
    for i, (n, f) in enumerate(cols, 1):
        c.append(card(f"TTYPE{i}", n))
        c.append(card(f"TFORM{i}", f))
        if f.endswith("I"):
            c.append(card(f"TZERO{i}", 32768))
            c.append(card(f"TUNIT{i}", "count"))
        if n == "XeCntPcu2":
            c.append(card(f"TDDES{i}", "D[2] & E[X1L^X1R^X2L^X2R^X3L^X3R] & C[0~255] & T[0.0;0.12&"))
            c.append(("CONTINUE  '5;1024]'").ljust(80).encode("ascii"))
        elif n == "RemainingCnt":
            c.append(card(f"TDDES{i}", "D[0~4] & E[0^3^5~7^9~15^17~31^33~255^257~511^1024^1027^1029&"))
            c.append(("CONTINUE  '~1031] & C[0~255] & T[0.0;0.125;1024]'").ljust(80).encode("ascii"))
    rng = random.Random(7)
    data = bytearray()
    for t, pcu2 in rows:
        row = bytearray(struct.pack(">d", t))
        for item in xf.LAYOUT[1:]:
            n, f = item.split(":")
            if n == "XeCntPcu2":
                row += struct.pack(">1024h", *[v - 32768 for v in pcu2])
            elif f.endswith("I"):
                k = int(f[:-1])
                row += struct.pack(f">{k}h", *[rng.randrange(0, 600) - 32768 for _ in range(k)])
            else:
                row += b"\x00"
        assert len(row) == xf.NAXIS1
        data += row
    sa = with_checksum(c, bytes(data))
    gti = with_checksum([card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2),
                         card("NAXIS1", 16), card("NAXIS2", 1), card("PCOUNT", 0), card("GCOUNT", 1),
                         card("TFIELDS", 2), card("TTYPE1", "Start"), card("TFORM1", "D"),
                         card("TTYPE2", "Stop"), card("TFORM2", "D"), card("EXTNAME", "GTI")],
                        struct.pack(">dd", rows[0][0], rows[-1][0] + 128))
    return prim + sa + gti


def main() -> int:
    assert xf.PCU2_OFFSET == 4104, xf.PCU2_OFFSET
    rng = random.Random(1)
    rows = []
    t = 71703136.0
    rows.append((t, [0, 65535, 1, 32768] + [rng.randrange(0, 900) for _ in range(1020)]))
    rows.append((t + 128, [0] * 1024))
    rows.append((t + 384, [rng.randrange(150, 480) for _ in range(1024)]))
    raw = build_file(rows)
    raw = gzip.decompress(gzip.compress(raw))
    hdus = list(xf.iter_hdus(raw))
    assert len(hdus) == 3, len(hdus)
    for hs, kv, ds, dl in hdus[1:]:
        assert xf.hdu_checksum_ok(raw, hs, ds, dl), kv.get("EXTNAME")
    hs, kv, ds, dl, idx = xf.find_xte_sa(raw)
    assert idx == 1 and dl == 3 * xf.NAXIS1
    assert kv["OBSERVER"] == "O'NEIL", kv["OBSERVER"]
    assert kv["TDDES4"] == xf.PCU2_TDDES, kv["TDDES4"]
    errs = xf.regime_errors(kv, "10408-01-01-00")
    assert errs == [], errs
    assert xf.regime_errors(kv, "10408-01-01-01")  # wrong obsid caught
    bad = dict(kv)
    bad["DATAMODE"] = "Standard1"
    assert xf.regime_errors(bad, "10408-01-01-00")
    bad = dict(kv)
    bad["TFORM4"] = "1024J"
    assert xf.regime_errors(bad, "10408-01-01-00")
    got = list(xf.read_rows(raw, kv, ds))
    assert [g[0] for g in got] == [r[0] for r in rows]
    assert all(g[1] == r[1] for g, r in zip(got, rows))
    assert xf.ones_sum(raw[ds:ds + xf.padded(dl)]) == int(kv["DATASUM"])
    # Corruption must break the checksum.
    corrupt = bytearray(raw)
    corrupt[ds + 4200] ^= 0x01
    assert not xf.hdu_checksum_ok(bytes(corrupt), hs, ds, dl)
    assert xf.gain_epoch(50182.9) == 2 and xf.gain_epoch(51000) == 3 and xf.gain_epoch(55000) == 5
    print("selftest_ok xte_fits synthetic Standard-1b file (3 rows, CONTINUE, checksums, regime)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
