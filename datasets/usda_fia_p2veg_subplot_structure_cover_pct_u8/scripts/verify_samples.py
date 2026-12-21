#!/usr/bin/env python3
"""Independent verification of the FIA P2VEG COVER_PCT uint8 samples.

Usage: verify_samples.py <recipe_dir> <data_root>

Re-derives every sample from the local ZIPs with a separate code path
(csv.DictReader + decimal.Decimal instead of csv.reader + float), applying the
same missing-value policy (blank COVER_PCT skipped and counted, anything else
must be an integer 0..100), then checks bytes, sha256, every index field, the
sample-file inventory, manifest totals, the acceptance floors and
non-degeneracy (>= 10 distinct values, no value >= 80% of a sample, no
constant sample).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import statistics
import sys
import tomllib
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

DATASET_ID = "usda_fia_p2veg_subplot_structure_cover_pct_u8"
SERIES_ID = "cover_pct_u8"

errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        errors.append(msg)


def rederive(zpath: Path, state: str, statecd: int) -> tuple[bytes, int, int]:
    member = f"{state}_P2VEG_SUBP_STRUCTURE.csv"
    out = bytearray()
    rows = blanks = 0
    with zipfile.ZipFile(zpath) as zf:
        check(zf.namelist() == [member], f"{state}: members {zf.namelist()}")
        text = zf.read(member).decode("utf-8-sig")
    for rec in csv.DictReader(io.StringIO(text, newline="")):
        check(None not in rec and None not in rec.values(), f"{state}: ragged row {rows + 2}")
        check(int(rec["STATECD"]) == statecd, f"{state}: STATECD {rec['STATECD']}")
        rows += 1
        cell = rec["COVER_PCT"].strip()
        if cell == "":
            blanks += 1
            continue
        d = Decimal(cell)
        if d != d.to_integral_value():
            errors.append(f"{state}: non-integral COVER_PCT {cell!r}")
            continue
        v = int(d)
        if not 0 <= v <= 100:
            errors.append(f"{state}: COVER_PCT {v} out of range")
            continue
        out.append(v)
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
        expect, rows, blanks = rederive(download_dir / f"{state}_P2VEG_SUBP_STRUCTURE.zip", state, statecd)
        sample = data_root / row["sample_path"]
        got = sample.read_bytes()
        check(got == expect, f"{state}: sample bytes differ from re-derivation")
        n = len(got)
        hist = Counter(got)
        fixed = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": n, "value_count": n, "statecd": statecd,
            "source_rows": rows, "blank_skipped": blanks,
            "min": min(got), "max": max(got), "distinct_values": len(hist),
            "zero_share": round(hist.get(0, 0) / n, 6),
            "mode_share": round(max(hist.values()) / n, 6),
            "sha256": hashlib.sha256(got).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{state}.bin",
        }
        for k, v in fixed.items():
            check(row.get(k) == v, f"{state}: index {k}={row.get(k)!r} expected {v!r}")
        check(n >= 1000, f"{state}: only {n} values")
        check(len(hist) >= 10, f"{state}: only {len(hist)} distinct values")
        check(max(hist.values()) / n < 0.80, f"{state}: one value fills >= 80%")
        check(max(got) <= 100, f"{state}: value above 100")
        total += n
        sizes.append(n)
        print(f"verified {state} values={n} blanks={blanks} distinct={len(hist)} zero_share={fixed['zero_share']}")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    check(len(prim) == 1, "expected exactly one primary series")
    if prim:
        s = prim[0]
        check(s["sample_count"] == len(index), f"manifest sample_count {s['sample_count']} != {len(index)}")
        check(s["total_size_bytes"] == total, f"manifest total_size_bytes {s['total_size_bytes']} != {total}")
        check(s["numeric_kind"] == "uint" and s["bit_width"] == 8, "manifest dtype mismatch")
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
