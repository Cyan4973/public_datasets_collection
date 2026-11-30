#!/usr/bin/env python3
"""Independent verification of the DANDI:000013 whisker base-angle float64 samples.

Re-derives everything from the cached download without whisker.py:
  * requires the cached asset listing to hold exactly the 52 sessions of
    sessions.tsv (path order), with the pinned size and blob;
  * re-walks each session's HDF5 metadata with its own navigation over the
    low-level reader and requires attributes/dtype/shape/layout/filters/
    addresses to equal the pins and data_ranges.tsv;
  * re-checks the SHA-256 of every fetched span;
  * re-applies the value policy with a different method (struct.iter_unpack,
    math.isnan/isinf, per-NaN bit check, struct float32 round trip): only the
    NaN pattern 0xFFF8000000000000 is allowed, no +-Inf, finite angles within
    +-180 degrees, NaN share <= 0.10, >= 1000 distinct finite values, no
    duplicate sample;
  * byte-compares every sample with its source span (the sample is the stored
    float64 bytes, unchanged);
  * reclassifies the timestamp steps, recomputes every index field and the
    summary, and checks the sample-file set and the manifest's sample_count /
    total_size_bytes / expected_aggregate_sha256.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000013_whisker_base_angle_f64"
SERIES_ID = "whisker_theta_at_base_deg_f64"
N = 52
DESCRIPTION = "(degree) the angle of the whisker base relative to medialateral axis of the animal"
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
CANONICAL_NAN = struct.pack("<Q", 0xFFF8000000000000)
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def values_independent(raw: bytes) -> dict[str, object]:
    if not raw or len(raw) % 8:
        raise ValueError("span length")
    nan_count = 0
    run = longest = 0
    lo, hi = math.inf, -math.inf
    distinct: set[float] = set()
    f32_exact = 0
    finite: list[float] = []
    repeats = 0
    previous = None
    for i, (v,) in enumerate(struct.iter_unpack("<d", raw)):
        if math.isinf(v):
            raise ValueError(f"infinite value at {i}")
        if math.isnan(v):
            if raw[8 * i: 8 * i + 8] != CANONICAL_NAN:
                raise ValueError(f"NaN payload {raw[8 * i: 8 * i + 8][::-1].hex()} at {i}")
            nan_count += 1
            run += 1
            longest = max(longest, run)
            previous = None
            continue
        run = 0
        if previous is not None and v == previous:
            repeats += 1
        previous = v
        lo = min(lo, v)
        hi = max(hi, v)
        distinct.add(v)
        finite.append(v)
        if struct.unpack("<f", struct.pack("<f", v))[0] == v:
            f32_exact += 1
    if not finite:
        raise ValueError("no finite values")
    if lo < -180.0 or hi > 180.0:
        raise ValueError(f"angle range {lo}..{hi}")
    count = len(raw) // 8
    if nan_count / count > 0.10:
        raise ValueError(f"NaN share {nan_count / count}")
    if len(distinct) < 1000:
        raise ValueError(f"{len(distinct)} distinct finite values")
    return {
        "min": lo, "max": hi, "nan_count": nan_count, "nan_fraction": round(nan_count / count, 8),
        "max_nan_run": longest, "distinct_finite_values": len(distinct), "float32_exact_values": f32_exact,
        "repeated_consecutive_values": repeats, "finite_sum": math.fsum(finite),
    }


def timestamps_independent(raw: bytes, rows: int) -> dict[str, object]:
    t = [v for (v,) in struct.iter_unpack("<d", raw)]
    if len(t) != rows:
        raise ValueError("timestamp count")
    if any(math.isnan(x) or math.isinf(x) for x in t):
        raise ValueError("non-finite timestamp")
    steps = [t[i + 1] - t[i] for i in range(rows - 1)]
    if any(not s > 0.0 for s in steps):
        raise ValueError("non-increasing timestamps")
    frames = sum(1 for s in steps if 0.000999 <= s <= 0.001001)
    gaps = sum(1 for s in steps if s >= 0.1 and not 0.000999 <= s <= 0.001001)
    if frames < 0.99 * max(1, rows - 1):
        raise ValueError(f"only {frames} 1 ms frame steps")
    return {"trials": gaps + 1, "frame_steps": frames, "trial_gaps": gaps,
            "irregular_steps": len(steps) - frames - gaps, "first_time_s": t[0], "last_time_s": t[-1]}


def walk(store: H.BlockStore, size: int) -> dict[str, int]:
    f = H.H5File(store, size)
    address = f.root_header
    for part in ("acquisition", "behavior", "theta_at_base"):
        target = f.group_links(address).get(part)
        if target is None:
            die(f"{part} missing or a soft link")
        if part == "theta_at_base":
            behavior_attrs = f.attributes(f.messages(address))
            if behavior_attrs.get("neurodata_type") != "BehavioralTimeSeries":
                die(f"behavior neurodata_type {behavior_attrs.get('neurodata_type')!r}")
        address = target
    attrs = f.attributes(f.messages(address))
    if attrs.get("description") != DESCRIPTION or attrs.get("neurodata_type") != "TimeSeries":
        die(f"theta_at_base attributes {attrs.get('description')!r} {attrs.get('neurodata_type')!r}")
    links = f.group_links(address)
    data = f.dataset(links["data"])
    ts = f.dataset(links["timestamps"])
    for name, info in (("data", data), ("timestamps", ts)):
        dt = bytes(info["datatype"])
        if dt[:20] != F64LE or any(dt[20:]):
            die(f"{name} datatype {dt.hex()}")
        if info["layout_class"] != 1 or info["filters"]:
            die(f"{name} not contiguous/unfiltered")
    if len(data["shape"]) != 1 or tuple(ts["shape"]) != tuple(data["shape"]):
        die(f"shape {data['shape']} / {ts['shape']}")
    rows = data["shape"][0]
    if data["contiguous_size"] != 8 * rows or ts["contiguous_size"] != 8 * rows:
        die("contiguous sizes")
    da = data["attributes"]
    if da.get("conversion") != 1.0 or da.get("unit") != "(degree)" or da.get("offset", 0.0) != 0.0:
        die(f"data attributes {da}")
    if ts["attributes"].get("unit") != "seconds":
        die("timestamps unit")
    return {"rows": rows, "data_address": data["contiguous_address"], "data_bytes": data["contiguous_size"],
            "timestamps_address": ts["contiguous_address"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    args = ap.parse_args()
    root, recipe = args.data_root, args.recipe_dir
    dl = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID

    with (recipe / "sessions.tsv").open(encoding="utf-8", newline="") as handle:
        sessions = list(csv.DictReader(handle, delimiter="\t"))
    listing = json.loads((dl / "metadata" / "assets_listing.json").read_text(encoding="utf-8"))["results"]
    if len(listing) != N or len(sessions) != N:
        die(f"listing has {len(listing)} assets, sessions.tsv {len(sessions)}")
    by_path = sorted(listing, key=lambda r: r["path"])
    for s, r in zip(sessions, by_path):
        if (r["asset_id"], r["path"], str(r["size"]), r["blob"]) != \
                (s["asset_id"], s["path"], s["size_bytes"], s["blob_id"]):
            die(f"listing entry {r['path']} differs from sessions.tsv")

    ranges: dict[tuple[str, str], dict[str, str]] = {}
    with (dl / "data_ranges.tsv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            ranges[(row["asset_id"], row["kind"])] = row
    shas: dict[tuple[str, str], str] = {}
    with (dl / "range_sha256.tsv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            shas[(row["asset_id"], row["kind"])] = row["sha256"]
    if len(ranges) != 2 * N or set(ranges) != set(shas):
        die("data_ranges.tsv / range_sha256.tsv incomplete")

    index_rows = [json.loads(line) for line in
                  (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines()]
    if len(index_rows) != N:
        die(f"index has {len(index_rows)} rows, expected {N}")
    seen: set[str] = set()
    total_bytes = total_values = total_nan = 0
    for s, row in zip(sessions, index_rows):
        aid, label = s["asset_id"], s["session_label"]
        size = int(s["size_bytes"])
        layout = walk(H.BlockStore(dl / "sessions" / aid / "meta", size), size)
        for key, value in layout.items():
            if int(s[key]) != value:
                die(f"{label} {key} {value} != pinned {s[key]}")
        d = ranges[(aid, "data")]
        if (int(d["start"]), int(d["end"])) != (layout["data_address"], layout["data_address"] + layout["data_bytes"] - 1):
            die(f"{label} data range mismatch")
        t = ranges[(aid, "timestamps")]
        if (int(t["start"]), int(t["end"])) != (layout["timestamps_address"], layout["timestamps_address"] + 8 * layout["rows"] - 1):
            die(f"{label} timestamps range mismatch")
        raw = (dl / d["local_path"]).read_bytes()
        tsr = (dl / t["local_path"]).read_bytes()
        if len(raw) != layout["data_bytes"] or hashlib.sha256(raw).hexdigest() != shas[(aid, "data")]:
            die(f"{label} data span size/sha mismatch")
        if len(tsr) != 8 * layout["rows"] or hashlib.sha256(tsr).hexdigest() != shas[(aid, "timestamps")]:
            die(f"{label} timestamps span size/sha mismatch")
        try:
            stats = values_independent(raw)
            tstats = timestamps_independent(tsr, layout["rows"])
        except ValueError as exc:
            die(f"{label}: {exc}")
        name = f"{label}.bin"
        sample = (sample_dir / name).read_bytes()
        if sample != raw:
            die(f"{label} sample bytes differ from the stored float64 span")
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            die(f"{label} duplicate sample")
        seen.add(digest)
        for key in REQUIRED:
            if key not in row:
                die(f"{label} index row lacks {key}")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(sample), "value_count": layout["rows"],
            "sha256": digest, "shape": [layout["rows"]], "session_label": label, "subject": s["subject"],
            "session_date": s["session_date"], "asset_id": aid, "order": int(s["order"]), **stats, **tstats,
        }
        for key, value in want.items():
            if row.get(key) != value:
                die(f"{label} index {key}={row.get(key)!r} != {value!r}")
        total_bytes += len(sample)
        total_values += layout["rows"]
        total_nan += stats["nan_count"]
        print(f"verified {label} n={layout['rows']} nan={stats['nan_count']} "
              f"range={stats['min']:.3f}..{stats['max']:.3f} trials={tstats['trials']}")

    files = sorted(p.name for p in sample_dir.iterdir())
    if files != sorted(f"{s['session_label']}.bin" for s in sessions):
        die("sample directory content differs from the expected session set")
    aggregate = hashlib.sha256("".join(r["sha256"] for r in index_rows).encode("ascii")).hexdigest()
    ingest = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if (ingest["aggregate_sha256"], ingest["bytes"], ingest["samples"], ingest["values"], ingest["nan_count"]) != \
            (aggregate, total_bytes, N, total_values, total_nan):
        die("ingest_stats.json disagrees")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    if len(series) != 1:
        die("manifest series missing")
    if series[0]["sample_count"] != N or series[0]["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {N}/{total_bytes}")
    pinned = manifest["processing"].get("expected_aggregate_sha256", "")
    if pinned and pinned != aggregate:
        die(f"aggregate sha {aggregate} != manifest {pinned}")
    print(f"verify ok: {N} samples, {total_values} values, {total_bytes} bytes, {total_nan} NaN kept, "
          f"aggregate {aggregate}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
