#!/usr/bin/env python3
"""Self-test of the IXPE L1 prefix reader on synthetic FITS files (no network, temp dir only)."""
from __future__ import annotations

import gzip
import io
import os
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ixpe_fits as F  # noqa: E402
import download_check as D  # noqa: E402

# Subset of the real IXPE L1 EVENTS layout, including X and Q descriptors.
COLS = [("PAKTNUMB", "1J", None), ("TRG_ID", "1J", None), ("SEC", "1J", "s"), ("MICROSEC", "1J", "us"),
        ("TIME", "1D", "s"), ("LIVETIME", "1J", "us"), ("MIN_CHIPX", "1I", None), ("STATUS", "16X", None),
        ("PHA", "1J", "ADC counts"), ("PIX_PHAS", "QI(3952)", "channel"), ("X", "E", "pixel")]


def card(key, value=None, comment=""):
    if value is None:
        s = key.ljust(80)
    else:
        if isinstance(value, bool):
            v = ("T" if value else "F").rjust(20)
        elif isinstance(value, str):
            v = f"'{value.ljust(8)}'".ljust(20)
        else:
            v = str(value).rjust(20)
        s = f"{key.ljust(8)}= {v} / {comment}"
    return s[:80].ljust(80).encode("ascii")


def header(cards):
    raw = b"".join(cards) + card("END")
    return raw + b" " * (-len(raw) % 2880)


def make_fits(n=5000, detnam="DU1", obs_id="01001001", extra=None, lt_mutator=None, seed=1):
    rnd = random.Random(seed)
    prim = header([card("SIMPLE", True), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", True),
                   card("TELESCOP", "IXPE"), card("INSTRUME", "GPD"), card("DETNAM", detnam),
                   card("FILE_LVL", "1"), card("OBS_MODE", "OBSERVATION"), card("OBS_ID", obs_id)])
    widths = [F.tform_bytes(t) for _, t, _ in COLS]
    naxis1 = sum(widths)
    heap_len = 300 * n
    cards = [card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2), card("NAXIS1", naxis1),
             card("NAXIS2", n), card("PCOUNT", heap_len), card("GCOUNT", 1), card("TFIELDS", len(COLS)),
             card("EXTNAME", "EVENTS"), card("DETNAM", detnam), card("OBS_ID", obs_id),
             card("CHECKSUM", "ABCDEFGH"), card("DATASUM", "12345")]
    for i, (name, tform, unit) in enumerate(COLS, 1):
        cards.append(card(f"TTYPE{i}", name))
        cards.append(card(f"TFORM{i}", tform))
        if unit:
            cards.append(card(f"TUNIT{i}", unit))
    for c in extra or []:
        cards.append(c)
    ev = header(cards)
    rows, lts = [], []
    t = 1.0e8
    for r in range(n):
        dt_us = rnd.randint(1100, 3_000_000)
        lt = dt_us - rnd.randint(900, 1100)
        if lt_mutator:
            lt = lt_mutator(r, lt, dt_us)
        t += dt_us / 1e6
        lts.append(lt)
        row = struct.pack(">iiiid", r, r, int(t), 0, t) + struct.pack(">i", lt) + struct.pack(">h", 3) \
            + b"\x00\x01" + struct.pack(">i", rnd.randint(1, 60000)) + struct.pack(">qq", 10, 300 * r) \
            + struct.pack(">f", 1.5)
        assert len(row) == naxis1
        rows.append(row)
    table = b"".join(rows)
    heap = bytes(rnd.getrandbits(8) for _ in range(heap_len))
    body = table + heap
    body += b"\x00" * (-len(body) % 2880)
    raw = prim + ev + body
    return raw, lts, len(prim) + len(ev), naxis1


def gz(raw, members=1):
    if members == 1:
        return gzip.compress(raw, compresslevel=6, mtime=0)
    cut = len(raw) // 3
    return gzip.compress(raw[:cut], mtime=0) + gzip.compress(raw[cut:], mtime=0)


def expect_fail(fn, what):
    try:
        fn()
    except (F.FitsError, KeyError, ValueError) as exc:
        print(f"  ok rejects {what}: {str(exc)[:90]}")
        return
    raise SystemExit(f"selftest FAILED: {what} accepted")


def write_sources(path, name, src):
    cols = ["cycle", "obs_dir", "file_name", "url", "size_bytes", "last_modified", "etag", "obs_id", "object",
            "date_obs", "ontime_s", "naxis1", "naxis2", "table_offset", "livetime_offset", "events_checksum",
            "events_datasum", "procver", "table_sha256"]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        fh.write("\t".join(str(src.get(c, "-")) for c in cols) + "\n")


def main() -> int:
    raw, lts, toff, naxis1 = make_fits()
    n = len(lts)
    # 1. exact extraction from a full, a multi-member, and a truncated stream
    for label, blob in (("single-member", gz(raw)), ("multi-member", gz(raw, 2))):
        buf = F.decompress_prefix(blob)
        assert buf == raw, label
        prim, ev, table_off = F.locate_events(buf)
        lt_off, t_off, n1, n2 = F.livetime_layout(ev)
        assert (table_off, lt_off, t_off, n1, n2) == (toff, 24, 16, naxis1, n), (table_off, lt_off, t_off)
        got = F.extract_livetime(buf, table_off, lt_off, n1, n2)
        assert list(got) == lts, label
        le = F.to_le_bytes(got)
        assert le == struct.pack(f"<{n}i", *lts)
        print(f"  ok {label}: {n} LIVETIME values exact, offset {lt_off}")
    blob = gz(raw)
    end = toff + naxis1 * n
    # find a prefix length that just covers the table
    lo, hi = 1, len(blob)
    while lo < hi:
        mid = (lo + hi) // 2
        if len(F.decompress_prefix(blob[:mid])) >= end:
            hi = mid
        else:
            lo = mid + 1
    covered = blob[:lo]
    assert list(F.extract_livetime(F.decompress_prefix(covered, limit=end), toff, 24, naxis1, n)) == lts
    print(f"  ok truncated prefix: {lo}/{len(blob)} gzip bytes cover the table")

    # 2. download_check.cmd_check on truncated prefixes through a temp sources.tsv
    with tempfile.TemporaryDirectory() as td:
        name = "ixpe01001001_det1_evt1_v01.fits.gz"
        src = {"cycle": "01", "obs_dir": "01001099", "file_name": name, "url": "https://x/y", "size_bytes": len(blob),
               "etag": "e", "obs_id": "01001001", "object": "SYN", "naxis1": naxis1, "naxis2": n,
               "table_offset": toff, "livetime_offset": 24, "events_checksum": "ABCDEFGH",
               "events_datasum": "12345", "table_sha256": "-"}
        stsv = os.path.join(td, "s.tsv")
        write_sources(stsv, name, src)
        short = os.path.join(td, "short")
        Path(short).write_bytes(blob[: lo // 2])
        good = os.path.join(td, "good")
        Path(good).write_bytes(covered)
        import contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc_short = D.cmd_check(stsv, name, short)
            rc_good = D.cmd_check(stsv, name, good)
        lines = out.getvalue().split("\n")
        assert rc_short == 3 and lines[0].startswith("more "), (rc_short, lines)
        target = int(lines[0].split()[1])
        assert lo // 2 < target <= len(blob)
        assert rc_good == 0 and lines[1].startswith("ok "), (rc_good, lines)
        print(f"  ok check: short prefix -> more {target} (needed {lo}); covering prefix -> ok")
        # pin mismatches
        bad = dict(src, naxis2=n + 1)
        write_sources(stsv, name, bad)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert D.cmd_check(stsv, name, good) in (1, 3)
        bad = dict(src, table_sha256="0" * 64)
        write_sources(stsv, name, bad)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert D.cmd_check(stsv, name, good) == 1
        print("  ok check rejects NAXIS2 and table sha256 pin mismatches")

    # 3. layout / regime negatives
    def run(raw_bytes, n_rows):
        buf = raw_bytes
        prim, ev, table_off = F.locate_events(buf)
        lt_off, t_off, n1, n2 = F.livetime_layout(ev)
        s = {"file_name": "ixpe01001001_det1_evt1_v01.fits.gz", "obs_id": "01001001", "naxis1": str(n1),
             "naxis2": str(n_rows), "table_offset": str(table_off), "livetime_offset": str(lt_off),
             "events_checksum": "ABCDEFGH", "events_datasum": "12345", "table_sha256": "-"}
        return D.validate_prefix(s, buf)

    lt, digest, st = run(raw, n)
    assert list(lt) == lts and st["interval_consistency"] == 1.0
    expect_fail(lambda: run(make_fits(n=500, detnam="DU2")[0], 500), "DETNAM DU2")
    expect_fail(lambda: run(make_fits(n=500, extra=[card("TZERO6", 2147483648)])[0], 500), "TZERO on LIVETIME")
    expect_fail(lambda: run(make_fits(n=500, extra=[card("TSCAL6", 2)])[0], 500), "TSCAL on LIVETIME")
    expect_fail(lambda: run(make_fits(n=500, lt_mutator=lambda r, lt, dt: -5 if r == 7 else lt)[0], 500),
                "negative LIVETIME")
    expect_fail(lambda: run(make_fits(n=500, lt_mutator=lambda r, lt, dt: dt + 5000 if r % 10 == 0 else lt)[0], 500),
                "LIVETIME longer than the TIME interval")
    expect_fail(lambda: run(make_fits(n=500, lt_mutator=lambda r, lt, dt: 1000)[0], 500), "constant LIVETIME")
    expect_fail(lambda: run(make_fits(n=500, obs_id="02002002")[0], 500), "OBS_ID mismatch")
    # NAXIS1 that disagrees with the TFORMs
    r2 = make_fits(n=500)[0].replace(card("NAXIS1", naxis1), card("NAXIS1", naxis1 + 2), 1)
    expect_fail(lambda: run(r2, 500), "NAXIS1 vs TFORM mismatch")
    # LIVETIME stored as 1K
    r3 = make_fits(n=500)[0].replace(card("TFORM6", "1J"), card("TFORM6", "1K"), 1)
    expect_fail(lambda: run(r3, 500), "LIVETIME TFORM 1K")
    # corrupt deflate data
    try:
        bad = bytearray(gz(raw))
        for k in range(2000, 2400):
            bad[k] ^= 0x5A
        F.decompress_prefix(bytes(bad))
        raise SystemExit("selftest FAILED: corrupt gzip accepted")
    except zlib.error as exc:
        print(f"  ok rejects corrupt deflate stream: {exc}")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
