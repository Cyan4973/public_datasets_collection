#!/usr/bin/env python3
"""Build: per pinned NuSTAR FPMA mode-01 cleaned event file, one little-endian
float64 sample of the complete EVENTS/PRIOR column and one of the complete
EVENTS/TIME column, both in table order.  Local files only."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import shutil
import statistics
import struct
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nustar_fits as nf  # noqa: E402

DATASET_ID = "heasarc_nustar_fpma_cleaned_event_prior_livetime_time_f64"
SERIES = {"PRIOR": "nustar_fpma_cleaned_event_prior_livetime_f64",
          "TIME": "nustar_fpma_cleaned_event_time_met_f64"}


def die(msg: str) -> None:
    raise SystemExit(f"BUILD FAILED: {msg}")


def le_bytes(vals: array) -> bytes:
    if sys.byteorder == "little":
        return vals.tobytes()
    c = array("d", vals)
    c.byteswap()
    return c.tobytes()


def degenerate(vals: array) -> str | None:
    cnt = Counter(vals)
    if len(cnt) < 2:
        return "constant"
    if cnt.most_common(1)[0][1] / len(vals) >= 0.80:
        return "one value covers >= 80% of the sample"
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    data = Path(a.data_dir).resolve()
    dl = data / "downloads" / DATASET_ID
    evt_dir = dl / "evt"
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

    for sid in SERIES.values():
        out_dir = data / "samples" / DATASET_ID / sid
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows, stats = [], {}
    digests = {c: set() for c in SERIES}
    versions = set()
    for k, src in enumerate(sources, 1):
        name, obsid = src["file_name"], src["obsid"]
        gz = (evt_dir / name).read_bytes()
        if hashlib.sha256(gz).hexdigest() != plan[name]["sha256"]:
            die(f"{name}: sha256 differs from download_plan.tsv")
        raw = gzip.decompress(gz)
        try:
            prim, ev, dpos = nf.find_events(raw)
            offs, naxis1, naxis2 = nf.scalar_d_offsets(ev)
        except nf.FitsError as exc:
            die(f"{name}: {exc}")
        bad = nf.regime_problems(prim, ev, obsid)
        if bad:
            die(f"{name}: regime {bad}")
        versions.add((ev["SOFTVER"], ev["CALDBVER"], ev["CLOCKAPP"]))
        # Filtering rule: whole files with NAXIS2 >= MIN_EVENTS only (pinned
        # at discovery; re-asserted here on the actual payload).
        if naxis2 < nf.MIN_EVENTS:
            die(f"{name}: NAXIS2={naxis2} below the {nf.MIN_EVENTS}-event cut")
        if (naxis2, naxis1, offs["TIME"], offs["PRIOR"]) != (
                int(src["naxis2"]), int(src["naxis1"]), int(src["time_offset"]), int(src["prior_offset"])):
            die(f"{name}: table geometry differs from pin")
        try:
            tv = nf.extract_d(raw, dpos, naxis1, naxis2, offs["TIME"])
            pv = nf.extract_d(raw, dpos, naxis1, naxis2, offs["PRIOR"])
        except nf.FitsError as exc:
            die(f"{name}: {exc}")
        # Missing-value policy: no TNULL exists for either column; any
        # non-finite value, negative PRIOR, decreasing TIME or TIME outside
        # [TSTART, TSTOP] is fatal.  Nothing is filtered or imputed.
        t0, t1 = float(ev["TSTART"]), float(ev["TSTOP"])
        prev = -math.inf
        for t in tv:
            if not math.isfinite(t) or t < prev or t < t0 or t > t1:
                die(f"{name}: TIME {t!r} non-finite, decreasing or outside [TSTART, TSTOP]")
            prev = t
        for p in pv:
            if not math.isfinite(p) or p < 0.0:
                die(f"{name}: PRIOR {p!r} non-finite or negative")
        stem = name.removesuffix(".evt.gz")
        exposure = float(ev["EXPOSURE"])
        for col, vals in (("PRIOR", pv), ("TIME", tv)):
            why = degenerate(vals)
            if why:
                die(f"{name}: {col} {why}")
            out = le_bytes(vals)
            digest = hashlib.sha256(out).hexdigest()
            if digest in digests[col]:
                die(f"{name}: duplicate {col} sample content")
            digests[col].add(digest)
            sid = SERIES[col]
            rel = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
            (data / rel).write_bytes(out)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(out),
                "value_count": naxis2, "shape": [naxis2], "role": "primary",
                "min": min(vals), "max": max(vals), "sha256": digest, "source_column": col,
                "obsid": obsid, "object": ev.get("OBJECT", ""), "date_obs": ev.get("DATE-OBS", ""),
                "tstart": t0, "tstop": t1, "exposure_s": exposure,
                "softver": ev["SOFTVER"], "caldbver": ev["CALDBVER"], "clockapp": ev["CLOCKAPP"],
                "source_file": name,
            })
        f32 = sum(1 for p in pv if struct.unpack("<f", struct.pack("<f", p))[0] == p)
        stats[name] = {
            "rows": naxis2, "exposure_s": exposure,
            "rate_cps": round(naxis2 / exposure, 6) if exposure > 0 else None,
            "prior_min": min(pv), "prior_max": max(pv), "prior_median": statistics.median(pv),
            "prior_zero_count": sum(1 for p in pv if p == 0.0), "prior_first": pv[0],
            "prior_distinct": len(set(pv)), "prior_f32_exact": f32,
            "time_min": min(tv), "time_max": max(tv), "time_distinct": len(set(tv)),
        }
        if k % 20 == 0:
            print(f"built {k}/{len(sources)}", flush=True)
    if len(versions) != 1 or versions != {(nf.SOFTVER, nf.CALDBVER, "F")}:
        die(f"mixed pipeline versions {sorted(versions)}")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for col, sid in SERIES.items():
        rs = [r for r in rows if r["series_id"] == sid]
        counts = [r["value_count"] for r in rs]
        print(f"series {sid}: samples={len(rs)} values={sum(counts)} "
              f"bytes={sum(r['sample_size_bytes'] for r in rs)} median_values={statistics.median(counts)} "
              f"min_values={min(counts)} max_values={max(counts)}")
    st = list(stats.values())
    rates = sorted(s["rate_cps"] for s in st if s["rate_cps"] is not None)
    meds = sorted(s["prior_median"] for s in st)
    print(f"rate_cps min={rates[0]:.4g} median={statistics.median(rates):.4g} max={rates[-1]:.4g}; "
          f"per-file PRIOR median min={meds[0]:.4g} median={statistics.median(meds):.4g} max={meds[-1]:.4g}; "
          f"PRIOR global min={min(s['prior_min'] for s in st):.6g} max={max(s['prior_max'] for s in st):.6g}; "
          f"PRIOR zeros={sum(s['prior_zero_count'] for s in st)}; "
          f"PRIOR f32-exact share={sum(s['prior_f32_exact'] for s in st) / sum(s['rows'] for s in st):.4f}")
    print(f"build ok: files={len(sources)} index_rows={len(rows)}")


if __name__ == "__main__":
    main()
