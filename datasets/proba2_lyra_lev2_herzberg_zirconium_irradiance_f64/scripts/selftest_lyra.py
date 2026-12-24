#!/usr/bin/env python3
"""Synthetic self-test for lyra.py and verify_lyra.py.

Builds small LYRA-like FITS files (primary header padded to two blocks with
HISTORY cards so the BINTABLE does NOT start at byte 5760; a time gap; NaN
values with distinct payloads, -0.0 and subnormals in CHANNEL2; one day whose
CHANNEL4 is 30% NaN so the sample policy drops it), then runs the build and
the independent verifier end to end in a temporary data root and checks the
conversion against a struct reference.  Exits non-zero on any mismatch.
"""
import io
import json
import os
import random
import struct
import sys
import tempfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lyra  # noqa: E402
import verify_lyra  # noqa: E402

N_ROWS = 3000


def card(key, value=None, comment=""):
    if value is None:
        s = key.ljust(80)
    else:
        if isinstance(value, str):
            v = ("'" + value.ljust(8) + "'").ljust(20)
        elif isinstance(value, bool):
            v = ("T" if value else "F").rjust(20)
        else:
            v = str(value).rjust(20)
        s = f"{key:<8}= {v} / {comment}"
    return s[:80].ljust(80).encode("ascii")


def block_pad(b, fill=b" "):
    return b + fill * ((-len(b)) % 2880)


def make_fits(fn, date, rows, n_hist):
    prim = [card("SIMPLE", True), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", True),
            card("ORIGIN", "ROB"), card("TELESCOP", "PROBA2"), card("INSTRUME", "LYRA"),
            card("OBS_MODE", "standard"), card("DATE", "2020-07-05"),
            card("DATE-OBS", date + "T00:00:00.009640"), card("LEVEL", "2"),
            card("ALGOR_V", "EDG=2.1  BSDG=1.0"), card("FILENAME", fn)]
    prim += [card("HISTORY synthetic padding card %d" % i) for i in range(n_hist)]
    prim.append(card("END"))
    tab = [card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2), card("NAXIS1", 45),
           card("NAXIS2", len(rows)), card("PCOUNT", 0), card("GCOUNT", 1), card("TFIELDS", 6),
           card("EXTNAME", "IRRAD LEVEL 2")]
    for i, (tt, tf, tu, _) in enumerate(lyra.EXPECTED_COLUMNS, start=1):
        tab += [card(f"TFORM{i}", tf), card(f"TTYPE{i}", tt), card(f"TUNIT{i}", tu)]
    tab.append(card("END"))
    body = b"".join(rows)
    return block_pad(b"".join(prim)) + block_pad(b"".join(tab)) + block_pad(body, b"\0")


def make_rows(rng, ch4_nan_frac):
    rows = []
    ch2_words = []
    t = 0.00964
    for i in range(N_ROWS):
        if i == 1000:
            t += 30.0  # data gap
        if i % 997 == 5:
            w2 = 0x7FF8000000000000 | (i & 0xFFFF)          # NaN with payload
        elif i == 7:
            w2 = 0x8000000000000000                          # -0.0
        elif i == 8:
            w2 = 0x0000000000000003                          # subnormal
        else:
            w2 = struct.unpack(">Q", struct.pack(">d", 0.6964 + rng.random() * 1e-3))[0]
        ch2_words.append(w2)
        ch4 = float("nan") if rng.random() < ch4_nan_frac else 1.5e-4 + rng.random() * 1e-4
        row = (struct.pack(">d", t) + struct.pack(">d", 0.0062 + rng.random() * 1e-5)
               + struct.pack(">Q", w2) + struct.pack(">d", 0.002 + rng.random() * 1e-5)
               + struct.pack(">d", ch4) + b"30000")
        assert len(row) == 45
        rows.append(row)
        t += 0.05
    return rows, ch2_words


def main():
    rng = random.Random(1234)
    lyra.MIN_ROWS = verify_lyra.MIN_ROWS = 1000
    verify_lyra.MIN_SAMPLES = 1
    with tempfile.TemporaryDirectory(prefix="lyra_selftest_") as tmp:
        root = os.path.join(tmp, "data")
        ddir = os.path.join(root, "downloads", lyra.DATASET_ID, "daily")
        os.makedirs(ddir)
        inv_lines = ["date\tfilename\tsize_bytes\tlast_modified\tnaxis2\talgor_v\tfits_date\tsha256"]
        refs = {}
        for date, n_hist, nanf in (("2011-01-15", 40, 0.0), ("2014-07-15", 3, 0.30)):
            fn = f"lyra_{date.replace('-', '')}-000000_lev2_std.fits"
            rows, ch2 = make_rows(rng, nanf)
            blob = make_fits(fn, date, rows, n_hist)
            with open(os.path.join(ddir, fn), "wb") as fh:
                fh.write(blob)
            refs[date] = (blob, ch2)
            inv_lines.append(f"{date}\t{fn}\t{len(blob)}\t-\t{N_ROWS}\tEDG=2.1  BSDG=1.0\t2020-07-05\t-")
        inv = os.path.join(tmp, "files.tsv")
        with open(inv, "w") as fh:
            fh.write("\n".join(inv_lines) + "\n")

        # header end must be derived, not assumed at 5760
        blob, ch2 = refs["2011-01-15"]
        rec = lyra.read_inventory(inv)[0]
        info = lyra.parse_lyra(blob, rec)
        assert info["table_start"] == 2 * 2880 + 2880, info["table_start"]
        le = lyra.extract_column_le(blob, info["table_start"], N_ROWS, 16)
        ref = b"".join(struct.pack("<Q", w) for w in ch2)
        assert le == ref, "strided byte reversal mismatch"
        st = lyra.column_stats(le)
        assert st["nan_count"] == sum(1 for i in range(N_ROWS) if i % 997 == 5), st
        assert lyra.check_time(blob, info)["time_50ms_step_fraction"] > 0.99

        # corrupt layouts must be rejected
        bad = blob.replace(b"'CHANNEL4'", b"'CHANNEL5'")
        try:
            lyra.parse_lyra(bad, rec)
            raise AssertionError("renamed column accepted")
        except ValueError:
            pass
        try:
            lyra.parse_lyra(blob + b"\0" * 2880, rec)
            raise AssertionError("extra block accepted")
        except ValueError:
            pass

        class A:
            pass
        a = A()
        a.inventory = inv
        a.data_root = root
        with redirect_stdout(io.StringIO()):
            lyra.cmd_build(a)
        idx = [json.loads(l) for l in open(os.path.join(root, "index", lyra.DATASET_ID, "samples.jsonl"))]
        keys = sorted((r["series_id"], r["date"]) for r in idx)
        assert keys == [("lyra_ch2_herzberg_irradiance_f64", "2011-01-15"),
                        ("lyra_ch2_herzberg_irradiance_f64", "2014-07-15"),
                        ("lyra_ch4_zirconium_irradiance_f64", "2011-01-15")], keys
        with open(os.path.join(root, "samples", lyra.DATASET_ID,
                               "lyra_ch2_herzberg_irradiance_f64", "20110115.f64"), "rb") as fh:
            assert fh.read() == ref

        man = os.path.join(tmp, "manifest.toml")
        with open(man, "w") as fh:
            fh.write('[[series]]\nid = "lyra_ch2_herzberg_irradiance_f64"\nsample_count = 2\n'
                     f'total_size_bytes = {2 * 8 * N_ROWS}\n'
                     '[[series]]\nid = "lyra_ch4_zirconium_irradiance_f64"\nsample_count = 1\n'
                     f'total_size_bytes = {8 * N_ROWS}\n')
        out = io.StringIO()
        with redirect_stdout(out):
            verify_lyra.main(["--inventory", inv, "--data-root", root, "--manifest", man])
        assert "VERIFY OK" in out.getvalue(), out.getvalue()

        # verifier must catch a tampered sample
        p = os.path.join(root, "samples", lyra.DATASET_ID, "lyra_ch2_herzberg_irradiance_f64", "20110115.f64")
        with open(p, "r+b") as fh:
            fh.seek(800)
            fh.write(b"\x01")
        try:
            with redirect_stdout(io.StringIO()):
                verify_lyra.main(["--inventory", inv, "--data-root", root, "--manifest", man])
            raise AssertionError("tampered sample passed verify")
        except SystemExit as exc:
            assert exc.code == 1
    print("selftest_lyra: OK")


if __name__ == "__main__":
    main()
