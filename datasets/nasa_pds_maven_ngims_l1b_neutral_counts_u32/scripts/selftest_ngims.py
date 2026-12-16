#!/usr/bin/env python3
"""Synthetic self-test of the NGIMS L1B decoders (ngims.py and verify_ngims.py).

Builds small CSVs in the exact L1B layout in a temporary directory and checks:
uint32 little-endian output in file order (csn and osnb interleaved), blank
COUNTS dropped, values above 65535 and up to 2^32-1 preserved, whole-file
exclusion on a multiplier/filament/mode change, and fatal errors on
non-integral, negative or > uint32 COUNTS, wrong field and record counts.
"""
import contextlib
import io
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ngims  # noqa: E402
import verify_ngims  # noqa: E402


def make_row(mode, mult, fil, mass, counts):
    f = ["2016-02-01T02:56:49", "1454295409.380000", "   507567363.85", "  507567363.850",
         "4692.854012", "18712", "187120006002001", "2606", mode, mult, fil, "65.350815", mass,
         counts] + ["0.000000"] * 21 + ["TSU"]
    assert len(f) == 36
    return ",".join(f).encode()


def make_csv(rows):
    return ngims.HEADER + b"".join(r + b"\r\n" for r in rows)


def inv_row(name, nrec):
    return {"file": name, "tid": 18712, "records": nrec, "header_bytes": len(ngims.HEADER),
            "dir": "2016/02", "size_bytes": 0, "inv_pos": 0, "start_utc": "", "stop_utc": ""}


def expect(exc, fn, *args):
    try:
        fn(*args)
    except exc:
        return
    raise AssertionError(f"expected {exc.__name__}")


def main():
    assert len(ngims.HEADER) == 276, len(ngims.HEADER)
    vals = [(i * 7919 + (i % 13) * 104729) % 400000 for i in range(1500)]
    vals[3] = 0
    vals[4] = 4294967295
    vals[5] = 65536
    rows = []
    for i, v in enumerate(vals):
        mode = "osnb" if (i // 30) % 2 == 0 else "csn"
        rows.append(make_row(mode, "2", "2", str(2 + i % 44), str(v)))
    rows.insert(10, make_row("csn", "2", "2", "1.450000e+01", ""))  # blank COUNTS: dropped
    raw = make_csv(rows)
    inv = inv_row("syn.csv", len(rows))
    payload, st = ngims.decode_csv(raw, inv)
    assert payload == struct.pack(f"<{len(vals)}I", *vals), "ngims payload mismatch"
    assert st["blank_counts_rows"] == 1 and st["kept"] == len(vals)
    assert st["max"] == 4294967295 and st["min"] == 0

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "syn.csv"
        p.write_bytes(raw)
        vrow = {k: str(v) for k, v in inv.items()}
        status, got, info = verify_ngims.parse_source(p, vrow)
        assert status == "ok" and got == vals and info["blank"] == 1, "verify parse mismatch"

        # multiplier change anywhere -> whole file excluded by both decoders
        for bad in (make_row("osnb", "1", "2", "28", "5"), make_row("osnb", "2", "1", "28", "5"),
                    make_row("osion", "2", "2", "32", "5")):
            r2 = rows[:]
            r2[700] = bad
            raw2 = make_csv(r2)
            expect(ngims.ExcludedFile, ngims.decode_csv, raw2, inv)
            p.write_bytes(raw2)
            assert verify_ngims.parse_source(p, vrow)[0] == "excluded"

    # high-altitude (non-periapsis) pass: fatal in both decoders
    hi = []
    for r in rows:
        f = r.split(b",")
        f[ngims.COLUMNS.index("alt_iau")] = b"4300.500000"
        hi.append(b",".join(f))
    expect(ngims.RecipeError, ngims.decode_csv, make_csv(hi), inv)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "hi.csv"
        p.write_bytes(make_csv(hi))
        with contextlib.redirect_stderr(io.StringIO()):  # silence the expected VERIFY FAIL
            expect(SystemExit, verify_ngims.parse_source, p, {k: str(v) for k, v in inv.items()})
    assert st["min_alt_km"] == 0.0

    for badc in (b"12.0", b"-3", b"1e3", b"4294967296", b" 12"):
        r2 = rows[:]
        r2[20] = make_row("csn", "2", "2", "28", badc.decode())
        expect(ngims.RecipeError, ngims.decode_csv, make_csv(r2), inv)
    expect(ngims.RecipeError, ngims.decode_csv, make_csv(rows[:-1]), inv)          # record count
    expect(ngims.RecipeError, ngims.decode_csv, make_csv(rows[:-1] + [rows[-1] + b",x"]), inv)
    expect(ngims.RecipeError, ngims.decode_csv, raw.replace(b"counts", b"cnts", 1), inv)
    assert ngims.sample_name({"file": "mvn_ngi_l1b_osnb-18712_20160201T013651_v09_r01.csv"}) == \
        "mvn_ngi_l1b_osnb-18712_20160201T013651.u32"
    print("selftest ok")


if __name__ == "__main__":
    main()
