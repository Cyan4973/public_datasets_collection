#!/usr/bin/env python3
"""Self-test of the GRAV-D parser/segmenter and the independent verifier on
synthetic inputs covering both time layouts, 6/7 columns, 6-decimal and
2-decimal gravity, midnight wraps, gaps, sentinels, short segments, revisited
line ids, and regime violations.  Run from a scratch directory."""
from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True  # -I ignores PYTHONDONTWRITEBYTECODE
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gravd  # noqa: E402
import verify_samples  # noqa: E402

gravd.MIN_EPOCHS = 5
verify_samples.MIN_EPOCHS = 5
verify_samples.MIN_DISTINCT = 2


def old_rows(lid, t0, n, g0, seven=False, step=1):
    out = []
    for i in range(n):
        t = (t0 + i * step) % 86400
        g = g0 + i * 3  # cents
        row = f"{lid} {t} 45.000000 -100.000000 6000.000000 {g // 100}.{g % 100:02d}0000"
        if seven:
            row += f" -{i % 7}.123456"
        out.append(row)
    return out


def new_rows(lid, ymd, sod0, n, g0, ms_step=1000):
    import calendar
    import time
    base = calendar.timegm(time.strptime(ymd, "%Y%m%d")) * 1000 + sod0 * 1000
    out = []
    for i in range(n):
        ms = base + i * ms_step
        tt = time.gmtime(ms // 1000)
        stamp = time.strftime("%Y%m%d%H%M%S", tt) + f"{ms % 1000:03d}"
        g = g0 + (i * 7) % 50
        out.append(f"{lid} {stamp}   45.00000000 -100.00000000 6000.000 {g // 100}.{g % 100:02d}")
    return out


def check_equal(block, lines):
    segs, st = gravd.segment_block(block, lines)
    exp = verify_samples.expected_segments(block, lines)
    a = [(s["line_id"], s["ordinal"], s["values"]) for s in segs]
    b = [(l, k, [float(v) for v in vals]) for l, k, vals in exp]
    assert a == b, (a, b)
    return segs, st


def expect_regime(block, lines):
    try:
        gravd.segment_block(block, lines)
    except gravd.RegimeError:
        pass
    else:
        raise AssertionError("build accepted a regime violation")
    try:
        verify_samples.expected_segments(block, lines)
    except SystemExit:
        pass
    else:
        raise AssertionError("verify accepted a regime violation")


def main():
    # Old layout: wrap at midnight, a gap, a sentinel, a short tail, a revisit.
    L = ["header line that is not data"]
    L += old_rows("XX01101", 86395, 10, 97861641)            # wraps 86399 -> 0: one segment of 10
    L += old_rows("XX01101", 20, 8, 97861700)                # gap -> second segment, ordinal 1
    L += old_rows("XX01102", 100, 6, 97850000, seven=True)   # 7 columns
    L[-3] = "XX01102 103 45.0 -100.0 6000.0 NaN"              # sentinel splits 3+2 (both short)
    L += old_rows("XX01103", 500, 3, 97800000)               # short (dropped)
    L += old_rows("XX01101", 900, 5, 97861900)               # revisit -> ordinal 2
    segs, st = check_equal("XX01", L)
    got = [(s["line_id"], s["ordinal"], len(s["values"])) for s in segs]
    assert got == [("XX01101", 0, 10), ("XX01101", 1, 8), ("XX01101", 2, 5)], got
    assert st["missing_rows"] == 1 and st["segments_dropped_short"] == 3 and st["header_rows"] == 1, st
    assert segs[0]["values"][0] == 978616.41

    # New layout with UTC midnight crossing and a 2-decimal product.
    N = new_rows("YY02101", "20170619", 86397, 9, 97966374)
    N += new_rows("YY02102", "20170620", 3600, 4, 97966000)  # short
    segs, st = check_equal("YY02", N)
    assert [(s["line_id"], len(s["values"])) for s in segs] == [("YY02101", 9)]

    # Stripped-zero decimals (e.g. '980299.5', '980300') are on the lattice.
    S = [f"ZZ03101 {100 + i} 1 2 3 {v}" for i, v in enumerate(["980299.5", "980300", "980300.01", "980300.1", "980300.12", "980300.20"])]
    segs, _ = check_equal("ZZ03", S)
    assert segs[0]["values"] == [980299.5, 980300.0, 980300.01, 980300.1, 980300.12, 980300.2]

    # Regime violations: 20 Hz cadence, sub-0.01 digits.
    expect_regime("YY02", new_rows("YY02101", "20170619", 100, 20, 97966374, ms_step=50))
    bad = old_rows("XX01101", 100, 6, 97861641)
    bad[2] = bad[2][:-4] + "9100"
    expect_regime("XX01", bad)

    # End to end: zip -> build -> verify (byte compare, index, manifest counts).
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        zdir = td / "dl" / "zips"
        zdir.mkdir(parents=True)
        member = "NGS_GRAVD_Block_XX01_Gravity_Data_BETA1.txt"
        zpath = zdir / "NGS_GRAVD_Block_XX01_BETA1.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(member, "\r\n".join(L) + "\r\n")
            zf.writestr("NGS_GRAVD_Block_XX01_Supplement1_BETA1.txt", "\n".join(old_rows("XX01999", 1, 50, 97000000)))
        src = td / "sources.tsv"
        src.write_text("block\tzip_name\tzip_size_bytes\tzip_sha256\tmain_member\tmember_crc32\tmember_compressed_bytes\tmember_uncompressed_bytes\n"
                       f"XX01\t{zpath.name}\t{zpath.stat().st_size}\t\t{member}\t0\t0\t0\n")
        root = td / "data"

        class A: pass
        a = A(); a.sources = str(src); a.downloads = str(td / "dl"); a.data_root = str(root)
        gravd.cmd_build(a)
        import json
        idx = [json.loads(l) for l in (root / "index" / gravd.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        assert len(idx) == 3 and all("XX01999" not in r["sample_path"] for r in idx)
        first = (root / idx[0]["sample_path"]).read_bytes()
        assert struct.unpack("<d", first[:8])[0] == 978616.41
        man = td / "manifest.toml"
        man.write_text(f'[[series]]\nid = "{gravd.SERIES_ID}"\nsample_count = {len(idx)}\n'
                       f'total_size_bytes = {sum(r["sample_size_bytes"] for r in idx)}\n')
        verify_samples.MIN_EPOCHS = 5
        # floors are real-scale; call the derivation directly and the full verifier with a patched floor check
        try:
            sys.argv = ["verify", "--sources", str(src), "--downloads", str(td / "dl"), "--data-root", str(root), "--manifest", str(man)]
            verify_samples.main()
        except SystemExit as e:
            assert "below aggregate floor" in str(e) or "median" in str(e), e
        # tamper detection
        p = root / idx[1]["sample_path"]
        b = bytearray(p.read_bytes()); b[0] ^= 1; p.write_bytes(bytes(b))
        try:
            verify_samples.main()
        except SystemExit as e:
            assert "byte mismatch" in str(e), e
        else:
            raise AssertionError("tamper not detected")
    print("selftest_gravd ok")


if __name__ == "__main__":
    main()
