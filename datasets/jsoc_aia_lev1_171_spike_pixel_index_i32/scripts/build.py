#!/usr/bin/env python3
"""Build the AIA 171 A spike pixel-address samples from local spikes.fits files.

For every pinned record (sources.tsv) that download.sh fetched and validated
(fetch_status.tsv status ok, SHA-256 matching the receipt), decode the
RICE_1 tile-compressed NSPIKES x 3 int32 image, apply the shared record policy
to row 0 and write row 0 (linear CCD pixel addresses y*4096+x, stored order)
as one raw little-endian int32 sample. Rows 1-2 (original and replacement DN)
are decoded for validation only and not emitted. Writes the sample index and
a build report. Local files only.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aia_spikes  # noqa: E402

DATASET_ID = "jsoc_aia_lev1_171_spike_pixel_index_i32"
SERIES_ID = "spike_pixel_index_i32"


def tag(t_rec: str) -> str:
    return t_rec.replace("-", "").replace(":", "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    pins = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    status = {r["t_rec"]: r for r in csv.DictReader(
        open(data / "downloads" / DATASET_ID / "fetch_status.tsv", newline=""), delimiter="\t")}
    fits_dir = data / "downloads" / DATASET_ID / "fits"
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    rows_out = []
    skipped = {}
    total_bytes = 0
    for p in pins:
        t = p["t_rec"]
        st = status.get(t)
        f = fits_dir / f"aia171_{tag(t)}.fits"
        if st is None or st["status"] != "ok" or not f.is_file():
            skipped[t] = "not_fetched"
            print(f"skip {t} not_fetched ({st['detail'] if st else 'no receipt'})")
            continue
        blob = f.read_bytes()
        sha = hashlib.sha256(blob).hexdigest()
        if sha != st["sha256"] or len(blob) != int(st["size_bytes"]):
            raise SystemExit(f"{f}: differs from the download receipt")
        try:
            rows, n, _ = aia_spikes.decode_spikes(blob)
        except aia_spikes.FitsError as exc:
            skipped[t] = f"invalid:{exc}"
            print(f"skip {t} invalid {exc}")
            continue
        addr = rows[0]
        why = aia_spikes.policy_reason(addr, int(p["nspikes"]))
        if why:
            skipped[t] = why
            print(f"skip {t} {why}")
            continue
        raw = aia_spikes.int32_le(addr)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/aia171_{tag(t)}.i32"
        (data / rel).write_bytes(raw)
        total_bytes += len(raw)
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": n,
            "t_rec": t, "t_obs": p["t_obs"], "fsn": int(p["fsn"]), "exptime_s": float(p["exptime"]),
            "nspikes": int(p["nspikes"]), "min": min(addr), "max": max(addr),
            "ascending_runs": aia_spikes.ascending_runs(addr),
            "source_file": f"downloads/{DATASET_ID}/fits/{f.name}", "source_sha256": sha,
        })
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    if not counts:
        raise SystemExit("no samples built")
    reasons = {}
    for why in skipped.values():
        reasons[why.split(":")[0]] = reasons.get(why.split(":")[0], 0) + 1
    years = {}
    for r in rows_out:
        years[r["t_rec"][:4]] = years.get(r["t_rec"][:4], 0) + 1
    report = {
        "dataset_id": DATASET_ID, "pinned_records": len(pins), "samples": len(rows_out),
        "total_values": sum(counts), "total_size_bytes": total_bytes,
        "median_values": counts[len(counts) // 2], "min_values": counts[0], "max_values": counts[-1],
        "skipped": len(skipped), "skip_reasons": reasons, "samples_per_year": years,
        "runs_histogram": {str(k): sum(1 for r in rows_out if r["ascending_runs"] == k) for k in (1, 2, 3)},
    }
    (idx_dir / "build_report.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    print("build_report " + json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
