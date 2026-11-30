#!/usr/bin/env python3
"""Plan, inventory and build the DANDI:000013 whisker base-angle samples.

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate the live DANDI version/asset JSON against
                  sessions.tsv (all 52 session NWB files of the version)
  meta-plan       walk the HDF5 metadata of every pinned session over locally
                  cached 64 KiB blocks; exit 3 with block_requests.tsv listing
                  the blocks still needed, or exit 0 after checking every
                  structural pin and writing data_ranges.tsv (the exact byte
                  spans of /acquisition/behavior/theta_at_base/data and
                  /timestamps)
  inventory       check every fetched span (value policy, timestamps) and
                  record its SHA-256
  build           emit one float64 sample per session (the stored bytes) + index
"""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000013_whisker_base_angle_f64"
SERIES_ID = "whisker_theta_at_base_deg_f64"
DANDISET = "DANDI:000013"
VERSION = "0.220126.2143"
DATASET_NAME = "Low-noise encoding of active touch by layer 4 in the somatosensory cortex"
LICENSE = ["spdx:CC-BY-4.0"]
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
SPECIES = "House mouse"
EXIT_NEED_BLOCKS = 3

N_ASSETS = 52
ASSET_PATH_RE = re.compile(
    r"sub-([a-z0-9]+)/sub-\1_(ses-(\d{8})(?:_obj-[0-9a-z]+)?)_behavior\+icephys(?:\+ogen)?\.nwb")

BEHAVIOR_GROUP = "/acquisition/behavior"
THETA_GROUP = "/acquisition/behavior/theta_at_base"
THETA_DESCRIPTION = "(degree) the angle of the whisker base relative to medialateral axis of the animal"
THETA_UNIT = "(degree)"

# Value policy. Tracking dropouts are stored as NaN; every NaN in the probed
# sessions has the bit pattern 0xFFF8000000000000 and is kept as stored. Any
# other NaN payload, +-Inf, or a finite angle outside +-180 degrees is fatal.
NAN_BITS = 0xFFF8000000000000
EXP_MASK = 0x7FF0000000000000
ANGLE_LIMIT = 180.0
MAX_NAN_FRACTION = 0.10      # degenerate-sample guard (probed sessions: 0 .. 0.0008)
MIN_DISTINCT_FINITE = 1000   # degenerate-sample guard

# Timestamps (validation and index only): 1 ms video frames inside a trial,
# >= 0.1 s gaps between trials. Any other positive step is counted as
# irregular; a non-positive or NaN step is fatal; at least 99% of the steps
# must be 1 ms frames (the 1 kHz claim).
FRAME_STEP = 0.001
FRAME_TOL = 1e-6
TRIAL_GAP_MIN = 0.1
MIN_FRAME_SHARE = 0.99


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


# --------------------------------------------------------------------- pins
def blob_url(blob_id: str) -> str:
    return f"{S3_PREFIX}{blob_id[:3]}/{blob_id[3:6]}/{blob_id}"


INT_FIELDS = ("order", "size_bytes", "rows", "data_address", "data_bytes", "timestamps_address")


def load_sessions(recipe_dir: Path) -> list[dict[str, object]]:
    with (recipe_dir / "sessions.tsv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    sessions = []
    for row in rows:
        session: dict[str, object] = dict(row)
        for key in INT_FIELDS:
            session[key] = int(row[key])
        session["url"] = blob_url(str(row["blob_id"]))
        sessions.append(session)
    if len(sessions) != N_ASSETS:
        fail(f"sessions.tsv has {len(sessions)} rows, expected {N_ASSETS}")
    if [s["order"] for s in sessions] != list(range(1, len(sessions) + 1)):
        fail("sessions.tsv order column must be 1..n")
    if [s["path"] for s in sessions] != sorted(s["path"] for s in sessions):
        fail("sessions.tsv is not sorted by path")
    if len({s["asset_id"] for s in sessions}) != len(sessions) or \
            len({s["session_label"] for s in sessions}) != len(sessions):
        fail("sessions.tsv has duplicate assets or labels")
    for s in sessions:
        match = ASSET_PATH_RE.fullmatch(str(s["path"]))
        if not match or s["subject"] != match.group(1) or \
                s["session_label"] != f"sub-{match.group(1)}_{match.group(2)}":
            fail(f"bad path/subject/label {s['path']} {s['subject']} {s['session_label']}")
        d = match.group(3)
        if s["session_date"] != f"{d[:4]}-{d[4:6]}-{d[6:]}":
            fail(f"session_date {s['session_date']} does not match {s['path']}")
        if s["data_bytes"] != 8 * s["rows"] or s["rows"] <= 0:
            fail(f"{s['session_label']}: data_bytes != 8 x rows")
    return sessions


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "sessions" / str(session["asset_id"])


def data_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "theta_data.bin"


def timestamps_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "theta_timestamps.bin"


# ------------------------------------------------------------ check-metadata
def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    meta = download_dir / "metadata"
    version = json.loads((meta / "dandiset_version.json").read_text(encoding="utf-8"))
    if version.get("identifier") != DANDISET or version.get("version") != VERSION:
        fail(f"unexpected dandiset identity {version.get('identifier')} {version.get('version')}")
    if version.get("name") != DATASET_NAME:
        fail(f"unexpected dandiset name {version.get('name')!r}")
    if version.get("license") != LICENSE:
        fail(f"unexpected license {version.get('license')}")
    statuses = [item.get("status") for item in version.get("access", [])]
    if statuses != ["dandi:OpenAccess"]:
        fail(f"unexpected access {statuses}")
    sessions = load_sessions(recipe_dir)
    listing = json.loads((meta / "assets_listing.json").read_text(encoding="utf-8"))
    results = listing.get("results", [])
    if listing.get("next") or listing.get("count") != len(results) or len(results) != N_ASSETS:
        fail(f"asset listing is paginated or has {len(results)} != {N_ASSETS} assets")
    for r in results:
        if not ASSET_PATH_RE.fullmatch(r["path"]):
            fail(f"unexpected asset path {r['path']}")
    ordered = sorted(results, key=lambda r: r["path"])
    if [r["asset_id"] for r in ordered] != [s["asset_id"] for s in sessions]:
        fail("live asset listing differs from sessions.tsv (all assets are kept)")
    for session, listed in zip(sessions, ordered):
        if listed["path"] != session["path"] or listed["size"] != session["size_bytes"] \
                or listed["blob"] != session["blob_id"]:
            fail(f"asset listing entry for {session['asset_id']} differs from sessions.tsv")
        asset = json.loads((meta / f"asset_{session['asset_id']}.json").read_text(encoding="utf-8"))
        participant = (asset.get("wasAttributedTo") or [{}])[0]
        checks = {
            "identifier": (asset.get("identifier"), session["asset_id"]),
            "path": (asset.get("path"), session["path"]),
            "contentSize": (asset.get("contentSize"), session["size_bytes"]),
            "dandi-etag": (asset.get("digest", {}).get("dandi:dandi-etag"), session["dandi_etag"]),
            "sha2-256": (asset.get("digest", {}).get("dandi:sha2-256"), session["sha256"]),
            "encodingFormat": (asset.get("encodingFormat"), "application/x-nwb"),
            "subject": (participant.get("identifier"), session["subject"]),
            "species": ((participant.get("species") or {}).get("name"), SPECIES),
        }
        for name, (seen, want) in checks.items():
            if seen != want:
                fail(f"asset {session['asset_id']} {name}: {seen!r} != pinned {want!r}")
        if session["url"] not in asset.get("contentUrl", []):
            fail(f"asset {session['asset_id']} contentUrl does not list {session['url']}")
        if [a.get("status") for a in asset.get("access", [])] != ["dandi:OpenAccess"]:
            fail(f"asset {session['asset_id']} is not OpenAccess")
    print(f"metadata ok: {DANDISET}/{VERSION} {LICENSE[0]} OpenAccess, all {len(sessions)} session NWBs "
          f"matching every pin")


# ----------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    """Exact datatype message match; HDF5 may zero-pad the message to 8 bytes."""
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def read_layout(f: H.H5File) -> dict[str, int]:
    """Resolve and validate /acquisition/behavior/theta_at_base of one session file."""
    behavior = f.resolve(BEHAVIOR_GROUP)
    battrs = f.attributes(f.messages(behavior))
    if battrs.get("neurodata_type") != "BehavioralTimeSeries":
        raise ValueError(f"behavior neurodata_type {battrs.get('neurodata_type')!r}")
    group = f.resolve(THETA_GROUP)
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "TimeSeries":
        raise ValueError(f"theta_at_base neurodata_type {attrs.get('neurodata_type')!r}")
    if attrs.get("description") != THETA_DESCRIPTION:
        raise ValueError(f"theta_at_base description {attrs.get('description')!r}")
    links = f.group_links(group)
    for name in ("data", "timestamps"):
        if links.get(name) is None:
            raise ValueError(f"{THETA_GROUP}/{name} missing or a soft link")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"theta_at_base/data shape {shape} is not 1-D")
    if not same_type(data["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 1 or data["filters"]:
        raise ValueError("theta_at_base/data is not contiguous and unfiltered")
    if int(data["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("data contiguous size != 8 x N")
    da = data["attributes"]
    if da.get("conversion") != 1.0 or da.get("offset", 0.0) != 0.0:
        raise ValueError(f"data conversion/offset {da.get('conversion')}/{da.get('offset')} != 1/0")
    if da.get("unit") != THETA_UNIT:
        raise ValueError(f"data unit {da.get('unit')!r} != {THETA_UNIT!r}")
    ts = f.dataset(links["timestamps"])
    if tuple(ts["shape"]) != shape:
        raise ValueError(f"timestamps shape {tuple(ts['shape'])} != {shape}")
    if not same_type(ts["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError("timestamps datatype is not H5T_IEEE_F64LE")
    if ts["layout_class"] != 1 or ts["filters"] or int(ts["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("timestamps are not contiguous/unfiltered 8 x N bytes")
    if ts["attributes"].get("unit") != "seconds":
        raise ValueError(f"timestamps unit {ts['attributes'].get('unit')!r}")
    if int(data["contiguous_address"]) + 8 * shape[0] > f.size or \
            int(ts["contiguous_address"]) + 8 * shape[0] > f.size:
        raise ValueError("data or timestamps span runs past the end of the file")
    return {
        "rows": shape[0],
        "data_address": int(data["contiguous_address"]),
        "data_bytes": int(data["contiguous_size"]),
        "timestamps_address": int(ts["contiguous_address"]),
    }


# --------------------------------------------------------------- meta-plan
def meta_plan(download_dir: Path, recipe_dir: Path) -> int:
    sessions = load_sessions(recipe_dir)
    requests = []
    layouts = {}
    for session in sessions:
        store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]))
        try:
            layouts[session["asset_id"]] = read_layout(H.H5File(store, int(session["size_bytes"])))
        except H.MissingBlock as missing:
            start, end = store.block_span(missing.index)
            requests.append((session["asset_id"], missing.index, start, end - 1, session["url"],
                             session["size_bytes"], session["dandi_etag"]))
        except ValueError as exc:
            fail(f"session {session['session_label']}: {exc} (chunked/filtered or changed file; not guessing)")
    if requests:
        with (download_dir / "block_requests.tsv").open("w", encoding="utf-8") as handle:
            handle.write("asset_id\tblock\tstart\tend\turl\ttotal\tetag\n")
            for row in requests:
                handle.write("\t".join(map(str, row)) + "\n")
        print(f"meta-plan: {len(requests)} sessions still need metadata blocks")
        return EXIT_NEED_BLOCKS
    rows = []
    for session in sessions:
        layout = layouts[session["asset_id"]]
        for key, value in layout.items():
            if session[key] != value:
                fail(f"session {session['session_label']} {key}={value} != pinned {session[key]}")
        rows.append((session["asset_id"], "data", layout["data_address"],
                     layout["data_address"] + layout["data_bytes"] - 1, session["url"],
                     session["size_bytes"], session["dandi_etag"],
                     str(data_path(download_dir, session).relative_to(download_dir))))
        rows.append((session["asset_id"], "timestamps", layout["timestamps_address"],
                     layout["timestamps_address"] + 8 * layout["rows"] - 1, session["url"],
                     session["size_bytes"], session["dandi_etag"],
                     str(timestamps_path(download_dir, session).relative_to(download_dir))))
    with (download_dir / "data_ranges.tsv").open("w", encoding="utf-8") as handle:
        handle.write("asset_id\tkind\tstart\tend\turl\ttotal\tetag\tlocal_path\n")
        for row in rows:
            handle.write("\t".join(map(str, row)) + "\n")
    total = sum(r[3] - r[2] + 1 for r in rows)
    print(f"meta-plan: {len(sessions)} sessions resolved, {len(rows)} ranges, {total} bytes")
    return 0


# ------------------------------------------------------------ value checks
def theta_stats(raw: bytes) -> dict[str, object]:
    """Apply the value policy to one little-endian float64 span and return its statistics.

    Raises ValueError on +-Inf, a NaN other than 0xFFF8000000000000, a finite
    value outside +-180 degrees, more than 10% NaN or fewer than 1000 distinct
    finite values.
    """
    if len(raw) % 8 or not raw:
        raise ValueError("float64 payload length is not a positive multiple of 8")
    words = array.array("Q")
    words.frombytes(raw)
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        words.byteswap()
        values.byteswap()
    nan_count = 0
    run = longest = 0
    for position, word in enumerate(words):
        if word & EXP_MASK == EXP_MASK:
            if word != NAN_BITS:
                raise ValueError(f"non-finite value bits {word:#018x} at {position} (only {NAN_BITS:#018x} NaN allowed)")
            nan_count += 1
            run += 1
            if run > longest:
                longest = run
        else:
            run = 0
    finite = array.array("d", (v for v, w in zip(values, words) if w != NAN_BITS))
    if not finite:
        raise ValueError("no finite values")
    lo, hi = min(finite), max(finite)
    if lo < -ANGLE_LIMIT or hi > ANGLE_LIMIT:
        raise ValueError(f"finite angle range {lo}..{hi} exceeds +-{ANGLE_LIMIT}")
    nan_fraction = nan_count / len(values)
    if nan_fraction > MAX_NAN_FRACTION:
        raise ValueError(f"NaN fraction {nan_fraction:.4f} > {MAX_NAN_FRACTION}")
    distinct = len(set(finite))
    if distinct < MIN_DISTINCT_FINITE:
        raise ValueError(f"only {distinct} distinct finite values")
    as_f32 = array.array("f", finite)
    f32_exact = sum(1 for a, b in zip(finite, as_f32) if a == b)
    repeats = sum(1 for a, b in zip(values, values[1:]) if a == b)  # NaN != NaN: not counted
    return {
        "min": lo,
        "max": hi,
        "nan_count": nan_count,
        "nan_fraction": round(nan_fraction, 8),
        "max_nan_run": longest,
        "distinct_finite_values": distinct,
        "float32_exact_values": f32_exact,
        "repeated_consecutive_values": repeats,
        "finite_sum": math.fsum(finite),
    }


def timestamp_stats(raw: bytes, rows: int) -> dict[str, object]:
    """Classify timestamp steps; fatal on non-increasing/NaN steps or < 99% 1 ms frames."""
    t = array.array("d")
    t.frombytes(raw)
    if sys.byteorder != "little":
        t.byteswap()
    if len(t) != rows:
        raise ValueError(f"{len(t)} timestamps, expected {rows}")
    if not all(math.isfinite(x) for x in t):
        raise ValueError("non-finite timestamp")
    frames = gaps = irregular = 0
    for a, b in zip(t, t[1:]):
        step = b - a
        if not step > 0.0:
            raise ValueError(f"non-increasing timestamp step {step!r}")
        if abs(step - FRAME_STEP) <= FRAME_TOL:
            frames += 1
        elif step >= TRIAL_GAP_MIN:
            gaps += 1
        else:
            irregular += 1
    steps = max(1, rows - 1)
    if frames / steps < MIN_FRAME_SHARE:
        raise ValueError(f"only {frames}/{steps} steps are 1 ms frames")
    return {
        "trials": gaps + 1,
        "frame_steps": frames,
        "trial_gaps": gaps,
        "irregular_steps": irregular,
        "first_time_s": t[0],
        "last_time_s": t[-1],
    }


def read_exact(path: Path, size: int) -> bytes:
    data = path.read_bytes()
    if len(data) != size:
        fail(f"{path} has {len(data)} bytes, expected {size}")
    return data


# --------------------------------------------------------------- inventory
def inventory(download_dir: Path, recipe_dir: Path) -> None:
    lines = ["asset_id\tkind\tbytes\tsha256"]
    total = nans = 0
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        raw = read_exact(data_path(download_dir, session), int(session["data_bytes"]))
        ts = read_exact(timestamps_path(download_dir, session), 8 * int(session["rows"]))
        try:
            stats = theta_stats(raw)
            tstats = timestamp_stats(ts, int(session["rows"]))
        except ValueError as exc:
            fail(f"session {label}: {exc}")
        nans += int(stats["nan_count"])
        print(f"inventory {label} rows={session['rows']} nan={stats['nan_count']} "
              f"range={stats['min']:.3f}..{stats['max']:.3f} trials={tstats['trials']} "
              f"irregular_steps={tstats['irregular_steps']}")
        for kind, blob in (("data", raw), ("timestamps", ts)):
            lines.append(f"{session['asset_id']}\t{kind}\t{len(blob)}\t{hashlib.sha256(blob).hexdigest()}")
            total += len(blob)
    (download_dir / "range_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {len(lines) - 1} ranges, {total} bytes, {nans} NaN dropouts, value policy satisfied")


# ------------------------------------------------------------------- build
def build(data_root: Path, recipe_dir: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for path in (sample_dir, index_dir, filtered_dir):
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True)
    rows = []
    seen: set[str] = set()
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        raw = read_exact(data_path(download_dir, session), int(session["data_bytes"]))
        ts = read_exact(timestamps_path(download_dir, session), 8 * int(session["rows"]))
        try:
            stats = theta_stats(raw)
            tstats = timestamp_stats(ts, int(session["rows"]))
        except ValueError as exc:
            fail(f"session {label}: {exc}")
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            fail(f"duplicate sample {label}")
        seen.add(digest)
        name = f"{label}.bin"
        # The stored little-endian float64 bytes are the sample, unchanged.
        (sample_dir / name).write_bytes(raw)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": len(raw) // 8,
            "sha256": digest,
            "shape": [int(session["rows"])],
            "axes": ["video_frame_1khz"],
            "unit": "degree",
            "session_label": label,
            "subject": session["subject"],
            "session_date": session["session_date"],
            "asset_id": session["asset_id"],
            "order": session["order"],
            **stats,
            **tstats,
        })
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    values = sum(r["value_count"] for r in rows)
    nan_total = sum(r["nan_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "subjects": len({r["subject"] for r in rows}),
        "values": values,
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "nan_count": nan_total,
        "nan_fraction": round(nan_total / values, 8),
        "max_nan_run": max(r["max_nan_run"] for r in rows),
        "float32_exact_values": sum(r["float32_exact_values"] for r in rows),
        "trials": sum(r["trials"] for r in rows),
        "irregular_steps": sum(r["irregular_steps"] for r in rows),
        "value_count_min": min(r["value_count"] for r in rows),
        "value_count_max": max(r["value_count"] for r in rows),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["check-metadata", "meta-plan", "inventory", "build"])
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        build(args.data_root, args.recipe_dir)
        return 0
    if args.command == "check-metadata":
        check_metadata(args.download_dir, args.recipe_dir)
        return 0
    if args.command == "meta-plan":
        return meta_plan(args.download_dir, args.recipe_dir)
    inventory(args.download_dir, args.recipe_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
