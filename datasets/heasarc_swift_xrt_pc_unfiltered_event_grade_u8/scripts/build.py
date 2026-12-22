#!/usr/bin/env python3
"""Build: one uint8 sample per pinned Swift XRT PC w3 unfiltered event file
= the complete EVENTS/GRADE column in stored table (time) order.  Local
files only."""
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swift_fits as sf  # noqa: E402

DATASET_ID = "heasarc_swift_xrt_pc_unfiltered_event_grade_u8"
SERIES = "swift_xrt_pc_w3_unfiltered_event_grade_u8"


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
    procvers, caldbvers = set(), set()
    global_hist = [0] * 33
    for k, src in enumerate(sources, 1):
        name, obsid = src["file_name"], src["obsid"]
        if name != f"sw{obsid}xpcw3po_uf.evt.gz":
            die(f"{name}: not a PC w3 pointed unfiltered event file")
        gz = (evt_dir / name).read_bytes()
        if hashlib.sha256(gz).hexdigest() != plan[name]["sha256"]:
            die(f"{name}: sha256 differs from download_plan.tsv")
        raw = gzip.decompress(gz)
        try:
            prim, ev, dpos = sf.find_events(raw)
            bad = sf.regime_problems(prim, ev, obsid)
            if bad:
                die(f"{name}: regime {bad}")
            goff, naxis1, naxis2 = sf.grade_column(ev)
            # Filtering rule: whole files with NAXIS2 >= MIN_EVENTS only
            # (pinned at discovery; re-asserted on the actual payload).
            if naxis2 < sf.MIN_EVENTS:
                die(f"{name}: NAXIS2={naxis2} below the {sf.MIN_EVENTS}-event cut")
            if (naxis2, naxis1, goff, dpos) != (int(src["naxis2"]), int(src["naxis1"]),
                                                int(src["grade_offset"]), int(src["events_data_offset"])):
                die(f"{name}: table geometry differs from pin")
            out = sf.extract_grade(raw, dpos, naxis1, naxis2, goff)
        except sf.FitsError as exc:
            die(f"{name}: {exc}")
        procvers.add(ev["PROCVER"])
        caldbvers.add(ev.get("CALDBVER", ""))
        hist = [out.count(g) for g in range(33)]
        if sum(hist) != naxis2:
            die(f"{name}: histogram does not cover all rows")
        distinct = sum(1 for c in hist if c)
        if distinct < 2:
            die(f"{name}: constant GRADE sample")
        for g in range(33):
            global_hist[g] += hist[g]
        digest = hashlib.sha256(out).hexdigest()
        if digest in digests:
            die(f"{name}: duplicate sample content")
        digests.add(digest)
        stem = name.removesuffix(".evt.gz")
        rel = f"samples/{DATASET_ID}/{SERIES}/{stem}.bin"
        (data / rel).write_bytes(out)
        h0 = -sum(c / naxis2 * math.log2(c / naxis2) for c in hist if c)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(out),
            "value_count": naxis2, "shape": [naxis2], "role": "primary",
            "min": min(out), "max": max(out), "sha256": digest,
            "obsid": obsid, "month": src["month"], "object": ev.get("OBJECT", ""),
            "date_obs": ev.get("DATE-OBS", ""), "procver": ev["PROCVER"],
            "caldbver": ev.get("CALDBVER", ""), "source_file": name,
        })
        stats[name] = {"rows": naxis2, "distinct": distinct, "hist": hist,
                       "grade0_share": round(hist[0] / naxis2, 6),
                       "max_value_share": round(max(hist) / naxis2, 6),
                       "h0_bits": round(h0, 6)}
        if k % 100 == 0:
            print(f"built {k}/{len(sources)}", flush=True)
    if procvers != {sf.PROCVER}:
        die(f"mixed pipeline versions {sorted(procvers)}")
    if len(caldbvers) != 1:
        die(f"mixed CALDB versions {sorted(caldbvers)}")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps(stats, sort_keys=True) + "\n", encoding="utf-8")
    counts = [r["value_count"] for r in rows]
    total = sum(r["sample_size_bytes"] for r in rows)
    g0 = sorted(s["grade0_share"] for s in stats.values())
    fill = sum(1 for s in stats.values() if s["max_value_share"] >= 0.80)
    h0s = [s["h0_bits"] for s in stats.values()]
    tot = sum(global_hist)
    print(f"build ok: samples={len(rows)} values={sum(counts)} bytes={total} "
          f"median_values={statistics.median(counts)} min_values={min(counts)} max_values={max(counts)} "
          f"grade0_share p10={g0[len(g0) // 10]:.3f} median={statistics.median(g0):.3f} "
          f"p90={g0[9 * len(g0) // 10]:.3f} files_with_mode_share>=0.80={fill} "
          f"median_h0_bits={statistics.median(h0s):.3f}")
    print("global grade histogram (share): " + " ".join(
        f"{g}:{c / tot:.4f}" for g, c in enumerate(global_hist) if c))


if __name__ == "__main__":
    main()
