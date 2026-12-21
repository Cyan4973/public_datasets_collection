#!/usr/bin/env python3
"""Build uint8 COVER_PCT samples, one per FIA state P2VEG_SUBP_STRUCTURE table.

Usage: build_samples.py <recipe_dir> <data_root>

Local files only. For each of the 50 states in resources.tsv:
  open downloads/<id>/{ST}_P2VEG_SUBP_STRUCTURE.zip, read the single CSV
  member, look up COVER_PCT by header name, and write one byte per non-blank
  row in published row order to samples/<id>/cover_pct_u8/{ST}.bin.
Blank COVER_PCT cells are skipped and counted; a non-integral value, a value
outside 0..100, or a row of the wrong width is fatal.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
import statistics
import sys
import zipfile
from pathlib import Path

DATASET_ID = "usda_fia_p2veg_subplot_structure_cover_pct_u8"
SERIES_ID = "cover_pct_u8"
MAX_PRIMARY_BYTES = 1_000_000_000
EXPECTED_STATES = 50
MIN_VALUES_PER_SAMPLE = 1000
MAX_FILL_SHARE = 0.80
MIN_DISTINCT = 10


def read_resources(recipe_dir: Path) -> list[tuple[str, int]]:
    out = []
    for line in (recipe_dir / "resources.tsv").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        out.append((parts[0], int(parts[1])))
    return out


FULL_BLOCK = {"1", "2", "3", "4", "5"}


def summarize_groups(groups: dict, layer_rows: dict, habit_rows: dict) -> dict:
    """Classify (PLT_CN, SUBP, CONDID, GROWTH_HABIT_CD) groups by the LAYER codes present."""
    classes: dict[str, dict] = {}
    noncontiguous = 0
    for (_plt, _subp, _cond, habit), (layers, vals, zeros, first, last, nrows, years) in groups.items():
        if last - first + 1 != nrows:
            noncontiguous += 1
        if layers == FULL_BLOCK:
            cls = "complete_layers_1_5"
        elif layers == {"5"}:
            cls = "layer5_only"
        elif layers == {"1"}:
            cls = "layer1_only"
        else:
            cls = "other_partial"
        c = classes.setdefault(cls, {"groups": 0, "values": 0, "zeros": 0, "by_habit": {}})
        c["groups"] += 1
        c["values"] += vals
        c["zeros"] += zeros
        h = c["by_habit"].setdefault(habit, {"values": 0, "zeros": 0, "invyr_min": None, "invyr_max": None})
        h["values"] += vals
        h["zeros"] += zeros
        ys = sorted(int(y) for y in years if y)
        if ys:
            h["invyr_min"] = ys[0] if h["invyr_min"] is None else min(h["invyr_min"], ys[0])
            h["invyr_max"] = ys[-1] if h["invyr_max"] is None else max(h["invyr_max"], ys[-1])
    return {
        "rows_by_layer": dict(sorted(layer_rows.items())),
        "rows_by_growth_habit": dict(sorted(habit_rows.items())),
        "group_key": "PLT_CN,SUBP,CONDID,GROWTH_HABIT_CD",
        "groups_total": len(groups),
        "groups_noncontiguous_in_file": noncontiguous,
        "group_classes": dict(sorted(classes.items())),
        "values_in_layer5_only_groups": classes.get("layer5_only", {}).get("values", 0),
    }


def main() -> None:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    download_dir = data_root / "downloads" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID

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
        zpath = download_dir / f"{state}_P2VEG_SUBP_STRUCTURE.zip"
        if not zpath.is_file():
            raise SystemExit(f"missing local download {zpath}; run download.sh first")
        member = f"{state}_P2VEG_SUBP_STRUCTURE.csv"
        buf = bytearray()
        rows = 0
        blanks = 0
        hist = [0] * 101
        with zipfile.ZipFile(zpath) as zf:
            if zf.namelist() != [member]:
                raise SystemExit(f"{zpath.name}: unexpected members {zf.namelist()}")
            with zf.open(member) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                header = [h.strip() for h in next(reader)]
                ci = header.index("COVER_PCT")
                si = header.index("STATECD")
                gi = [header.index(c) for c in ("PLT_CN", "SUBP", "CONDID", "GROWTH_HABIT_CD")]
                li = header.index("LAYER")
                hi = header.index("GROWTH_HABIT_CD")
                yi = header.index("INVYR")
                # auxiliary structure bookkeeping (does not affect sample bytes)
                layer_rows: dict[str, int] = {}
                habit_rows: dict[str, int] = {}
                groups: dict[tuple, list] = {}
                width = len(header)
                for lineno, rec in enumerate(reader, start=2):
                    if len(rec) != width:
                        raise SystemExit(f"{member}:{lineno}: bad row width {len(rec)}")
                    if int(rec[si]) != statecd:
                        raise SystemExit(f"{member}:{lineno}: STATECD {rec[si]} != {statecd}")
                    rows += 1
                    lay = rec[li].strip()
                    hab = rec[hi].strip()
                    layer_rows[lay] = layer_rows.get(lay, 0) + 1
                    habit_rows[hab] = habit_rows.get(hab, 0) + 1
                    g = groups.get(key := tuple(rec[j].strip() for j in gi))
                    if g is None:
                        # [layers, values, zeros, first_row, last_row, rows, years]
                        g = groups[key] = [set(), 0, 0, rows, rows, 0, set()]
                    g[0].add(lay)
                    g[4] = rows
                    g[5] += 1
                    g[6].add(rec[yi].strip())
                    cell = rec[ci].strip()
                    if not cell:
                        blanks += 1
                        continue
                    fval = float(cell)
                    ival = int(fval)
                    if fval != ival:
                        raise SystemExit(f"{member}:{lineno}: non-integral COVER_PCT {cell!r}")
                    if not 0 <= ival <= 100:
                        raise SystemExit(f"{member}:{lineno}: COVER_PCT {ival} outside 0..100")
                    buf.append(ival)
                    hist[ival] += 1
                    g[1] += 1
                    if ival == 0:
                        g[2] += 1
        n = len(buf)
        structure = summarize_groups(groups, layer_rows, habit_rows)
        if n < MIN_VALUES_PER_SAMPLE:
            raise SystemExit(f"{state}: only {n} values")
        distinct = sum(1 for h in hist if h)
        mode_share = max(hist) / n
        if distinct < MIN_DISTINCT or mode_share >= MAX_FILL_SHARE:
            raise SystemExit(f"{state}: degenerate sample distinct={distinct} mode_share={mode_share:.3f}")
        out = series_dir / f"{state}.bin"
        out.write_bytes(bytes(buf))
        total_bytes += n
        rel = out.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "state": state,
            "statecd": statecd,
            "source_archive": zpath.name,
            "source_member": member,
            "source_rows": rows,
            "blank_skipped": blanks,
            "min": min(i for i, h in enumerate(hist) if h),
            "max": max(i for i, h in enumerate(hist) if h),
            "distinct_values": distinct,
            "zero_share": round(hist[0] / n, 6),
            "mode_share": round(mode_share, 6),
            "sha256": hashlib.sha256(buf).hexdigest(),
        }
        rows_out.append(row)
        per_state[state] = {k: row[k] for k in ("source_rows", "blank_skipped", "value_count", "zero_share", "distinct_values")}
        per_state[state]["structure"] = structure
        print(f"sample {state} values={n} blanks={blanks} zero_share={row['zero_share']} distinct={distinct}")

    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total_bytes} exceed cap")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in rows_out]
    stats = {
        "dataset_id": DATASET_ID,
        "sample_count": len(rows_out),
        "total_values": total_bytes,
        "total_size_bytes": total_bytes,
        "total_blank_skipped": sum(r["blank_skipped"] for r in rows_out),
        "min_sample_values": min(sizes),
        "median_sample_values": statistics.median(sizes),
        "max_sample_values": max(sizes),
        "per_state": per_state,
    }
    agg: dict[str, int] = {}
    for st in per_state.values():
        for cls, c in st["structure"]["group_classes"].items():
            agg[cls] = agg.get(cls, 0) + c["values"]
    stats["values_by_group_class"] = dict(sorted(agg.items()))
    stats["states_with_growth_habit"] = {}
    for st in per_state.values():
        for hab in st["structure"]["rows_by_growth_habit"]:
            stats["states_with_growth_habit"][hab] = stats["states_with_growth_habit"].get(hab, 0) + 1
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"build_ok samples={len(rows_out)} total_bytes={total_bytes} "
        f"min={min(sizes)} median={statistics.median(sizes)} max={max(sizes)} "
        f"blanks={stats['total_blank_skipped']}"
    )


if __name__ == "__main__":
    main()
