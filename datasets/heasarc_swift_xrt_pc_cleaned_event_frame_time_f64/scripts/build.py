#!/usr/bin/env python3
"""Build: one little-endian float64 sample per pinned Swift XRT PC w3 cleaned
event file = the complete EVENTS/TIME column in table order.  Local files only."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import shutil
import statistics
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swift_fits as sf  # noqa: E402

DATASET_ID = "heasarc_swift_xrt_pc_cleaned_event_frame_time_f64"
SERIES = "swift_xrt_pc_w3_cleaned_event_time_met_f64"


def die(msg: str) -> None:
    raise SystemExit(f"BUILD FAILED: {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    data = Path(a.data_dir).resolve()
    dl = data / "downloads" / DATASET_ID
    evt_dir = dl / "evt"
    out_dir = data / "samples" / DATASET_ID / SERIES
    index_path = data / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data / "filtered" / DATASET_ID / "file_stats.json"

    with open(a.sources, newline="", encoding="utf-8") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    with (dl / "download_plan.tsv").open(newline="", encoding="utf-8") as fh:
        plan = {r["file_name"]: r for r in csv.DictReader(fh, delimiter="\t")}
    if not sources or len({s["obsid"] for s in sources}) != len(sources):
        die("sources.tsv empty or has duplicate obsids")
    if set(plan) != {s["file_name"] for s in sources}:
        die("download_plan.tsv does not match sources.tsv; re-run download.sh")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows, stats, digests = [], {}, set()
    procvers = set()
    for k, src in enumerate(sources, 1):
        name, obsid = src["file_name"], src["obsid"]
        gz = (evt_dir / name).read_bytes()
        if hashlib.sha256(gz).hexdigest() != plan[name]["sha256"]:
            die(f"{name}: sha256 differs from download_plan.tsv")
        raw = gzip.decompress(gz)
        try:
            prim, ev, dpos = sf.find_events(raw)
            toff, naxis1, naxis2 = sf.time_column(ev)
        except sf.FitsError as exc:
            die(f"{name}: {exc}")
        bad = sf.regime_problems(prim, ev, obsid)
        if bad:
            die(f"{name}: regime {bad}")
        procvers.add(ev["PROCVER"])
        # Filtering rule: whole files with NAXIS2 >= MIN_EVENTS only (pinned
        # at discovery; re-asserted here on the actual payload).
        if naxis2 < sf.MIN_EVENTS:
            die(f"{name}: NAXIS2={naxis2} below the {sf.MIN_EVENTS}-event cut")
        if (naxis2, naxis1, toff) != (int(src["naxis2"]), int(src["naxis1"]), int(src["time_offset"])):
            die(f"{name}: table geometry differs from pin")
        try:
            vals = sf.extract_time(raw, dpos, naxis1, naxis2, toff)
        except sf.FitsError as exc:
            die(f"{name}: {exc}")
        t0, t1 = float(ev["TSTART"]), float(ev["TSTOP"])
        prev = -math.inf
        for t in vals:
            if not math.isfinite(t):
                die(f"{name}: non-finite TIME")
            if t < prev:
                die(f"{name}: TIME decreases")
            if t < t0 or t > t1:
                die(f"{name}: TIME {t!r} outside [TSTART, TSTOP]")
            prev = t
        distinct = len(set(vals))
        if distinct < 2:
            die(f"{name}: constant TIME")
        top = Counter(vals).most_common(1)[0][1]
        if top / naxis2 >= 0.80:
            die(f"{name}: one TIME value covers >= 80% of events")
        out = vals.tobytes() if sys.byteorder == "little" else None
        if out is None:
            le = array("d", vals)
            le.byteswap()
            out = le.tobytes()
        digest = hashlib.sha256(out).hexdigest()
        if digest in digests:
            die(f"{name}: duplicate sample content")
        digests.add(digest)
        stem = name.removesuffix(".evt.gz")
        rel = f"samples/{DATASET_ID}/{SERIES}/{stem}.bin"
        (data / rel).write_bytes(out)
        zero = sum(1 for i in range(1, naxis2) if vals[i] == vals[i - 1])
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(out),
            "value_count": naxis2, "shape": [naxis2], "role": "primary",
            "min": min(vals), "max": max(vals), "sha256": digest,
            "obsid": obsid, "month": src["month"], "object": ev.get("OBJECT", ""),
            "date_obs": ev.get("DATE-OBS", ""), "tstart": t0, "tstop": t1,
            "procver": ev["PROCVER"], "caldbver": ev.get("CALDBVER", ""),
            "source_file": name,
        })
        stats[name] = {"rows": naxis2, "distinct": distinct, "zero_delta_fraction": round(zero / (naxis2 - 1), 6),
                       "min": min(vals), "max": max(vals), "max_value_share": round(top / naxis2, 6)}
        if k % 250 == 0:
            print(f"built {k}/{len(sources)}", flush=True)
    if procvers != {sf.PROCVER}:
        die(f"mixed pipeline versions {sorted(procvers)}")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    counts = [r["value_count"] for r in rows]
    total = sum(r["sample_size_bytes"] for r in rows)
    zf = [s["zero_delta_fraction"] for s in stats.values()]
    print(f"build ok: samples={len(rows)} values={sum(counts)} bytes={total} "
          f"median_values={statistics.median(counts)} min_values={min(counts)} max_values={max(counts)} "
          f"median_zero_delta_fraction={statistics.median(zf):.4f}")


if __name__ == "__main__":
    main()
