#!/usr/bin/env python3
"""Synthetic self-test of the zip/label/table readers (akatsuki_rs.py) and the
independent verifier (verify_akatsuki.py). Run from an empty scratch
directory; everything is written under a fresh temporary directory."""
from __future__ import annotations

import csv
import hashlib
import io
import random
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import akatsuki_rs as ak  # noqa: E402

DS = ak.DATASET_ID
COLS = [  # number, name, start, bytes, format, extra
    (1, "SAMPLE_NUMBER", 1, 5, "I5", {"DATA_TYPE": "ASCII_INTEGER", "UNIT": '"N/A"'}),
    (2, "UTC_TIME", 8, 23, "A23", {"DATA_TYPE": "TIME"}),
    (3, "DAY_OF_YEAR_WITH_FRACTIONS", 33, 14, "F14.10", {"DATA_TYPE": "ASCII_REAL"}),
    (4, "EPHEMERIS_SECONDS", 49, 16, "F16.6", {"DATA_TYPE": "ASCII_REAL"}),
    (5, "DISTANCE", 67, 15, "F15.6", {"DATA_TYPE": "ASCII_REAL"}),
    (6, "TRANSMIT_FREQUENCY_RAMP_REFERENCE_TIME", 84, 23, "A23", {"DATA_TYPE": "TIME"}),
    (7, '"TRANSMIT FREQUENCY - CONSTANT TERM"', 109, 17, "F17.6", {"INVALID_CONSTANT": "-999999999.999999"}),
    (8, '"TRANSMIT FREQUENCY - LINEAR TERM"', 128, 13, "F13.6", {"INVALID_CONSTANT": "-99999.999999"}),
    (9, '"OBSERVED X-BAND ANTENNA FREQUENCY"', 143, 17, "F17.6", {"INVALID_CONSTANT": "-999999999.999999"}),
    (10, '"PREDICTED X-BAND ANTENNA FREQUENCY"', 162, 17, "F17.6", {}),
    (11, "CORRECTION_OF_EARTH_ATMOSPHERE_PROPAGATION", 181, 9, "F9.6", {"INVALID_CONSTANT": "-9.999999"}),
    (12, '"RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT"', 192, 15, "F15.6", {"UNIT": '"HERTZ"'}),
    (13, '"SIGNAL LEVEL X-BAND"', 209, 11, "E11.4", {"INVALID_CONSTANT": "-0.9999E+01"}),
    (14, "DIFFERENTIAL_DOPPLER", 222, 17, "F17.6", {"INVALID_CONSTANT": "-999.999999"}),
    (15, '"SIGMA OBSERVED X-BAND ANTENNA FREQUENCY"', 241, 13, "F13.6", {"INVALID_CONSTANT": "-99999.999999"}),
    (16, '"SIGNAL QUALITY X-BAND"', 256, 6, "F6.1", {"INVALID_CONSTANT": "-999.9"}),
    (17, '"SIGMA SIGNAL LEVEL X-BAND"', 264, 11, "E11.4", {"INVALID_CONSTANT": "-0.9999E+01"}),
]


def make_label(product: str, rows: int, station: str, start: str, stop: str, resid_name=None, resid_extra=None) -> str:
    out = [
        "PDS_VERSION_ID               = PDS3",
        "/* ---- FILE CHARACTERISTICS ---- */",
        f'FILE_NAME                    = "{product}.tab"',
        f"FILE_RECORDS                 = {rows}",
        "RECORD_TYPE                  = FIXED_LENGTH",
        "RECORD_BYTES                 = 276",
        f'^DOPPLER_TABLE               = "{product}.tab"',
        'MISSION_ALIAS_NAME           = {"PLANET-C", "AKATSUKI"}',
        'DATA_SET_ID                  = "VCO-V-RS-3-OCC-V1.0"',
        'INSTRUMENT_HOST_ID           = "VCO"',
        'INSTRUMENT_ID                = "RS"',
        "SOURCE_PRODUCT_ID            = {",
        '                                "U063223100A.DAT",',
        '                                "U063223100A.DAT1"',
        "                               }",
        f"START_TIME                   = {start}",
        f"STOP_TIME                    = {stop}",
        "VCO:SPHERICAL_RADIUS         = 6051.8 <km>",
        f'VCO:GROUND_STATION           = "{station}"',
        'DESCRIPTION                  = "',
        "    This table contains Doppler and signal intensity measurements.",
        '  "',
        "OBJECT                       = DOPPLER_TABLE",
        "  NAME                       = DOPPLER_DATA",
        "  INTERCHANGE_FORMAT         = ASCII",
        "  ROW_BYTES                  = 276",
        f"  ROWS                       = {rows}",
        "  COLUMNS                    = 17",
    ]
    for num, name, sb, nb, fmt, extra in COLS:
        extra = dict(extra)
        if num == 12:
            if resid_name:
                name = resid_name
            extra.update(resid_extra or {})
        extra.setdefault("DATA_TYPE", "ASCII_REAL")
        extra.setdefault("UNIT", '"HERTZ"')
        out += ["  OBJECT                     = COLUMN",
                f"    COLUMN_NUMBER            = {num}",
                f"    NAME                     = {name}"]
        out += [f"    {k:<24} = {v}" for k, v in extra.items()]
        out += [f"    START_BYTE               = {sb}",
                f"    BYTES                    = {nb}",
                f'    FORMAT                   = "{fmt}"',
                '    DESCRIPTION              = "',
                "        Value of `OBSERVED X-BAND ANTENNA FREQUENCY' (column 9) minus",
                "        value (column 10).",
                '      "',
                "  END_OBJECT                 = COLUMN"]
    out += ["END_OBJECT                   = DOPPLER_TABLE", "END", ""]
    return "\r\n".join(out)


def make_table(rows: int, seed: int, bad_row=None, bad_kind=None, invalid_obs_row=None) -> tuple[bytes, list[float]]:
    rng = random.Random(seed)
    buf = io.BytesIO()
    kept = []
    for i in range(rows):
        rec = bytearray(b" " * 274 + b"\r\n")

        def put(sb, nb, text):
            t = text.rjust(nb).encode()
            assert len(t) == nb, (text, nb)
            rec[sb - 1:sb - 1 + nb] = t
        put(1, 5, f"{i + 1:05d}")
        put(8, 23, "2016-03-03T22:31:00.059")
        put(33, 14, "63.9381951273")
        put(49, 16, "510316328.244311")
        put(67, 15, "7422.378433")
        put(84, 23, "2016-03-03T22:18:28.406")
        put(109, 17, "8410932000.000000")
        put(128, 13, "-99999.999999")
        pred16 = 8410595666 * 16 + rng.randrange(16)
        pred_s = f"{pred16 // 16}.{(pred16 % 16) * 62500:06d}"
        k = int(round(600.0 * 65536 * (1 if i % 2 else -1) * rng.random())) + i
        res_s = f"{k / 65536:.6f}"
        from decimal import Decimal
        obs_s = f"{Decimal(pred_s) + Decimal(res_s):.6f}"
        if invalid_obs_row == i:
            obs_s = "-999999999.999999"
        elif bad_row == i and bad_kind == "mismatch":
            obs_s = f"{Decimal(obs_s) + Decimal('0.5'):.6f}"
        put(143, 17, obs_s)
        put(162, 17, pred_s)
        put(181, 9, "-9.999999")
        if bad_row == i and bad_kind == "malformed":
            res_s = "12.34x"
        put(192, 15, res_s)
        put(209, 11, "4.2624e-04" if i % 3 else "-0.9999E+01")
        put(222, 17, "-999.999999")
        put(241, 13, "-99999.999999")
        put(256, 6, "-999.9")
        put(264, 11, "-0.9999E+01")
        buf.write(bytes(rec))
        if invalid_obs_row != i and bad_kind != "malformed":
            kept.append(float(res_s))
    return buf.getvalue(), kept


def run(cmd, expect_ok=True, what=""):
    r = subprocess.run(cmd, capture_output=True, text=True)
    ok = r.returncode == 0
    if ok != expect_ok:
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise SystemExit(f"selftest FAILED: {what} (rc={r.returncode}, expected {'ok' if expect_ok else 'failure'})")
    return r


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="akatsuki_selftest_"))
    data = tmp / "data"
    dl = data / "downloads" / DS
    dl.mkdir(parents=True)
    prods = [
        # volume, product, station, rows, start, stop, selected
        ("vcors_1001", "rs_20160303_223100_udsc64_l2_v10", "UDSC64", 6000, "2016-03-03T22:31:00.059", "2016-03-03T23:42:59.930", "1"),
        ("vcors_1001", "rs_20170321_105115_idsn32_l2_v10", "IDSN32", 1100, "2017-03-21T10:51:15.000", "2017-03-21T11:30:00.000", "0"),
        ("vcors_1002", "rs_20180203_005500_udsc64_l2_v10", "UDSC64", 5200, "2018-02-03T00:55:00.000", "2018-02-03T02:00:00.000", "1"),
    ]
    ptsv = tmp / "products.tsv"
    with ptsv.open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["volume", "product", "station", "file_records", "start_time", "stop_time", "selected"])
        w.writerows(prods)
    expected = {}
    for vol in ("vcors_1001", "vcors_1002"):
        with zipfile.ZipFile(dl / f"{vol}.zip", "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{vol}/aareadme.txt", "readme")
            for v, p, st, n, a, b, s in prods:
                if v != vol:
                    continue
                zf.writestr(f"{vol}/data/l2/{p}.lbl", make_label(p, n, st, a, b))
                tab, kept = make_table(n, seed=n, invalid_obs_row=7 if s == "1" else None)
                zf.writestr(f"{vol}/data/l2/{p}.tab", tab)
                expected[p] = kept
    vtsv = tmp / "volumes.tsv"
    with vtsv.open("w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["volume", "url", "size_bytes", "last_modified", "etag"])
        for vol in ("vcors_1001", "vcors_1002"):
            w.writerow([vol, f"https://example.invalid/{vol}.zip", (dl / f"{vol}.zip").stat().st_size, "", ""])
    with (dl / "SHA256SUMS").open("w") as fh:
        for vol in ("vcors_1001", "vcors_1002"):
            fh.write(f"{hashlib.sha256((dl / f'{vol}.zip').read_bytes()).hexdigest()}  {vol}.zip\n")

    py = [sys.executable, "-I", "-B"]
    main_py = str(HERE / "akatsuki_rs.py")
    ver_py = str(HERE / "verify_akatsuki.py")
    for vol in ("vcors_1001", "vcors_1002"):
        run(py + [main_py, "validate", "--products", str(ptsv), "--volume", vol, "--zip", str(dl / f"{vol}.zip"), "--deep"], what=f"validate {vol}")
    run(py + [main_py, "build", "--repo-root", str(tmp), "--data-dir", str(data), "--products", str(ptsv), "--expect-samples", "2"], what="build")
    sdir = data / "samples" / DS / ak.SERIES_ID
    import struct
    for p, kept in expected.items():
        f = sdir / (p.replace("_l2_v10", "") + ".f64")
        if "idsn32" in p:
            assert not f.exists(), "unselected station emitted"
            continue
        got = struct.unpack(f"<{f.stat().st_size // 8}d", f.read_bytes())
        assert list(got) == kept, f"decoded values differ for {p}"
        assert len(got) == len(kept) and len(kept) == dict((x[1], x[3]) for x in prods)[p] - 1, "invalid-observed row not dropped"
    run(py + [ver_py, "--repo-root", str(tmp), "--data-dir", str(data), "--products", str(ptsv), "--volumes", str(vtsv)], what="verify clean")

    # tamper with one sample: verify must fail
    f = sorted(sdir.glob("*.f64"))[0]
    orig = f.read_bytes()
    f.write_bytes(orig[:-8] + struct.pack("<d", 1.25))
    run(py + [ver_py, "--repo-root", str(tmp), "--data-dir", str(data), "--products", str(ptsv), "--volumes", str(vtsv)], expect_ok=False, what="verify tampered")
    f.write_bytes(orig)

    # negative label/table cases: validate --deep must fail
    def neg(label_kw=None, table_kw=None, what=""):
        zp = tmp / "neg.zip"
        v, p, st, n, a, b, s = prods[0]
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr(f"x/data/l2/{p}.lbl", make_label(p, n, st, a, b, **(label_kw or {})))
            zf.writestr(f"x/data/l2/{p}.tab", make_table(n, seed=1, **(table_kw or {}))[0])
        neg_products = tmp / "neg_products.tsv"
        with neg_products.open("w", newline="") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(["volume", "product", "station", "file_records", "start_time", "stop_time", "selected"])
            w.writerow(prods[0])
        run(py + [main_py, "validate", "--products", str(neg_products), "--volume", v, "--zip", str(zp), "--deep"], expect_ok=False, what=what)

    neg(label_kw={"resid_name": '"RESIDUAL X-BAND FREQUENCY SHIFT"'}, what="renamed residual column")
    neg(label_kw={"resid_extra": {"MISSING_CONSTANT": "-9999.999999"}}, what="residual MISSING_CONSTANT")
    neg(table_kw={"bad_row": 5, "bad_kind": "malformed"}, what="malformed residual")
    neg(table_kw={"bad_row": 9, "bad_kind": "mismatch"}, what="residual != obs - pred")

    # PDS3 parser corner cases
    lab = ak.parse_pds3_label(make_label("p", 3, "UDSC64", "a", "b"))
    assert lab["keys"]["MISSION_ALIAS_NAME"].startswith("{") and lab["keys"]["DESCRIPTION"].strip().startswith("This table")
    assert len(lab["objects"][0]["objects"]) == 17
    print(f"selftest OK ({tmp})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
