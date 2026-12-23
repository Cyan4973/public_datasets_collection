#!/usr/bin/env python3
"""Build the UltraVISTA Ks raw chip-1 int32 samples from the local byte prefixes.

For each pinned frame (sources.tsv) the downloaded prefix (primary HDU +
complete DET1.CHIP1 tile-compressed extension) is checked against the
download plan and the pins, fully validated (header regime, DATASUM,
CHECKSUM), Rice-decoded, cross-checked with ZDATASUM, and written as one
2048 x 2048 little-endian int32 sample in FITS order (column fastest). No
value is clipped, offset, masked or replaced; negative codes stay negative.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import sys
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vircam_fits as vf  # noqa: E402

DATASET_ID = "eso_vista_vircam_ultravista_ks_raw_ndit_sum_counts_i32"
SERIES_ID = "vircam_chip1_ks_ndit6_sum_counts_i32"
NPIX = vf.NX * vf.NY
# Fixed sanity thresholds (same in verify.py). A violation is fatal, never a selection.
MIN_DISTINCT = 10000
MAX_MODE_SHARE = 0.05
MIN_MEDIAN = 1000


def build_one(job: dict) -> dict:
    src, plan = job["src"], job["plan"]
    dp = src["dp_id"]
    blob = Path(job["raw"]).read_bytes()
    sha = hashlib.sha256(blob).hexdigest()
    if sha != plan["sha256"] or len(blob) != int(src["extent_bytes"]):
        raise SystemExit(f"build: {dp} payload differs from the download plan")
    lay, image = vf.decode_chip1(blob, dp)
    if lay["header_sha256"] != src["header_sha256"] or str(lay["header_end"]) != src["header_bytes"]:
        raise SystemExit(f"build: {dp} headers differ from the pin")
    if lay["ext"]["DATASUM"] != src["datasum"] or lay["ext"]["ZDATASUM"] != src["zdatasum"]:
        raise SystemExit(f"build: {dp} DATASUM/ZDATASUM differ from the pin")
    if len(image) != NPIX:
        raise SystemExit(f"build: {dp} decoded {len(image)} values")
    out = array("i", image)
    if sys.byteorder != "little":
        out.byteswap()
    payload = out.tobytes()
    dest = Path(job["dest"])
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, dest)
    vals = sorted(image)
    counts: dict[int, int] = {}
    for v in image:
        counts[v] = counts.get(v, 0) + 1
    stats = {
        "min": vals[0], "max": vals[-1], "median": vals[NPIX // 2],
        "p01": vals[NPIX // 100], "p99": vals[99 * NPIX // 100],
        "n_negative": sum(1 for v in image if v < 0), "n_zero": counts.get(0, 0),
        "n_above_65535": sum(1 for v in image if v > 65535), "distinct": len(counts),
        "mode_share": round(max(counts.values()) / NPIX, 6),
    }
    if stats["distinct"] < MIN_DISTINCT or stats["mode_share"] > MAX_MODE_SHARE or stats["median"] < MIN_MEDIAN \
            or stats["max"] - stats["min"] < 1000:
        raise SystemExit(f"build: {dp} degenerate chip image {stats}")
    return {"dp_id": dp, "sha256": hashlib.sha256(payload).hexdigest(), "source_sha256": sha, **stats}


def main() -> None:
    data_root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    sources = [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]
    dl = data_root / "downloads" / DATASET_ID
    plan_lines = (dl / "download_plan.tsv").read_text(encoding="utf-8").splitlines()
    ph = plan_lines[0].split("\t")
    plan = {r["dp_id"]: r for r in (dict(zip(ph, line.split("\t"))) for line in plan_lines[1:] if line)}
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.iterdir():
        stale.unlink()
    jobs = []
    for s in sources:
        if s["dp_id"] not in plan:
            raise SystemExit(f"build: {s['dp_id']} missing from download plan (run download.sh)")
        name = s["dp_id"].replace(":", "-") + ".i32"
        jobs.append({"src": s, "plan": plan[s["dp_id"]], "raw": str(dl / "raw" / f"{s['dp_id']}.det1chip1.fits.fz"),
                     "dest": str(out_dir / name), "rel": f"samples/{DATASET_ID}/{SERIES_ID}/{name}"})
    workers = max(1, min(int(os.environ.get("BUILD_JOBS", "8")), os.cpu_count() or 1))
    rows = []
    with concurrent.futures.ProcessPoolExecutor(workers) as pool:
        for job, res in zip(jobs, pool.map(build_one, jobs)):
            s = job["src"]
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": job["rel"],
                "numeric_kind": "int", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": 4 * NPIX, "value_count": NPIX, "shape": [vf.NY, vf.NX],
                "axes": ["detector_row", "detector_column"],
                "dp_id": s["dp_id"], "date_obs": s["date_obs"], "prog_id": s["prog_id"], "object": s["object"],
                "ob_name": s["ob_name"], "airmass_start": s["airmass_start"], "chip_id": s["chip_id"],
                "selection_month": s["month"], "source_url": s["url"], "source_byte_range": f"0-{int(s['extent_bytes']) - 1}",
                **res,
            })
            print(f"built {s['dp_id']} median={res['median']} neg={res['n_negative']} "
                  f"above65535={res['n_above_65535'] / NPIX:.4f} distinct={res['distinct']}", flush=True)
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("build: duplicate samples")
    idx = data_root / "index" / DATASET_ID
    idx.mkdir(parents=True, exist_ok=True)
    with open(idx / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx / "samples.jsonl.tmp", idx / "samples.jsonl")
    filt = data_root / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)
    medians = sorted(r["median"] for r in rows)
    summary = {
        "samples": len(rows), "total_bytes": 4 * NPIX * len(rows), "values": NPIX * len(rows),
        "median_of_medians": medians[len(medians) // 2], "median_range": [medians[0], medians[-1]],
        "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
        "frac_above_65535_range": [round(min(r["n_above_65535"] for r in rows) / NPIX, 4),
                                   round(max(r["n_above_65535"] for r in rows) / NPIX, 4)],
        "frac_negative_range": [round(min(r["n_negative"] for r in rows) / NPIX, 4),
                                round(max(r["n_negative"] for r in rows) / NPIX, 4)],
    }
    (filt / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print("build summary " + json.dumps(summary))


if __name__ == "__main__":
    main()
