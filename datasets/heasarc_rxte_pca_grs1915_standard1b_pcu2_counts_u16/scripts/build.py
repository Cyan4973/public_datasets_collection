#!/usr/bin/env python3
"""Build the RXTE PCA Standard-1b GRS 1915+105 XeCntPcu2 uint16 samples.

Local only.  For every pinned FS46 file (sources.tsv, sha256 from the
download plan): gzip-decode, locate EXTNAME=XTE_SA, re-check the pinned
Standard-1b regime, and read the XeCntPcu2 column (big-endian int16 + TZERO
32768 = uint16 counts per 0.125 s bin, 1024 bins per 128 s row).

Row policy: a 128 s row whose 1024 PCU2 bins are all 0 or 1 (max <= 1) is
dropped as PCU2 off (high voltage down / no PCU2 data for that whole row: a
live PCU2 records ~2-4 background counts per bin even with the source
Earth-occulted, so P(max <= 1 over 1024 live bins) is negligible).  Zeros
inside partially live rows are kept.
A file with no live row is skipped (pcu2_off).  A sample identical in
content to an earlier sample is skipped (duplicate_content).

One sample per remaining file: the kept rows in stored (time) order,
bins in time order, little-endian uint16.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import gzip
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xte_fits as xf  # noqa: E402

DATASET_ID = "heasarc_rxte_pca_grs1915_standard1b_pcu2_counts_u16"
SERIES = "rxte_pca_grs1915_std1b_xecntpcu2_u16"
PLAUSIBLE_MAX = 5000


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir).resolve()
    dl_dir = data / "downloads" / DATASET_ID / "fs46"
    plan_path = data / "downloads" / DATASET_ID / "download_plan.tsv"
    out_dir = data / "samples" / DATASET_ID / SERIES
    index_path = data / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data / "filtered" / DATASET_ID / "file_stats.json"

    with open(args.sources, newline="", encoding="utf-8") as fh:
        pins = list(csv.DictReader(fh, delimiter="\t"))
    if not plan_path.exists():
        raise SystemExit(f"FATAL missing {plan_path}; run download.sh")
    with plan_path.open(newline="", encoding="utf-8") as fh:
        plan = {r["local_name"]: r for r in csv.DictReader(fh, delimiter="\t")}
    if len(plan) != len(pins):
        raise SystemExit(f"FATAL plan has {len(plan)} rows, sources {len(pins)}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    pins.sort(key=lambda p: (p["obsid"], p["file_name"]))
    seen = {}
    index_rows = []
    skipped = []
    totals = collections.Counter()
    for k, pin in enumerate(pins, 1):
        name = f"{pin['obsid']}_{pin['file_name']}"
        gz = (dl_dir / name).read_bytes()
        if hashlib.sha256(gz).hexdigest() != plan[name]["sha256"]:
            raise SystemExit(f"FATAL sha256 mismatch {name}")
        raw = gzip.decompress(gz)
        hs, kv, ds, dl, _ = xf.find_xte_sa(raw)
        errs = xf.regime_errors(kv, pin["obsid"])
        if errs:
            raise SystemExit(f"FATAL regime {name}: {errs}")
        if int(kv["NAXIS2"]) != int(pin["naxis2"]):
            raise SystemExit(f"FATAL NAXIS2 differs from pin {name}")
        vals = array.array("H")
        rows_kept = rows_off = 0
        times = []
        for t, row in xf.read_rows(raw, kv, ds):
            if max(row) <= 1:
                rows_off += 1
                continue
            rows_kept += 1
            times.append(t)
            vals.extend(row)
        totals["rows_total"] += rows_kept + rows_off
        totals["rows_dropped_pcu2_off"] += rows_off
        if rows_kept == 0:
            skipped.append({"local_name": name, "reason": "pcu2_off", "rows": rows_off})
            continue
        if sys.byteorder != "little":
            vals.byteswap()
        payload = vals.tobytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            skipped.append({"local_name": name, "reason": "duplicate_content", "same_as": seen[digest]})
            continue
        seen[digest] = name
        rel = Path("samples") / DATASET_ID / SERIES / (name.removesuffix(".gz") + ".u16")
        (data / rel).write_bytes(payload)
        n = len(vals)
        counts = collections.Counter(vals)
        dom_val, dom_n = counts.most_common(1)[0]
        zeros = counts.get(0, 0)
        gaps = sum(1 for a, b in zip(times, times[1:]) if b - a > 128.0 + 1e-6)
        mjd0 = xf.mjd_tt(kv, float(kv["TSTART"]))
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES, "sample_path": str(rel),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload), "value_count": n,
            "sample_axes": ["time_bin"], "bin_seconds": 0.125, "bins_per_row": 1024,
            "obsid": pin["obsid"], "proposal": pin["prnb"], "cycle": int(pin["cycle"]),
            "source_file": pin["file_name"], "source_url": pin["url"],
            "object": kv.get("OBJECT", ""), "tstart_met": float(kv["TSTART"]),
            "tstop_met": float(kv["TSTOP"]), "mjd_start_tt": round(mjd0, 6),
            "pca_gain_epoch": xf.gain_epoch(mjd0), "rows_kept": rows_kept,
            "rows_dropped_pcu2_off": rows_off, "row_time_gaps": gaps,
            "min": min(vals), "max": max(vals), "mean": round(sum(vals) / n, 3),
            "zero_fraction": round(zeros / n, 6), "dominant_value": dom_val,
            "dominant_fraction": round(dom_n / n, 6),
            "values_above_5000": sum(c for v, c in counts.items() if v > PLAUSIBLE_MAX),
            "sha256": digest,
        }
        index_rows.append(row)
        totals["values"] += n
        totals["bytes"] += len(payload)
        totals["zeros"] += zeros
        totals["above_5000"] += row["values_above_5000"]
        if k % 500 == 0:
            print(f"built {k}/{len(pins)} samples={len(index_rows)}", flush=True)

    if not index_rows:
        raise SystemExit("FATAL no samples")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    epochs = collections.Counter(r["pca_gain_epoch"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES, "pinned_files": len(pins),
        "samples": len(index_rows), "values": totals["values"], "bytes": totals["bytes"],
        "median_values": sizes[len(sizes) // 2], "min_values": sizes[0], "max_values": sizes[-1],
        "obsids": len({r["obsid"] for r in index_rows}),
        "proposals": len({r["proposal"] for r in index_rows}),
        "rows_total": totals["rows_total"], "rows_dropped_pcu2_off": totals["rows_dropped_pcu2_off"],
        "zero_fraction": round(totals["zeros"] / totals["values"], 6),
        "values_above_5000": totals["above_5000"],
        "max_value": max(r["max"] for r in index_rows),
        "samples_dominant_ge_80pct": sum(1 for r in index_rows if r["dominant_fraction"] >= 0.8),
        "gain_epochs": dict(sorted(epochs.items())),
        "skipped": skipped,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    brief = {k: v for k, v in summary.items() if k != "skipped"}
    brief["skipped"] = dict(collections.Counter(s["reason"] for s in skipped))
    print(json.dumps(brief, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
