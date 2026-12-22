#!/usr/bin/env python3
"""Build float64 GROWCFAL_FOREST samples, one per FIA state TREE_GRM_COMPONENT table.

Usage: build_samples.py <recipe_dir> <data_root>

Local files only. For each of the 50 states in resources.tsv:
  open downloads/<id>/{ST}_TREE_GRM_COMPONENT.zip, read the single CSV
  member, look up GROWCFAL_FOREST by header name, and write one IEEE-754
  binary64 little-endian value per non-blank row, in published row order, to
  samples/<id>/growcfal_forest_f64/{ST}.bin.
Blank cells are skipped and counted. A non-decimal, non-finite or > 6-decimal
cell, a cell whose repr(float) does not round-trip its text, |value| > 10,000,
a row of the wrong width or a foreign STATECD is fatal. A sample with
< 1,000 values, < 100 distinct values or one value filling >= 50% is fatal
(degenerate-state rule; no state is silently dropped).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
import statistics
import struct
import sys
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

DATASET_ID = "usda_fia_tree_grm_component_annual_net_cuft_growth_f64"
SERIES_ID = "growcfal_forest_f64"
FIELD = "GROWCFAL_FOREST"
MAX_PRIMARY_BYTES = 1_000_000_000
EXPECTED_STATES = 50
MIN_VALUES_PER_SAMPLE = 1000
MIN_DISTINCT = 100
MAX_MODE_SHARE = 0.50
MAX_DECIMALS = 6
MAX_ABS = 10_000.0


def read_resources(recipe_dir: Path) -> list[tuple[str, int]]:
    out = []
    for line in (recipe_dir / "resources.tsv").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        out.append((parts[0], int(parts[1])))
    return out


def parse_cell(cell: str, where: str) -> float:
    d = Decimal(cell)
    if not d.is_finite():
        raise SystemExit(f"{where}: non-finite {FIELD} {cell!r}")
    if -d.as_tuple().exponent > MAX_DECIMALS:
        raise SystemExit(f"{where}: {FIELD} {cell!r} has more than {MAX_DECIMALS} decimals")
    v = float(cell)
    if Decimal(repr(v)) != d:
        raise SystemExit(f"{where}: repr(float) does not round-trip {cell!r}")
    if abs(v) > MAX_ABS:
        raise SystemExit(f"{where}: |{FIELD}| {cell!r} > {MAX_ABS}")
    return v


def main() -> None:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    download_dir = data_root / "downloads" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    pinned = (recipe_dir / "scripts" / "pinned_header.txt").read_text(encoding="utf-8").strip().split(",")

    states = read_resources(recipe_dir)
    if len(states) != EXPECTED_STATES:
        raise SystemExit(f"resources.tsv lists {len(states)} states, expected {EXPECTED_STATES}")

    if samples_root.exists():
        shutil.rmtree(samples_root)
    series_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    rows_out = []
    per_state = {}
    total_bytes = 0
    for state, statecd in states:
        zpath = download_dir / f"{state}_TREE_GRM_COMPONENT.zip"
        if not zpath.is_file():
            raise SystemExit(f"missing local download {zpath}; run download.sh first")
        member = f"{state}_TREE_GRM_COMPONENT.csv"
        vals: list[float] = []
        rows = blanks = 0
        kept_by_comp: Counter = Counter()
        blank_by_comp: Counter = Counter()
        with zipfile.ZipFile(zpath) as zf:
            if zf.namelist() != [member]:
                raise SystemExit(f"{zpath.name}: unexpected members {zf.namelist()}")
            with zf.open(member) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                header = [h.strip() for h in next(reader)]
                fi = header.index(FIELD)
                si = header.index("STATECD")
                sci = header.index("SUBP_COMPONENT_AL_FOREST")
                mci = header.index("MICR_COMPONENT_AL_FOREST")
                width = len(header)
                for lineno, rec in enumerate(reader, start=2):
                    if len(rec) != width:
                        raise SystemExit(f"{member}:{lineno}: bad row width {len(rec)}")
                    if int(float(rec[si])) != statecd:
                        raise SystemExit(f"{member}:{lineno}: STATECD {rec[si]} != {statecd}")
                    rows += 1
                    # auxiliary bookkeeping: GRM component of the tree (does not affect bytes)
                    comp = rec[sci].strip() or ("MICR:" + rec[mci].strip() if rec[mci].strip() else "(none)")
                    cell = rec[fi].strip()
                    if not cell:
                        blanks += 1
                        blank_by_comp[comp] += 1
                        continue
                    vals.append(parse_cell(cell, f"{member}:{lineno}"))
                    kept_by_comp[comp] += 1
        n = len(vals)
        if n < MIN_VALUES_PER_SAMPLE:
            raise SystemExit(f"{state}: only {n} values (degenerate-state rule)")
        buf = struct.pack(f"<{n}d", *vals)
        stored = struct.unpack(f"<{n}d", buf)
        hist = Counter(stored)
        mode_share = max(hist.values()) / n
        if len(hist) < MIN_DISTINCT or mode_share >= MAX_MODE_SHARE:
            raise SystemExit(f"{state}: degenerate sample distinct={len(hist)} mode_share={mode_share:.3f}")
        f32_exact = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        out = series_dir / f"{state}.bin"
        out.write_bytes(buf)
        total_bytes += len(buf)
        rel = out.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "float_format": "ieee754",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(buf),
            "value_count": n,
            "state": state,
            "statecd": statecd,
            "source_archive": zpath.name,
            "source_member": member,
            "source_rows": rows,
            "blank_skipped": blanks,
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(hist),
            "zero_share": round(sum(1 for v in stored if v == 0) / n, 6),
            "negative_share": round(sum(1 for v in stored if v < 0) / n, 6),
            "mode_share": round(mode_share, 6),
            "f32_exact_share": round(f32_exact / n, 6),
            "sha256": hashlib.sha256(buf).hexdigest(),
        }
        rows_out.append(row)
        per_state[state] = {
            k: row[k]
            for k in ("source_rows", "blank_skipped", "value_count", "zero_share", "negative_share",
                      "f32_exact_share", "distinct_values", "min", "max")
        }
        per_state[state]["header_matches_pinned"] = header == pinned
        per_state[state]["kept_by_grm_component"] = dict(sorted(kept_by_comp.items()))
        per_state[state]["blank_by_grm_component"] = dict(sorted(blank_by_comp.items()))
        print(
            f"sample {state} values={n} blanks={blanks} distinct={len(hist)} zero={row['zero_share']} "
            f"neg={row['negative_share']} f32_exact={row['f32_exact_share']} min={row['min']} max={row['max']}"
        )

    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total_bytes} exceed cap")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in rows_out]
    total_values = sum(sizes)
    comp_tot: Counter = Counter()
    for st in per_state.values():
        comp_tot.update(st["kept_by_grm_component"])
    stats = {
        "dataset_id": DATASET_ID,
        "sample_count": len(rows_out),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "total_blank_skipped": sum(r["blank_skipped"] for r in rows_out),
        "min_sample_values": min(sizes),
        "median_sample_values": statistics.median(sizes),
        "max_sample_values": max(sizes),
        "overall_f32_exact_share": round(sum(r["f32_exact_share"] * r["value_count"] for r in rows_out) / total_values, 6),
        "overall_negative_share": round(sum(r["negative_share"] * r["value_count"] for r in rows_out) / total_values, 6),
        "states_header_differs_from_pinned": sorted(s for s, v in per_state.items() if not v["header_matches_pinned"]),
        "kept_by_grm_component": dict(sorted(comp_tot.items())),
        "per_state": per_state,
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"build_ok samples={len(rows_out)} total_values={total_values} total_bytes={total_bytes} "
        f"min={min(sizes)} median={statistics.median(sizes)} max={max(sizes)} "
        f"blanks={stats['total_blank_skipped']} f32_exact={stats['overall_f32_exact_share']}"
    )


if __name__ == "__main__":
    main()
