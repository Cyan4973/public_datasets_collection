#!/usr/bin/env python3
"""Independent verification of the DANDI:000678 online pupil-diameter float64 samples.

Re-derives everything from the cached download without pupil.py:
  * requires the cached asset listing to hold exactly the 391 sessions of
    sessions.tsv (path order), with the pinned size and blob;
  * re-walks each session's HDF5 metadata with its own navigation over the
    low-level reader and requires attributes/dtype/shape/layout/filters/
    addresses to equal the pins and data_ranges.tsv;
  * re-checks the SHA-256 of every fetched span;
  * re-applies the value policy with a different method (struct.iter_unpack,
    math.isnan/isinf/copysign, per-NaN byte check, struct float32 round trip,
    decimal string formatting for the 6-decimal lattice): only quiet NaN
    without payload, no +-Inf, no negative value, nothing above 1000 px,
    NaN share <= 0.10, zero share <= 0.20, >= 1000 distinct finite values,
    >= 99.9% of finite values on the 6-decimal lattice, no duplicate sample;
  * re-applies the frame-clock policy to the timestamps;
  * re-confirms the two pinned failed-fit sessions are >= 99% exact 0.0 and
    have no sample;
  * byte-compares every sample with its source span (the sample is the stored
    float64 bytes, unchanged);
  * recomputes every index field and the summary, and checks the sample-file
    set and the manifest's sample_count / total_size_bytes /
    expected_aggregate_sha256.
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

DATASET_ID = "dandi_000678_mouse_pupil_diameter_f64"
SERIES_ID = "pupil_diameter_online_px_f64"
N = 391
# Pinned failed-fit sessions (constant 0.0 traces): excluded from the output;
# verify re-confirms that each holds >= 99% exact +0.0 values.
EXCLUDED = {
    "sub-BW046_ses-20211118T084349": "68ede3e1-918f-4bde-8fad-afc5da7ad3c0",
    "sub-BW071_ses-20220717T143625": "5a6d604f-7ed4-41f9-a830-8336a8ae8492",
}
N_EMIT = N - len(EXCLUDED)
ZERO8 = bytes(8)
BLOCK = 4096
DESCRIPTION = ("Pixel length of the long axis of the pupil per frame calculated online "
               "during behavioral performance.")
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
QUIET_NAN = {struct.pack("<Q", 0x7FF8000000000000), struct.pack("<Q", 0xFFF8000000000000)}
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def values_independent(raw: bytes) -> dict[str, object]:
    if not raw or len(raw) % 8:
        raise ValueError("span length")
    count = len(raw) // 8
    nan_count = run = longest = zeros = f32_exact = repeats = 0
    lo, hi = math.inf, -math.inf
    counts: dict[float, int] = {}
    finite: list[float] = []
    previous = None
    for i, (v,) in enumerate(struct.iter_unpack("<d", raw)):
        if math.isinf(v):
            raise ValueError(f"infinite value at {i}")
        if math.isnan(v):
            if raw[8 * i: 8 * i + 8] not in QUIET_NAN:
                raise ValueError(f"NaN payload {raw[8 * i: 8 * i + 8][::-1].hex()} at {i}")
            nan_count += 1
            run += 1
            longest = max(longest, run)
            previous = None
            continue
        run = 0
        if math.copysign(1.0, v) < 0:
            raise ValueError(f"negative value {v!r} at {i}")
        if v == 0.0:
            zeros += 1
        if previous is not None and v == previous:
            repeats += 1
        previous = v
        lo = min(lo, v)
        hi = max(hi, v)
        counts[v] = counts.get(v, 0) + 1
        finite.append(v)
        if struct.unpack("<f", struct.pack("<f", v))[0] == v:
            f32_exact += 1
    if not finite:
        raise ValueError("no finite values")
    if hi > 1000.0:
        raise ValueError(f"max {hi} px")
    if nan_count / count > 0.10:
        raise ValueError(f"NaN share {nan_count / count}")
    if zeros / count > 0.20:
        raise ValueError(f"zero share {zeros / count}")
    if len(counts) < 1000:
        raise ValueError(f"{len(counts)} distinct finite values")
    # A double is on the 6-decimal lattice when its shortest repr round-trips
    # through a 6-decimal string.
    lattice = sum(n for v, n in counts.items() if float(f"{v:.6f}") == v)
    if lattice < 0.999 * len(finite):
        raise ValueError(f"{lattice}/{len(finite)} values on the 6-decimal lattice")
    positive = sorted(v for v in finite if v > 0.0)
    return {
        "min": lo, "max": hi, "median_positive": positive[len(positive) // 2] if positive else 0.0,
        "nan_count": nan_count, "nan_fraction": round(nan_count / count, 8), "max_nan_run": longest,
        "zero_count": zeros, "distinct_finite_values": len(counts), "six_decimal_values": lattice,
        "float32_exact_values": f32_exact, "repeated_consecutive_values": repeats,
        "finite_sum": math.fsum(finite),
    }


def timestamps_independent(raw: bytes, rows: int) -> dict[str, object]:
    t = [v for (v,) in struct.iter_unpack("<d", raw)]
    if len(t) != rows or rows < 2:
        raise ValueError("timestamp count")
    if any(math.isnan(x) or math.isinf(x) for x in t):
        raise ValueError("non-finite timestamp")
    steps = [t[i + 1] - t[i] for i in range(rows - 1)]
    if any(not s > 0.0 for s in steps):
        raise ValueError("non-increasing timestamps")
    ordered = sorted(steps)
    median = ordered[(rows - 1) // 2]
    if median < 0.030 or median > 0.040:
        raise ValueError(f"median step {median}")
    in_band = len([s for s in steps if 0.020 <= s <= 0.050])
    if in_band < 0.90 * len(steps):
        raise ValueError(f"{in_band} steps in band")
    if ordered[-1] > 60.0:
        raise ValueError(f"max step {ordered[-1]}")
    return {"first_time_s": t[0], "last_time_s": t[-1], "median_step_s": median, "steps_in_band": in_band,
            "long_steps": len([s for s in steps if s > 0.2]), "max_step_s": ordered[-1]}


def walk(store: H.BlockStore, size: int) -> dict[str, int]:
    f = H.H5File(store, size)
    address = f.root_header
    for part in ("acquisition", "pupil_diameter"):
        target = f.group_links(address).get(part)
        if target is None:
            die(f"{part} missing or a soft link")
        address = target
    attrs = f.attributes(f.messages(address))
    if attrs.get("description") != DESCRIPTION or attrs.get("neurodata_type") != "TimeSeries":
        die(f"pupil_diameter attributes {attrs.get('description')!r} {attrs.get('neurodata_type')!r}")
    links = f.group_links(address)
    if links.get("data") is None or links.get("timestamps") is None:
        die("pupil_diameter data/timestamps missing")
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
    if da.get("conversion") != 1.0 or da.get("unit") != "pixels" or da.get("offset", 0.0) != 0.0:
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
        if r["metadata"]["digest"]["dandi:sha2-256"] != s["sha256"]:
            die(f"listing sha2-256 of {r['path']} differs from sessions.tsv")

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
    if len(index_rows) != N_EMIT:
        die(f"index has {len(index_rows)} rows, expected {N_EMIT}")
    index_iter = iter(index_rows)
    excluded_seen: list[str] = []
    seen: set[str] = set()
    total_bytes = total_values = total_zero = total_nan = 0
    for s in sessions:
        aid, label = s["asset_id"], s["session_label"]
        size = int(s["size_bytes"])
        layout = walk(H.BlockStore(dl / "sessions" / aid / "meta", size, BLOCK), size)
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
        if label in EXCLUDED:
            if EXCLUDED[label] != aid:
                die(f"{label} excluded asset id mismatch")
            dead = sum(1 for k in range(0, len(raw), 8) if raw[k:k + 8] == ZERO8)
            if dead < 0.99 * layout["rows"]:
                die(f"{label} pinned as failed-fit but only {dead}/{layout['rows']} values are 0.0")
            try:
                timestamps_independent(tsr, layout["rows"])
            except ValueError as exc:
                die(f"{label}: {exc}")
            if (sample_dir / f"{label}.bin").exists():
                die(f"{label} is excluded but has a sample file")
            excluded_seen.append(label)
            print(f"excluded {label}: {dead}/{layout['rows']} values 0.0")
            continue
        row = next(index_iter, None)
        if row is None:
            die("index ended early")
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
            "session_start": s["session_start"], "asset_id": aid, "order": int(s["order"]), **stats, **tstats,
        }
        for key, value in want.items():
            if row.get(key) != value:
                die(f"{label} index {key}={row.get(key)!r} != {value!r}")
        total_bytes += len(sample)
        total_values += layout["rows"]
        total_zero += stats["zero_count"]
        total_nan += stats["nan_count"]
        print(f"verified {label} n={layout['rows']} zeros={stats['zero_count']} "
              f"range={stats['min']:.3f}..{stats['max']:.3f} step={tstats['median_step_s']:.5f}")

    files = sorted(p.name for p in sample_dir.iterdir())
    if sorted(excluded_seen) != sorted(EXCLUDED):
        die(f"excluded sessions {excluded_seen} differ from the pinned set")
    if files != sorted(f"{s['session_label']}.bin" for s in sessions if s["session_label"] not in EXCLUDED):
        die("sample directory content differs from the expected session set")
    aggregate = hashlib.sha256("".join(r["sha256"] for r in index_rows).encode("ascii")).hexdigest()
    ingest = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if (ingest["aggregate_sha256"], ingest["bytes"], ingest["samples"], ingest["values"], ingest["zero_count"],
            ingest["nan_count"]) != (aggregate, total_bytes, N_EMIT, total_values, total_zero, total_nan) \
            or sorted(ingest["excluded_failed_fit_sessions"]) != sorted(EXCLUDED):
        die("ingest_stats.json disagrees")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one pupil series")
    if series[0]["sample_count"] != N_EMIT or series[0]["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
            f"!= realized {N_EMIT}/{total_bytes}")
    pinned = manifest["processing"].get("expected_aggregate_sha256", "")
    if pinned and pinned != aggregate:
        die(f"aggregate sha {aggregate} != manifest {pinned}")
    print(f"verify ok: {N_EMIT} samples ({len(EXCLUDED)} failed-fit sessions excluded), {total_values} values, {total_bytes} bytes, {total_zero} failed-fit zeros "
          f"and {total_nan} NaN kept, aggregate {aggregate}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
