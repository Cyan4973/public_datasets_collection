#!/usr/bin/env python3
"""Build HiSPARC per-station-day ext_timestamp samples (uint64, ns).

For each pinned station-day (sources.tsv) read the local <station>/<date>.tsv.gz,
re-run the download validation (header, license, trailer, row count, pinned
sha256), then for every data row in file order compute

    ext_timestamp = int(timestamp) * 10**9 + int(nanoseconds)

(integers only) and write the values as one raw little-endian uint64 sample.

Regime rules, applied per station-day; a failing station-day is EXCLUDED and
recorded with its reason in filtered/<id>/build_stats.json (verify.sh
re-derives the same set):
  * two_detector: more than 1% of the events carry the publicdb marker -1 in
    the pulseheight of detector 3 or 4 (the marker of a station running with
    only two detectors; a two-detector station shows it on ~100% of events).
    Sporadic single events with -1 (at most 0.06% of a day in March 2020,
    station 508) or -999 (analysis failure of one event) do not change the
    trigger regime and are counted in the index, not excluded;
  * not_increasing: ext_timestamp not strictly increasing in file order;
  * coverage: first event more than 1800 s after D 00:00:00, last event more
    than 1800 s before D+1 00:00:00, or any gap above 1800 s (DAQ outage of
    hours; short DAQ restarts of a few minutes are kept as part of the day).
Local files only.
"""
import argparse
import gzip
import hashlib
import json
import shutil
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_download as vd  # noqa: E402

DATASET_ID = "hisparc_station_shower_trigger_ext_timestamp_ns_u64"
SERIES = "ext_timestamp_ns_u64"
NS = 1_000_000_000
MAX_GAP_NS = 1800 * NS
EDGE_NS = 1800 * NS


def parse(data):
    """Return (ext list, (#events with -1 in det 3/4, #events with any ph < -1)) from a validated payload."""
    text = data.decode("ascii")
    ext = []
    n_m1 = n_bad = 0
    for ln in text.split("\n"):
        if not ln or ln[0] == "#":
            continue
        f = ln.split("\t")
        ext.append(int(f[2]) * NS + int(f[3]))
        ph = [int(f[4]), int(f[5]), int(f[6]), int(f[7])]
        if ph[2] == -1 or ph[3] == -1:
            n_m1 += 1
        if min(ph) < -1:
            n_bad += 1
    return ext, (n_m1, n_bad)


def regime(ext, ph_counts, t0, t1):
    reasons = []
    if ph_counts[0] * 100 > len(ext):
        reasons.append("two_detector")
    gaps = [b - a for a, b in zip(ext, ext[1:])]
    if any(g <= 0 for g in gaps):
        reasons.append("not_increasing")
    if ext[0] - t0 * NS > EDGE_NS or t1 * NS - ext[-1] > EDGE_NS or (gaps and max(gaps) > MAX_GAP_NS):
        reasons.append("coverage")
    return reasons, gaps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    ddir = Path(a.download_dir)
    out_dir = root / "samples" / DATASET_ID / SERIES
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    rows = vd.load_sources(a.sources)
    index = []
    excluded = []
    seen = set()
    for r in rows:
        st, date = r["station"], r["date"]
        p = ddir / st / f"{date}.tsv.gz"
        data = gzip.decompress(p.read_bytes())
        try:
            stats = vd.check_payload(data, st, date, r["num_events"], r["bytes"], r["sha256"])
        except ValueError as e:
            sys.exit(f"BUILD FAIL {st} {date}: {e}")
        ext, ph_counts = parse(data)
        if len(ext) != int(r["num_events"]):
            sys.exit(f"BUILD FAIL {st} {date}: parsed {len(ext)} rows")
        _, t0, t1 = vd.day_bounds(date)
        reasons, gaps = regime(ext, ph_counts, t0, t1)
        if reasons:
            excluded.append({"station": int(st), "date": date, "reasons": reasons, "events": len(ext)})
            print(f"exclude {st} {date}: {reasons}")
            continue
        arr = array("Q", ext)
        if sys.byteorder != "little":
            arr.byteswap()
        blob = arr.tobytes()
        h = hashlib.sha256(blob).hexdigest()
        if h in seen:
            sys.exit(f"BUILD FAIL duplicate sample {st} {date}")
        seen.add(h)
        name = f"s{st}_{date}.bin"
        (out_dir / name).write_bytes(blob)
        sg = sorted(gaps)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/{name}",
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(blob),
            "value_count": len(ext),
            "station": int(st),
            "date": date,
            "min": min(ext),
            "max": max(ext),
            "min_gap_ns": sg[0],
            "median_gap_ns": sg[len(sg) // 2],
            "max_gap_ns": sg[-1],
            "events_ph34_minus1": ph_counts[0],
            "events_ph_minus999": ph_counts[1],
            "sample_sha256": h,
            "source_tsv_sha256": stats["sha256"],
            "source_tsv_bytes": stats["bytes"],
            "source_url": f"https://data.hisparc.nl/data/{st}/events/?start={date}+00:00:00"
                          f"&end={vd.next_day(date)}+00:00:00&download=True",
        })
        print(f"sample {name} values={len(ext)} min_gap={sg[0]} median_gap={sg[len(sg)//2]} max_gap={sg[-1]}")

    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "pinned_station_days": len(rows),
        "samples": len(index),
        "values": sum(x["value_count"] for x in index),
        "bytes": sum(x["sample_size_bytes"] for x in index),
        "stations": sorted({x["station"] for x in index}),
        "excluded": excluded,
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"samples={summary['samples']} values={summary['values']} bytes={summary['bytes']} "
          f"excluded={len(excluded)}")
    if not index:
        sys.exit("BUILD FAIL: no samples")


if __name__ == "__main__":
    main()
