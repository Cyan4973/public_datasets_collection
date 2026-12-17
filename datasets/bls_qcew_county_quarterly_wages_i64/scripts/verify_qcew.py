#!/usr/bin/env python3
"""Independent re-derivation and checks for bls_qcew_county_quarterly_wages_i64.

Does not import the build module. Each county member is read as a whole
buffer (zipfile CRC32-checked), split into lines and parsed line by line with
struct-free int parsing; the expected little-endian int64 bytes are compared
with the emitted sample files. Also checks the index fields, the set of
emitted counties (every county member, and
nothing else), degeneracy, floors and manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import struct
import sys
import tomllib
import zipfile
from collections import Counter
from pathlib import Path

DATASET_ID = "bls_qcew_county_quarterly_wages_i64"
ZIP_NAME = "2024_qtrly_by_area.zip"
ZIP_SIZE = 414158609
EXPECTED_COUNTY_MEMBERS = 3143
NAME_RE = re.compile(r"^2024\.q1-q4\.by_area/2024\.q1-q4 (\d{5}) (.+)\.csv$")
COLS = {"total_qtrly_wages_i64": "total_qtrly_wages", "taxable_qtrly_wages_i64": "taxable_qtrly_wages"}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def is_county(code: str) -> bool:
    return code.isdigit() and code[2:] not in ("000", "999") and code[:2] not in ("72", "78")


def derive(raw: bytes, area: str) -> tuple[dict[str, list[int]], int]:
    lines = raw.decode("utf-8").splitlines()
    header = next(csv.reader([lines[0]]))
    pos = {h: i for i, h in enumerate(header)}
    for k in ("area_fips", "year", "disclosure_code", *COLS.values()):
        if k not in pos:
            fail(f"{area}: header lacks {k}")
    out = {sid: [] for sid in COLS}
    nrows = 0
    for ln in lines[1:]:
        if not ln:
            continue
        cells = next(csv.reader([ln]))
        nrows += 1
        if cells[pos["area_fips"]] != area or cells[pos["year"]] != "2024":
            fail(f"{area}: foreign row {cells[:7]}")
        disc = cells[pos["disclosure_code"]]
        if disc not in ("", "N", "-"):
            fail(f"{area}: unknown disclosure code {disc!r}")
        parsed = {}
        for sid, col in COLS.items():
            s = cells[pos[col]]
            body = s[1:] if s.startswith("-") else s
            if not body or not body.isascii() or not body.isdigit():
                fail(f"{area}: non-integer {col} cell {s!r}")
            parsed[sid] = int(s)
        if disc != "":
            continue
        for sid in COLS:
            out[sid].append(parsed[sid])
    return out, nrows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    zpath = root / "downloads" / DATASET_ID / ZIP_NAME
    if not zpath.is_file() or zpath.stat().st_size != ZIP_SIZE:
        fail(f"missing or wrong-size archive {zpath}")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_key = {}
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "int"), ("bit_width", 64),
                     ("endianness", "little"), ("element_size_bytes", 8)):
            if r.get(k) != v:
                fail(f"index row {r.get('sample_path')}: {k}={r.get(k)!r}")
        if r["series_id"] not in COLS:
            fail(f"unknown series {r['series_id']}")
        key = (r["series_id"], r["area_fips"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r

    expected_emitted = set()
    n_counties = 0
    stats = {sid: {"values": 0, "bytes": 0, "samples": 0, "counts": [], "zero": 0, "big": 0, "mode": Counter()} for sid in COLS}
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            m = NAME_RE.match(info.filename)
            if not m or not is_county(m.group(1)):
                continue
            n_counties += 1
            area = m.group(1)
            derived, nrows = derive(zf.read(info), area)
            expected_emitted.add(area)
            for sid, vals in derived.items():
                r = by_key.get((sid, area))
                if r is None:
                    fail(f"{sid}/{area} missing from index")
                expect = struct.pack(f"<{len(vals)}q", *vals)
                sp = root / r["sample_path"]
                if r["sample_path"] != f"samples/{DATASET_ID}/{sid}/{area}.bin":
                    fail(f"unexpected sample_path {r['sample_path']}")
                got = sp.read_bytes()
                if got != expect:
                    fail(f"{sp}: bytes differ from re-derivation")
                if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(got) or r["rows_in_member"] != nrows:
                    fail(f"{sp}: index counts mismatch")
                if r["min"] != min(vals) or r["max"] != max(vals):
                    fail(f"{sp}: index min/max mismatch")
                if len(set(vals)) < 2:
                    fail(f"{sp}: constant sample")
                if max(vals) <= 0:
                    fail(f"{sp}: no positive wages")
                st = stats[sid]
                st["values"] += len(vals); st["bytes"] += len(got); st["samples"] += 1
                st["counts"].append(len(vals))
                st["zero"] += sum(1 for v in vals if v == 0)
                st["big"] += sum(1 for v in vals if v >= 1 << 32)
                st["mode"].update(vals)
    if n_counties != EXPECTED_COUNTY_MEMBERS:
        fail(f"{n_counties} county members != {EXPECTED_COUNTY_MEMBERS}")
    extra = {a for (_, a) in by_key} - expected_emitted
    if extra:
        fail(f"index has unexpected counties {sorted(extra)[:5]}")
    if len(expected_emitted) != EXPECTED_COUNTY_MEMBERS or len(by_key) != 2 * EXPECTED_COUNTY_MEMBERS:
        fail(f"emitted {len(expected_emitted)} counties / {len(by_key)} index rows, expected all {EXPECTED_COUNTY_MEMBERS} in both series")

    manifest = tomllib.loads(Path(args.manifest).read_text())
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid, st in stats.items():
        ms = mseries.get(sid)
        if ms is None or ms.get("role") != "primary":
            fail(f"manifest lacks primary series {sid}")
        if ms["sample_count"] != st["samples"] or ms["total_size_bytes"] != st["bytes"]:
            fail(f"manifest totals for {sid}: declared {ms['sample_count']}/{ms['total_size_bytes']} realized {st['samples']}/{st['bytes']}")
        med = statistics.median(st["counts"])
        mode_val, mode_n = st["mode"].most_common(1)[0]
        share = mode_n / st["values"]
        if st["values"] < 10000 or med < 1000:
            fail(f"{sid}: below floor values={st['values']} median={med}")
        if share >= 0.8:
            fail(f"{sid}: value {mode_val} fills {share:.2%} of the series")
        print(f"series={sid} samples={st['samples']} values={st['values']} bytes={st['bytes']} "
              f"median_values={med} zero_share={st['zero'] / st['values']:.4f} mode={mode_val} mode_share={share:.4f} "
              f"values_ge_2pow32={st['big']}")
    total = sum(st["bytes"] for st in stats.values())
    if total > 1_000_000_000:
        fail(f"primary bytes {total} exceed 1e9")
    if stats["total_qtrly_wages_i64"]["counts"] != stats["taxable_qtrly_wages_i64"]["counts"]:
        fail("series lengths are not row-aligned")
    print(f"verify ok counties_scanned={n_counties} emitted={len(expected_emitted)} primary_bytes={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
