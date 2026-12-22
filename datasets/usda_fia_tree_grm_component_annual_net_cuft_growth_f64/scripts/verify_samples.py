#!/usr/bin/env python3
"""Independent verification of the FIA TREE_GRM_COMPONENT GROWCFAL_FOREST float64 samples.

Usage: verify_samples.py <recipe_dir> <data_root>

Re-derives every sample from the local ZIPs with a separate code path
(whole-member read + csv.DictReader + decimal.Decimal -> float(Decimal)
instead of streaming csv.reader + float(text)), applying the same
missing-value policy (blank GROWCFAL_FOREST skipped and counted; anything
else must be a finite decimal with <= 6 decimals, |v| <= 10,000), then
checks bytes, sha256, every index field (min/max from the stored float64
values), the sample-file inventory, manifest totals, the acceptance floors
and non-degeneracy (>= 100 distinct values, no value >= 50% of a sample,
no constant sample, no NaN/inf).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import statistics
import struct
import sys
import tomllib
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

DATASET_ID = "usda_fia_tree_grm_component_annual_net_cuft_growth_f64"
SERIES_ID = "growcfal_forest_f64"
FIELD = "GROWCFAL_FOREST"

errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        errors.append(msg)


def rederive(zpath: Path, state: str, statecd: int) -> tuple[bytes, int, int]:
    member = f"{state}_TREE_GRM_COMPONENT.csv"
    out = bytearray()
    rows = blanks = 0
    with zipfile.ZipFile(zpath) as zf:
        check(zf.namelist() == [member], f"{state}: members {zf.namelist()}")
        text = zf.read(member).decode("utf-8-sig")
    for rec in csv.DictReader(io.StringIO(text, newline="")):
        if None in rec or None in rec.values():
            errors.append(f"{state}: ragged row {rows + 2}")
            continue
        check(Decimal(rec["STATECD"]) == statecd, f"{state}: STATECD {rec['STATECD']}")
        rows += 1
        cell = rec[FIELD].strip()
        if cell == "":
            blanks += 1
            continue
        d = Decimal(cell)
        if not d.is_finite() or d.as_tuple().exponent < -6 or abs(d) > 10000:
            errors.append(f"{state}: invalid {FIELD} {cell!r}")
            continue
        v = float(d)
        check(Decimal(repr(v)) == d, f"{state}: {cell!r} does not round-trip")
        out += struct.pack("<d", v)
    return bytes(out), rows, blanks


def main() -> None:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    download_dir = data_root / "downloads" / DATASET_ID
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"

    states = []
    for line in (recipe_dir / "resources.tsv").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            p = line.split("\t")
            states.append((p[0], int(p[1])))
    check(len(states) == 50, f"resources.tsv has {len(states)} states")

    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_state = {r["state"]: r for r in index}
    check(len(index) == len(states) == len(by_state), f"index rows {len(index)} != states {len(states)}")
    on_disk = sorted(p.name for p in series_dir.iterdir())
    check(on_disk == sorted(f"{s}.bin" for s, _ in states), f"unexpected sample files: {on_disk}")
    check(
        sorted(p.name for p in series_dir.parent.iterdir()) == [SERIES_ID],
        "unexpected series directories",
    )

    total = 0
    sizes = []
    for state, statecd in states:
        row = by_state.get(state)
        if row is None:
            errors.append(f"{state}: missing index row")
            continue
        expect, rows, blanks = rederive(download_dir / f"{state}_TREE_GRM_COMPONENT.zip", state, statecd)
        sample = data_root / row["sample_path"]
        got = sample.read_bytes()
        check(got == expect, f"{state}: sample bytes differ from re-derivation")
        check(len(got) % 8 == 0, f"{state}: size not a multiple of 8")
        n = len(got) // 8
        vals = struct.unpack(f"<{n}d", got)
        check(all(math.isfinite(v) for v in vals), f"{state}: non-finite stored value")
        hist = Counter(vals)
        f32_exact = sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        fixed = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "float_format": "ieee754", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": n,
            "statecd": statecd, "source_rows": rows, "blank_skipped": blanks,
            "min": min(vals), "max": max(vals), "distinct_values": len(hist),
            "zero_share": round(sum(1 for v in vals if v == 0) / n, 6),
            "negative_share": round(sum(1 for v in vals if v < 0) / n, 6),
            "mode_share": round(max(hist.values()) / n, 6),
            "f32_exact_share": round(f32_exact / n, 6),
            "sha256": hashlib.sha256(got).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{state}.bin",
        }
        for k, v in fixed.items():
            check(row.get(k) == v, f"{state}: index {k}={row.get(k)!r} expected {v!r}")
        check(n >= 1000, f"{state}: only {n} values")
        check(len(hist) >= 100, f"{state}: only {len(hist)} distinct values")
        check(max(hist.values()) / n < 0.50, f"{state}: one value fills >= 50%")
        check(min(vals) < max(vals), f"{state}: constant sample")
        total += len(got)
        sizes.append(n)
        print(
            f"verified {state} values={n} blanks={blanks} distinct={len(hist)} "
            f"neg={fixed['negative_share']} f32_exact={fixed['f32_exact_share']}"
        )

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    check(len(prim) == 1, "expected exactly one primary series")
    if prim:
        s = prim[0]
        check(s["sample_count"] == len(index), f"manifest sample_count {s['sample_count']} != {len(index)}")
        check(s["total_size_bytes"] == total, f"manifest total_size_bytes {s['total_size_bytes']} != {total}")
        check(s["numeric_kind"] == "float" and s["bit_width"] == 64, "manifest dtype mismatch")
    check(total <= 1_000_000_000, "primary output above 1 GB")
    check(total >= 10_000, "below aggregate floor")
    if sizes:
        check(statistics.median(sizes) >= 1000, "median sample below 1,000 values")

    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print(
        f"verify_ok samples={len(sizes)} total_bytes={total} min={min(sizes)} "
        f"median={statistics.median(sizes)} max={max(sizes)}"
    )


if __name__ == "__main__":
    main()
