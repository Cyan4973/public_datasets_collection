#!/usr/bin/env python3
"""Build samples from the downloaded PIONIER .fits.Z exposures (local files only).

Per exposure (sources.tsv order = dp_id order):
  1. decode the compress(1) LZW stream with the pure-stdlib scripts/unlzw.py and require the
     result to equal the gzip -dc decode recorded at download time (size + SHA-256);
  2. walk the FITS file with scripts/pionier_fits.py (full regime + layout check);
  3. take the central spectral pixel (p = 1) of DATA1..DATA24, the 4 Fowler samples of every
     row in read order, output-major, as int16 (big-endian in FITS -> little-endian here);
  4. apply the quality policy (QUALITY below), write the sample and an index row.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pionier_fits as pf  # noqa: E402
import unlzw  # noqa: E402

DATASET_ID = "eso_vlti_pionier_picnic_raw_fowler_fringe_scan_codes_i16"
SERIES_ID = "pionier_fowler_central_pixel_codes_i16"
VALUES_PER_OUTPUT = pf.N_ROWS * pf.NSAMP  # 204,800
VALUE_COUNT = pf.N_OUT * VALUES_PER_OUTPUT  # 4,915,200

# Quality policy (shared with verify.py, which re-implements it independently).
FLOOR_LO, FLOOR_HI = -30000, -22000  # every output's minimum (scan-start reset pedestal) must sit here
MIN_DISTINCT_PER_OUTPUT = 256
MIN_SCAN_RAMP = 100  # median per-scan ramp of read 0 (codes): the pixel must integrate flux
MAX_RAIL_FRACTION = 0.001  # ADC rail codes (-32768/32767) are kept as recorded, but at most 0.1% per exposure


def read_tsv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def quality(streams: list[array]) -> dict:
    rails = sum(s.count(-32768) + s.count(32767) for s in streams)
    if rails > MAX_RAIL_FRACTION * sum(len(s) for s in streams):
        raise SystemExit(f"{rails} ADC rail codes (-32768/32767) exceed {MAX_RAIL_FRACTION:.1%} (saturated exposure)")
    floors, ramps, distinct = [], [], []
    for n, s in enumerate(streams):
        lo = min(s)
        if not FLOOR_LO <= lo <= FLOOR_HI:
            raise SystemExit(f"DATA{n + 1}: minimum {lo} outside the PICNIC reset pedestal band [{FLOOR_LO},{FLOOR_HI}]")
        nd = len(set(s))
        if nd < MIN_DISTINCT_PER_OUTPUT:
            raise SystemExit(f"DATA{n + 1}: only {nd} distinct codes (degenerate)")
        ramp = pf.scan_ramp(s)
        if ramp < MIN_SCAN_RAMP:
            raise SystemExit(f"DATA{n + 1}: median scan ramp {ramp} < {MIN_SCAN_RAMP} codes (no flux)")
        floors.append(lo)
        ramps.append(ramp)
        distinct.append(nd)
    return {"min": min(floors), "max": max(max(s) for s in streams), "rail_codes": rails, "ramp_min": min(ramps),
            "ramp_max": max(ramps), "distinct_min": min(distinct)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    dl = root / "downloads" / DATASET_ID
    plan = {r["dp_id"]: r for r in read_tsv(dl / "download_plan.tsv")}
    sources = read_tsv(args.recipe / "sources.tsv")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i16"):
        old.unlink()
    rows = []
    seen = set()
    for k, src in enumerate(sources, 1):
        dp = src["dp_id"]
        if dp not in plan:
            raise SystemExit(f"{dp}: missing from download_plan.tsv (run download.sh)")
        zpath = dl / "raw" / f"{dp}.fits.Z"
        z = zpath.read_bytes()
        if len(z) != int(src["size_bytes"]) or hashlib.sha256(z).hexdigest() != plan[dp]["sha256"]:
            raise SystemExit(f"{dp}: .Z size/sha256 differs from pin/plan")
        fits = unlzw.decompress(z)
        del z
        if len(fits) != int(plan[dp]["fits_bytes"]) or hashlib.sha256(fits).hexdigest() != plan[dp]["fits_sha256"]:
            raise SystemExit(f"{dp}: pure-python LZW decode disagrees with the gzip -dc decode recorded at download")
        try:
            facts = pf.walk(fits)
        except pf.RegimeError as exc:
            raise SystemExit(f"{dp}: {exc}")
        if facts["primary_header_sha256"] != src["primary_header_sha256"]:
            raise SystemExit(f"{dp}: primary header differs from pin")
        streams = pf.central_streams(fits, facts["imaging_pos"])
        del fits
        try:
            q = quality(streams)
        except SystemExit as exc:
            raise SystemExit(f"{dp}: {exc}")
        sample = array("h")
        for s in streams:
            sample.extend(s)
        if len(sample) != VALUE_COUNT:
            raise SystemExit(f"{dp}: value count {len(sample)}")
        if sys.byteorder != "little":
            sample.byteswap()
        blob = sample.tobytes()
        sha = hashlib.sha256(blob).hexdigest()
        if sha in seen:
            raise SystemExit(f"{dp}: duplicate sample")
        seen.add(sha)
        name = dp.replace(":", "-") + ".i16"
        (out_dir / name).write_bytes(blob)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(blob),
            "value_count": VALUE_COUNT,
            "role": "primary",
            "sample_shape": [pf.N_OUT, pf.N_ROWS, pf.NSAMP],
            "sample_axes": ["combiner_output", "opd_step_row", "fowler_read"],
            "dp_id": dp,
            "date_obs": facts["date_obs"],
            "object": facts["object"],
            "prog_id": facts["prog_id"],
            "det_dit_s": facts["dit"],
            "night": src["night"],
            "source_fits_sha256": plan[dp]["fits_sha256"],
            "sha256": sha,
        }
        row.update(q)
        rows.append(row)
        print(f"[{k}/{len(sources)}] {dp} {facts['object']} min={q['min']} max={q['max']} "
              f"ramp={q['ramp_min']}..{q['ramp_max']} distinct_min={q['distinct_min']}", flush=True)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    stats = {"samples": len(rows), "total_size_bytes": total, "values": len(rows) * VALUE_COUNT,
             "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
             "nights": len({r["night"] for r in rows}), "objects": len({r["object"] for r in rows}),
             "programmes": len({r["prog_id"] for r in rows})}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print("build_stats " + json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
