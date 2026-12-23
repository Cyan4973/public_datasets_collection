#!/usr/bin/env python3
"""Independent re-derivation and checks for the MVK DCP-rev elevation recipe.

Re-implements (does not import) the build rules: the JSON is re-parsed with
Decimal floats (then rounded once to binary64), quality codes are decoded
bit-wise, the 0.01 ft lattice test uses exact rational arithmetic, and every
sample must be byte-identical to the re-derived array. Also checks the index,
manifest counts, non-degeneracy and the floors.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import struct
import sys
import tomllib
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

DATASET_ID = "usace_cwms_mvk_hourly_water_surface_elevation_m_f64"
SERIES_ID = "water_surface_elevation_m_f64"
SLOTS = 73800                          # build window 2017-08-01T00Z .. 2025-12-31T23Z
KEEP_FROM_MS = 1501545600000           # 2017-08-01T00:00:00Z; earlier rows are validated, not emitted
LATTICE = Fraction(3048, 1000000)      # 0.01 ft = 0.003048 m exactly
TOL = Fraction(1, 10000)
START_MS, STOP_MS = 1451606400000, 1767225599000


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", flush=True)
    sys.exit(1)


def fname(location: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", location).strip("_")


def rederive(path: Path) -> tuple[str, list[float]]:
    doc = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    if doc.get("units") != "m" or doc.get("office-id") != "MVK" or doc.get("interval") != "PT1H":
        fail(f"{path.name}: unexpected units/office/interval")
    if doc.get("total") != len(doc["values"]) or "next-page" in doc:
        fail(f"{path.name}: response is not one complete page")
    vals: list[float] = []
    last = -1
    for t, x, q in doc["values"]:
        if not (START_MS <= t <= STOP_MS) or t % 3600000 or t <= last:
            fail(f"{path.name}: bad timestamp {t}")
        last = t
        if t < KEEP_FROM_MS or x is None:
            continue
        bits = q % (1 << 32)
        missing = (bits >> 2) & 1
        rejected = (bits >> 4) & 1
        if missing or rejected:
            continue
        v = float(x)
        if math.isnan(v) or math.isinf(v):
            continue
        vals.append(v)
    if not vals:
        return "no_values", vals
    n = len(vals)
    on = 0
    for v in vals:
        k = Fraction(v) / LATTICE
        if abs(k - round(k)) < TOL:
            on += 1
    distinct = {}
    for v in vals:
        distinct[v] = distinct.get(v, 0) + 1
    mode = max(distinct.values())
    if 2 * n < SLOTS:
        return "incomplete", vals
    if min(vals) < -50.0 or max(vals) > 1000.0:
        return "out_of_range", vals
    if 100 * on < 97 * n:
        return "off_lattice", vals
    if len(distinct) < 50 or 2 * mode > n:
        return "degenerate", vals
    return "accepted", vals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)

    lines = (recipe / "locations.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    locs = [dict(zip(head, l.split("\t")))["location"] for l in lines[1:] if l.strip()]

    idx_path = data / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample paths in index")

    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.glob("*")}

    expected_pins = {}
    pin_file = recipe / "expected_samples.tsv"
    if pin_file.is_file():
        for l in pin_file.read_text(encoding="utf-8").splitlines()[1:]:
            if l.strip():
                name, count, digest = l.split("\t")[:3]
                expected_pins[name] = (int(count), digest)

    accepted = []
    tally: dict[str, int] = {}
    for loc in locs:
        src = data / "downloads" / DATASET_ID / "timeseries" / f"{fname(loc)}.json"
        if not src.is_file():
            tally["missing_download"] = tally.get("missing_download", 0) + 1
            continue
        status, vals = rederive(src)
        tally[status] = tally.get(status, 0) + 1
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{fname(loc)}.bin"
        if status != "accepted":
            if rel in by_path or rel in on_disk:
                fail(f"{loc}: rejected ({status}) but sample present")
            continue
        if rel not in by_path:
            fail(f"{loc}: accepted but missing from index")
        blob = (data / rel).read_bytes()
        want = b"".join(struct.pack("<d", v) for v in vals)
        if blob != want:
            fail(f"{loc}: sample bytes differ from independent re-derivation")
        row = by_path[rel]
        digest = hashlib.sha256(blob).hexdigest()
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "float_format": "ieee754", "sample_size_bytes": len(blob),
            "value_count": len(vals), "sha256": digest,
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{loc}: index field {k}={row.get(k)!r}, expected {v!r}")
        if row.get("min") != min(vals) or row.get("max") != max(vals):
            fail(f"{loc}: index min/max mismatch")
        if len(set(vals)) < 2 or statistics.pstdev(vals[:20000]) == 0:
            fail(f"{loc}: constant series")
        if expected_pins:
            pin = expected_pins.get(fname(loc) + ".bin")
            if pin is None or pin != (len(vals), digest):
                fail(f"{loc}: differs from expected_samples.tsv pin (upstream revision drift?)")
        accepted.append((rel, len(vals), len(blob)))

    if {a[0] for a in accepted} != set(by_path) or set(by_path) != on_disk:
        fail("index, sample directory and accepted set disagree")
    if expected_pins and len(expected_pins) != len(accepted):
        fail("accepted sample count differs from expected_samples.tsv")

    n = len(accepted)
    values = sum(a[1] for a in accepted)
    size = sum(a[2] for a in accepted)
    med = statistics.median(a[1] for a in accepted) if accepted else 0
    if n < 50:
        fail(f"only {n} samples")
    if values < 10000 or med < 1000:
        fail(f"floors not met: values={values} median={med}")
    if size > 1_000_000_000:
        fail("primary output exceeds 1 GB")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != n or series[0]["total_size_bytes"] != size:
        fail(f"manifest counts {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {n}/{size}")
    print(f"verify ok: samples={n} values={values} bytes={size} median_values={med} "
          f"decisions={tally} pins={'checked' if expected_pins else 'absent'}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
