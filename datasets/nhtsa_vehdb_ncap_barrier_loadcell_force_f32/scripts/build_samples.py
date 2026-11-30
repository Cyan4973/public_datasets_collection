#!/usr/bin/env python3
"""Build LE float32 BARRIER FX load-cell force samples from local UDS zips."""
from __future__ import annotations

import argparse
from array import array
import collections
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import statistics
import sys
import zipfile

DATASET_ID = "nhtsa_vehdb_ncap_barrier_loadcell_force_f32"
SERIES_ID = "barrier_fx_f32"
ARLCB = "ADVANCED RESEARCH LOAD CELL BARRIER"
FIRST, LAST = -300, 2999
INCR_BITS = "38d1b717"  # float32 1e-4 s (10 kHz)
PEAK_MIN_N = 500.0  # baseline-only threshold on max |F|
ABS_MAX_N = 1.0e6  # physically implausible magnitude -> curve excluded
CELL_RE = re.compile(r"^LOAD CELL ROW (\d+) COLUMN (\d+)$")


def classify(p: dict, test_no: int) -> str | None:
    """Return None if the curve header is a kept BARRIER FX curve, else a reason."""
    if not (p["sensor"] == "FORCE" and p["axis"] == "XG" and CELL_RE.match(p["attachment"])):
        return "not_load_cell_fx"
    if p["test_no"] != test_no:
        return "test_number_mismatch"
    if p["units"] != "NEWTONS" or p["x_units"] != "SECONDS":
        return "units"
    if p["barrier_comment"] != ARLCB:
        return "barrier_comment"
    if p["comment"].rstrip(" ,") != "BARRIER FX":
        return "annotated_comment"
    if p["status"] != "AS MEASURED":
        return "status_not_as_measured"
    if (p["first"], p["last"], p["incr_bits"]) != (FIRST, LAST, INCR_BITS):
        return "window_or_rate"
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--scripts-dir", required=True)
    args = ap.parse_args()
    sys.path.insert(0, args.scripts_dir)
    import uds1992

    root = Path(args.data_root)
    ddir = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    if out_dir.parent.exists():
        shutil.rmtree(out_dir.parent)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    with open(args.sources, encoding="utf-8", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    plan = {}
    with open(ddir / "download_plan.tsv", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            plan[r["test_no"]] = r

    index_rows = []
    excluded = collections.Counter()
    per_test = {}
    agg = hashlib.sha256()
    distinct_all, mode_all, peak_all = [], [], []
    for src in sorted(sources, key=lambda r: int(r["test_no"])):
        t = int(src["test_no"])
        zpath = ddir / "uds" / src["filename"]
        h = hashlib.sha256()
        with zpath.open("rb") as fh:
            for blk in iter(lambda: fh.read(1 << 20), b""):
                h.update(blk)
        if h.hexdigest() != plan[src["test_no"]]["sha256"]:
            raise SystemExit(f"test {t}: zip sha256 differs from download_plan.tsv")
        kept = []
        tex = collections.Counter()
        with zipfile.ZipFile(zpath) as zf:
            for name in sorted(n for n in zf.namelist() if n.lower().endswith(".uds")):
                raw = zf.read(name)
                try:
                    hdr = uds1992.parse(raw, decode_values=False)
                except uds1992.UdsError:
                    tex["unparseable_member"] += 1
                    continue
                reason = classify(hdr, t)
                if reason == "not_load_cell_fx":
                    continue
                if reason is None:
                    try:
                        p = uds1992.parse(raw)
                    except uds1992.UdsError:
                        reason = "data_layout"
                if reason is None:
                    v = p["values"]
                    if len(v) != LAST - FIRST + 1:
                        reason = "value_count"
                    elif any(not math.isfinite(x) for x in v):
                        reason = "non_finite"
                    elif max(abs(x) for x in v) > ABS_MAX_N:
                        reason = "implausible_magnitude"
                    elif min(v) == max(v):
                        reason = "constant"
                    elif max(abs(x) for x in v) < PEAK_MIN_N:
                        reason = "baseline_only_peak_below_500N"
                if reason is not None:
                    tex[reason] += 1
                    continue
                m = CELL_RE.match(p["attachment"])
                kept.append((int(m.group(1)), int(m.group(2)), name, p))
        cells = [(r, c) for r, c, _, _ in kept]
        if len(set(cells)) != len(cells):
            raise SystemExit(f"test {t}: duplicate load-cell positions")
        for r, c, name, p in sorted(kept, key=lambda k: (k[0], k[1])):
            v = p["values"]
            le = array("f", v)
            if sys.byteorder != "little":
                le.byteswap()
            payload = le.tobytes()
            fname = f"v{t:05d}_r{r:02d}c{c:02d}.f32"
            (out_dir / fname).write_bytes(payload)
            stored = list(v)  # array('f') already holds the stored float32 values
            cnt = collections.Counter(stored)
            mode_share = cnt.most_common(1)[0][1] / len(stored)
            peak = max(abs(x) for x in stored)
            sha = hashlib.sha256(payload).hexdigest()
            agg.update(f"{fname}\t{sha}\n".encode())
            distinct_all.append(len(cnt))
            mode_all.append(mode_share)
            peak_all.append(peak)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
                "numeric_kind": "float",
                "bit_width": 32,
                "endianness": "little",
                "float_format": "ieee754",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(stored),
                "test_no": t,
                "model_year": int(src["model_year"]),
                "vehicle": f"{src['make']} {src['model']}",
                "lab": src["lab"],
                "cell_row": r,
                "cell_column": c,
                "uds_member": name,
                "uds_curve_no": p["curve_no"],
                "uds_number_format": p["number_format"],
                "time_first_s": round(FIRST * 1e-4, 6),
                "time_increment_s": 1e-4,
                "units": "N",
                "min": min(stored),
                "max": max(stored),
                "peak_abs": peak,
                "distinct_values": len(cnt),
                "mode_share": round(mode_share, 6),
                "sha256": sha,
            })
        per_test[t] = {"kept": len(kept), "excluded": dict(tex)}
        excluded.update(tex)
        print(f"test={t} kept={len(kept)} excluded={dict(tex)}", flush=True)

    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    def q(xs, f):
        s = sorted(xs)
        return s[min(len(s) - 1, int(f * len(s)))]

    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "tests": len(per_test),
        "tests_with_samples": sum(1 for v in per_test.values() if v["kept"]),
        "sample_count": len(index_rows),
        "value_count": sum(r["value_count"] for r in index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "aggregate_sha256": agg.hexdigest(),
        "excluded": dict(excluded),
        "per_test": per_test,
        "peak_abs_N": {"min": min(peak_all), "p10": q(peak_all, .1), "median": statistics.median(peak_all), "max": max(peak_all)},
        "distinct_values_per_curve": {"min": min(distinct_all), "p10": q(distinct_all, .1), "median": statistics.median(distinct_all), "p90": q(distinct_all, .9), "max": max(distinct_all)},
        "mode_share_per_curve": {"min": min(mode_all), "median": statistics.median(mode_all), "p90": q(mode_all, .9), "max": max(mode_all)},
        "rules": {"window": [FIRST, LAST], "incr_bits": INCR_BITS, "peak_min_N": PEAK_MIN_N, "abs_max_N": ABS_MAX_N},
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True))
    print(json.dumps({k: stats[k] for k in ("tests", "tests_with_samples", "sample_count", "value_count",
                                            "total_size_bytes", "aggregate_sha256", "excluded",
                                            "peak_abs_N", "distinct_values_per_curve", "mode_share_per_curve")}, indent=1))


if __name__ == "__main__":
    main()
