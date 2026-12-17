#!/usr/bin/env python3
"""BLS QCEW 2024 by-area zip -> per-county int64 total/taxable quarterly wages.

Subcommands:
  selftest                 run the extractor on a synthetic in-memory zip
  validate --zip PATH      structural/semantic check of the downloaded archive
  build --data-root DIR    emit samples + index from the local archive

Pure standard library (zipfile, csv, array). Members are streamed one at a
time; the 4.6 GB of CSV text is never extracted to disk.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import io
import json
import os
import re
import sys
import zipfile
from pathlib import Path

DATASET_ID = "bls_qcew_county_quarterly_wages_i64"
ZIP_NAME = "2024_qtrly_by_area.zip"
ZIP_SIZE = 414158609
# Central directory: offset 413507789, 650,798 bytes, 4,452 entries (no zip64,
# no comment). Its sha256 pins every member name, size and CRC32; zipfile then
# checks each member's CRC32 when it is read.
CD_OFFSET = 413507789
CD_SIZE = 650798
CD_ENTRIES = 4452
CD_SHA256 = "eb75fa3d8f2266c64c2c125133b211efa48fe313aef6c0a6014cfc429c321e7e"
EXPECTED_COUNTY_MEMBERS = 3143
YEAR = "2024"

MEMBER_RE = re.compile(r"^2024\.q1-q4\.by_area/2024\.q1-q4 (\w{5}) (.+)\.csv$")
INT_RE = re.compile(r"^-?[0-9]+$")
HEADER = [
    "area_fips", "own_code", "industry_code", "agglvl_code", "size_code", "year", "qtr",
    "disclosure_code", "area_title", "own_title", "industry_title", "agglvl_title", "size_title",
    "qtrly_estabs_count", "month1_emplvl", "month2_emplvl", "month3_emplvl",
    "total_qtrly_wages", "taxable_qtrly_wages", "qtrly_contributions", "avg_wkly_wage",
    "lq_disclosure_code", "lq_qtrly_estabs_count", "lq_month1_emplvl", "lq_month2_emplvl",
    "lq_month3_emplvl", "lq_total_qtrly_wages", "lq_taxable_qtrly_wages", "lq_qtrly_contributions",
    "lq_avg_wkly_wage", "oty_disclosure_code", "oty_qtrly_estabs_count_chg",
    "oty_qtrly_estabs_count_pct_chg", "oty_month1_emplvl_chg", "oty_month1_emplvl_pct_chg",
    "oty_month2_emplvl_chg", "oty_month2_emplvl_pct_chg", "oty_month3_emplvl_chg",
    "oty_month3_emplvl_pct_chg", "oty_total_qtrly_wages_chg", "oty_total_qtrly_wages_pct_chg",
    "oty_taxable_qtrly_wages_chg", "oty_taxable_qtrly_wages_pct_chg", "oty_qtrly_contributions_chg",
    "oty_qtrly_contributions_pct_chg", "oty_avg_wkly_wage_chg", "oty_avg_wkly_wage_pct_chg",
]
SERIES = [
    ("total_qtrly_wages_i64", "total_qtrly_wages"),
    ("taxable_qtrly_wages_i64", "taxable_qtrly_wages"),
]
KNOWN_DISCLOSURE = {"", "N", "-"}


def classify(area: str) -> str:
    """Area-kind of a by-area member code."""
    if area == "US000":
        return "national"
    if not area.isdigit():
        return "msa_csa_or_us_aggregate"  # Cxxxx MSA/CSA, USCMS/USMSA/USNMS
    if area.endswith("000"):
        return "statewide"
    if area.endswith("999"):
        return "unknown_county"
    if area[:2] in ("72", "78"):
        return "territory_county"
    return "county"


def list_members(zf: zipfile.ZipFile) -> list[tuple[str, str, str, str]]:
    """(member_name, area_code, area_label, kind) for every CSV member, in central-directory order."""
    out = []
    for info in zf.infolist():
        if info.is_dir():
            continue
        m = MEMBER_RE.match(info.filename)
        if not m:
            raise SystemExit(f"unexpected member name: {info.filename!r}")
        out.append((info.filename, m.group(1), m.group(2), classify(m.group(1))))
    return out


def extract_member(fh, area: str) -> dict:
    """Stream one county CSV member; return kept arrays and row accounting.

    Policy: every row's wage cells must be plain decimal integers (fatal
    otherwise). Rows with disclosure_code 'N' (suppressed, published as 0) or
    '-' (zero-establishment quarter placeholder, all fields 0) are dropped from
    BOTH series; rows with an empty disclosure_code are kept in file order.
    """
    text = io.TextIOWrapper(fh, encoding="utf-8", newline="")
    reader = csv.reader(text)
    header = next(reader)
    if header != HEADER:
        raise SystemExit(f"{area}: header mismatch: {header[:20]}")
    i_area, i_year, i_qtr, i_disc, i_size = (HEADER.index(k) for k in ("area_fips", "year", "qtr", "disclosure_code", "size_code"))
    idx = [HEADER.index(col) for _, col in SERIES]
    kept = [array.array("q") for _ in SERIES]
    counts = {"rows": 0, "kept": 0, "dropped_N": 0, "dropped_dash": 0}
    for lineno, row in enumerate(reader, start=2):
        if len(row) != len(HEADER):
            raise SystemExit(f"{area}:{lineno}: {len(row)} columns")
        if row[i_area] != area or row[i_year] != YEAR or row[i_qtr] not in ("1", "2", "3", "4") or row[i_size] != "0":
            raise SystemExit(f"{area}:{lineno}: unexpected key cells {row[:8]}")
        disc = row[i_disc]
        if disc not in KNOWN_DISCLOSURE:
            raise SystemExit(f"{area}:{lineno}: unknown disclosure_code {disc!r}")
        vals = []
        for j in idx:
            cell = row[j]
            if not INT_RE.match(cell):
                raise SystemExit(f"{area}:{lineno}: non-integer wage cell {cell!r} in {HEADER[j]}")
            vals.append(int(cell))
        counts["rows"] += 1
        if disc == "N":
            counts["dropped_N"] += 1
            continue
        if disc == "-":
            counts["dropped_dash"] += 1
            continue
        counts["kept"] += 1
        for a, v in zip(kept, vals):
            a.append(v)
    return {"arrays": kept, "counts": counts}


def to_le_bytes(a: array.array) -> bytes:
    b = array.array("q", a)
    if sys.byteorder != "little":
        b.byteswap()
    return b.tobytes()


def cmd_validate(args) -> int:
    path = Path(args.zip)
    size = path.stat().st_size
    if size != ZIP_SIZE:
        raise SystemExit(f"size {size} != pinned {ZIP_SIZE}")
    with path.open("rb") as f:
        f.seek(ZIP_SIZE - 22)
        eocd = f.read(22)
        if eocd[:4] != b"PK\x05\x06":
            raise SystemExit("end-of-central-directory record not at expected offset")
        f.seek(CD_OFFSET)
        cd = f.read(CD_SIZE)
        f.seek(0)
        if f.read(4) != b"PK\x03\x04":
            raise SystemExit("not a zip (no local header at offset 0)")
    if hashlib.sha256(cd).hexdigest() != CD_SHA256:
        raise SystemExit("central directory sha256 mismatch (archive was re-published?)")
    with zipfile.ZipFile(path) as zf:
        if len(zf.infolist()) != CD_ENTRIES:
            raise SystemExit(f"{len(zf.infolist())} entries != {CD_ENTRIES}")
        members = list_members(zf)
        counties = [m for m in members if m[3] == "county"]
        if len(counties) != EXPECTED_COUNTY_MEMBERS:
            raise SystemExit(f"{len(counties)} county members != {EXPECTED_COUNTY_MEMBERS}")
        # semantic spot check: first, middle and last county members parse fully
        for name, area, _, _ in (counties[0], counties[len(counties) // 2], counties[-1]):
            with zf.open(name) as fh:
                res = extract_member(fh, area)
            if res["counts"]["kept"] == 0 or max(res["arrays"][0]) <= 0:
                raise SystemExit(f"{name}: no positive disclosed wages")
            print(f"spot_check member={name!r} rows={res['counts']['rows']} kept={res['counts']['kept']}")
    print(f"validated zip={path} size={size} entries={CD_ENTRIES} county_members={len(counties)} cd_sha256=ok")
    return 0


def cmd_build(args) -> int:
    root = Path(args.data_root)
    zpath = root / "downloads" / DATASET_ID / ZIP_NAME
    sdir = root / "samples" / DATASET_ID
    idir = root / "index" / DATASET_ID
    idir.mkdir(parents=True, exist_ok=True)
    for sid, _ in SERIES:
        (sdir / sid).mkdir(parents=True, exist_ok=True)
    report = {"excluded_by_kind": {}, "county_rows": [], "emitted": 0}
    rows_out = []
    totals = {sid: [0, 0, 0] for sid, _ in SERIES}  # samples, bytes, values
    with zipfile.ZipFile(zpath) as zf:
        members = list_members(zf)
        counties = [m for m in members if m[3] == "county"]
        if len(counties) != EXPECTED_COUNTY_MEMBERS:
            raise SystemExit(f"{len(counties)} county members != {EXPECTED_COUNTY_MEMBERS}")
        for _, _, _, kind in members:
            if kind != "county":
                report["excluded_by_kind"][kind] = report["excluded_by_kind"].get(kind, 0) + 1
        for n, (name, area, label, _) in enumerate(counties, 1):
            with zf.open(name) as fh:  # CRC32 checked by zipfile at EOF
                res = extract_member(fh, area)
            c = res["counts"]
            if c["kept"] == 0:
                raise SystemExit(f"{area} has no disclosed rows")
            report["county_rows"].append({"area_fips": area, "area_title": label, **c})
            report["emitted"] += 1
            for (sid, col), arr in zip(SERIES, res["arrays"]):
                rel = f"samples/{DATASET_ID}/{sid}/{area}.bin"
                data = to_le_bytes(arr)
                tmp = root / (rel + ".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, root / rel)
                lo, hi = min(arr), max(arr)
                rows_out.append({
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "int", "bit_width": 64, "endianness": "little",
                    "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(arr),
                    "source_member": name, "source_field": col, "area_fips": area, "area_title": label,
                    "rows_in_member": c["rows"], "rows_dropped_disclosure_N": c["dropped_N"],
                    "rows_dropped_disclosure_dash": c["dropped_dash"],
                    "min": lo, "max": hi, "zero_count": sum(1 for v in arr if v == 0),
                    "values_ge_2pow32": sum(1 for v in arr if v >= 1 << 32),
                })
                t = totals[sid]
                t[0] += 1; t[1] += len(data); t[2] += len(arr)
            if n % 250 == 0:
                print(f"progress {n}/{len(counties)} emitted={report['emitted']}", flush=True)
    with (idir / "samples.jsonl").open("w") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    report["series_totals"] = {sid: {"sample_count": t[0], "total_size_bytes": t[1], "value_count": t[2]} for sid, t in totals.items()}
    (idir / "build_report.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    print(f"excluded_by_kind={report['excluded_by_kind']}  emitted_counties={report['emitted']}")
    for sid, t in totals.items():
        print(f"series={sid} sample_count={t[0]} total_size_bytes={t[1]} value_count={t[2]}")
    if report["emitted"] == 0:
        raise SystemExit("no samples emitted")
    return 0


def _synthetic_zip() -> bytes:
    def row(area, own, ind, qtr, disc, tot, tax):
        r = ["0"] * len(HEADER)
        r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7] = area, own, ind, "70", "0", YEAR, str(qtr), disc
        r[8] = "Somewhere, Nowhere"
        r[17], r[18] = tot, tax
        return r

    def member(rows):
        s = io.StringIO()
        w = csv.writer(s, lineterminator="\r\n")
        w.writerow(HEADER)
        for r in rows:
            w.writerow(r)
        return s.getvalue().encode()

    county = [row("99001", "0", "10", q, "", str(5_000_000_000 + q), str(40 - q)) for q in (1, 2, 3, 4)]
    county += [row("99001", "5", "101", 1, "N", "0", "0"), row("99001", "5", "1022", 2, "-", "0", "0")]
    county += [row("99001", "1", "10", q, "", str(1000 * q), "0") for q in (1, 2, 3, 4)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("2024.q1-q4.by_area/", b"")
        zf.writestr("2024.q1-q4.by_area/2024.q1-q4 99000 Nowhere -- Statewide.csv", member([row("99000", "0", "10", 1, "", "1", "1")]))
        zf.writestr("2024.q1-q4.by_area/2024.q1-q4 99001 Somewhere, Nowhere.csv", member(county))
        zf.writestr("2024.q1-q4.by_area/2024.q1-q4 C1234 Metro, NW MSA.csv", member([row("C1234", "0", "10", 1, "", "1", "1")]))
        zf.writestr("2024.q1-q4.by_area/2024.q1-q4 99999 Unknown Or Undefined, Nowhere.csv", member([row("99999", "0", "10", 1, "", "1", "1")]))
        zf.writestr("2024.q1-q4.by_area/2024.q1-q4 72001 Adjuntas Municipio, Puerto Rico.csv", member([row("72001", "0", "10", 1, "", "1", "1")]))
        zf.writestr("2024.q1-q4.by_area/2024.q1-q4 99003 Blank, Nowhere.csv", member([row("99003", "0", "10", 1, "", "", "1")]))
    return buf.getvalue()


def cmd_selftest(_args) -> int:
    with zipfile.ZipFile(io.BytesIO(_synthetic_zip())) as zf:
        members = list_members(zf)
        kinds = {m[1]: m[3] for m in members}
        assert kinds == {"99000": "statewide", "99001": "county", "C1234": "msa_csa_or_us_aggregate",
                         "99999": "unknown_county", "72001": "territory_county", "99003": "county"}, kinds
        with zf.open("2024.q1-q4.by_area/2024.q1-q4 99001 Somewhere, Nowhere.csv") as fh:
            res = extract_member(fh, "99001")
        tot, tax = res["arrays"]
        assert list(tot) == [5_000_000_001, 5_000_000_002, 5_000_000_003, 5_000_000_004, 1000, 2000, 3000, 4000], list(tot)
        assert list(tax) == [39, 38, 37, 36, 0, 0, 0, 0], list(tax)
        assert res["counts"] == {"rows": 10, "kept": 8, "dropped_N": 1, "dropped_dash": 1}, res["counts"]
        raw = to_le_bytes(tot)
        assert raw[:8] == (5_000_000_001).to_bytes(8, "little", signed=True)
        try:
            with zf.open("2024.q1-q4.by_area/2024.q1-q4 99003 Blank, Nowhere.csv") as fh:
                extract_member(fh, "99003")
        except SystemExit as e:
            assert "non-integer" in str(e), e
        else:
            raise AssertionError("blank wage cell was not rejected")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("validate"); v.add_argument("--zip", required=True)
    b = sub.add_parser("build"); b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
