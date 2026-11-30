#!/usr/bin/env python3
"""Plan, inventory and build the LINK (DANDI:001201) threshold-crossing samples.

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate the live DANDI version/asset JSON against
                  sessions.tsv and recompute the equal-rank session selection
  meta-plan       walk the HDF5 metadata of every pinned session over locally
                  cached 64 KiB blocks; exit 3 with block_requests.tsv listing
                  the blocks still needed, or exit 0 after checking every
                  structural pin and writing data_ranges.tsv (the exact byte
                  spans of /analysis/ThresholdCrossings/data and /timestamps)
  inventory       check every fetched span (value domain, timestamps) and
                  record its SHA-256
  build           emit one uint8 sample per session + index
"""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import re
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001201_link_utah_threshold_crossings_u8"
SERIES_ID = "link_utah_m1_threshold_crossings_20ms_u8"
DANDISET = "DANDI:001201"
VERSION = "0.261026.1912"
DATASET_NAME = "LINK: Long-Term Intracortical Neural Activity and Kinematics"
LICENSE = ["spdx:CC-BY-4.0"]
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
SUBJECT = "Monkey N"
EXIT_NEED_BLOCKS = 3

# Selection rule: K sessions at equal rank spacing over the N path-sorted assets.
N_ASSETS = 312
K_SESSIONS = 60
ASSET_PATH_RE = re.compile(r"sub-Monkey-N/sub-Monkey-N_(ses-(\d{8})(?:_obj-[0-9a-z]+)?)_ecephys\.nwb")

TC_GROUP = "/analysis/ThresholdCrossings"
TC_DESCRIPTION = "Threshold crossings (threshold = -4.5RMS) across time, in 20ms bins"
CHANNELS = 96
VALUE_MAX = 255
# Timestamp steps: 20 ms bins written with millisecond rounding (0.019-0.021 s);
# a larger step is a recording pause between bins (counted, pinned).
STEP_MIN = 0.0185
STEP_MAX = 0.0215

# f64 bit pattern -> uint8 for exactly the values 0.0 .. 255.0. Anything else
# (fractions, negatives, -0.0, >255, NaN, Inf) is absent and therefore fatal.
F64_TO_U8 = {struct.unpack("<Q", struct.pack("<d", float(v)))[0]: v for v in range(VALUE_MAX + 1)}


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


# --------------------------------------------------------------------- pins
def blob_url(blob_id: str) -> str:
    return f"{S3_PREFIX}{blob_id[:3]}/{blob_id[3:6]}/{blob_id}"


INT_FIELDS = ("order", "rank", "size_bytes", "rows", "data_address", "data_bytes",
              "timestamps_address", "pauses")


def equal_rank_indices(n: int = N_ASSETS, k: int = K_SESSIONS) -> list[int]:
    """Ranks floor(n * (2j + 1) / (2k)), j = 0..k-1: the centres of k equal strata."""
    return [n * (2 * j + 1) // (2 * k) for j in range(k)]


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
    if [s["order"] for s in sessions] != list(range(1, len(sessions) + 1)):
        fail("sessions.tsv order column must be 1..n")
    if [s["rank"] for s in sessions] != equal_rank_indices():
        fail("sessions.tsv ranks differ from the equal-rank rule")
    if len({s["asset_id"] for s in sessions}) != len(sessions):
        fail("sessions.tsv has duplicate assets")
    for s in sessions:
        match = ASSET_PATH_RE.fullmatch(str(s["path"]))
        if not match or match.group(1) != s["session_label"]:
            fail(f"bad path/label {s['path']} {s['session_label']}")
        d = match.group(2)
        if s["session_date"] != f"{d[:4]}-{d[4:6]}-{d[6:]}":
            fail(f"session_date {s['session_date']} does not match {s['path']}")
        if s["data_bytes"] != 8 * CHANNELS * s["rows"]:
            fail(f"{s['session_label']}: data_bytes != 8 x 96 x rows")
    return sessions


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "sessions" / str(session["asset_id"])


def data_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "tc_data.bin"


def timestamps_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "tc_timestamps.bin"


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
    chosen = [ordered[i] for i in equal_rank_indices()]
    if [c["asset_id"] for c in chosen] != [s["asset_id"] for s in sessions]:
        fail("equal-rank selection over the live listing differs from sessions.tsv")
    for session, listed in zip(sessions, chosen):
        if listed["path"] != session["path"] or listed["size"] != session["size_bytes"] \
                or listed["blob"] != session["blob_id"]:
            fail(f"asset listing entry for {session['asset_id']} differs from sessions.tsv")
        asset = json.loads((meta / f"asset_{session['asset_id']}.json").read_text(encoding="utf-8"))
        checks = {
            "identifier": (asset.get("identifier"), session["asset_id"]),
            "path": (asset.get("path"), session["path"]),
            "contentSize": (asset.get("contentSize"), session["size_bytes"]),
            "dandi-etag": (asset.get("digest", {}).get("dandi:dandi-etag"), session["dandi_etag"]),
            "sha2-256": (asset.get("digest", {}).get("dandi:sha2-256"), session["sha256"]),
            "encodingFormat": (asset.get("encodingFormat"), "application/x-nwb"),
        }
        for name, (seen, want) in checks.items():
            if seen != want:
                fail(f"asset {session['asset_id']} {name}: {seen!r} != pinned {want!r}")
        if session["url"] not in asset.get("contentUrl", []):
            fail(f"asset {session['asset_id']} contentUrl does not list {session['url']}")
        if [a.get("status") for a in asset.get("access", [])] != ["dandi:OpenAccess"]:
            fail(f"asset {session['asset_id']} is not OpenAccess")
        subject = (asset.get("wasAttributedTo") or [{}])[0].get("identifier")
        if subject != SUBJECT:
            fail(f"asset {session['asset_id']} subject {subject!r}")
        acq = [g for g in asset.get("wasGeneratedBy", []) if g.get("schemaKey") == "Session"]
        if len(acq) != 1 or not str(acq[0].get("startDate", "")).startswith(str(session["session_date"])):
            fail(f"asset {session['asset_id']} session date {acq} != {session['session_date']}")
        want_desc = f"Neural and behavioral data for target style {session['target_style']}"
        if acq[0].get("description") != want_desc:
            fail(f"asset {session['asset_id']} session description {acq[0].get('description')!r}")
    print(f"metadata ok: {DANDISET}/{VERSION} {LICENSE[0]} OpenAccess, {len(sessions)} of "
          f"{len(results)} session NWBs selected by equal rank and matching every pin")


# ----------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    """Exact datatype message match; HDF5 may zero-pad the message to 8 bytes."""
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def read_layout(f: H.H5File) -> dict[str, int]:
    """Resolve and validate /analysis/ThresholdCrossings of one session file."""
    group = f.resolve(TC_GROUP)
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "ElectricalSeries":
        raise ValueError(f"ThresholdCrossings neurodata_type {attrs.get('neurodata_type')!r}")
    if attrs.get("description") != TC_DESCRIPTION:
        raise ValueError(f"ThresholdCrossings description {attrs.get('description')!r}")
    links = f.group_links(group)
    for name in ("data", "timestamps"):
        if links.get(name) is None:
            raise ValueError(f"{TC_GROUP}/{name} missing or a soft link")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 2 or shape[1] != CHANNELS or shape[0] <= 0:
        raise ValueError(f"ThresholdCrossings/data shape {shape} is not (T, {CHANNELS})")
    if not same_type(data["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 1 or data["filters"]:
        raise ValueError("ThresholdCrossings/data is not contiguous and unfiltered")
    if int(data["contiguous_size"]) != 8 * shape[0] * shape[1]:
        raise ValueError("data contiguous size != 8 x T x 96")
    da = data["attributes"]
    if da.get("conversion") != 1.0 or da.get("offset", 0.0) != 0.0:
        raise ValueError(f"data conversion/offset {da.get('conversion')}/{da.get('offset')} != 1/0")
    ts = f.dataset(links["timestamps"])
    if tuple(ts["shape"]) != (shape[0],):
        raise ValueError(f"timestamps shape {tuple(ts['shape'])} != ({shape[0]},)")
    if not same_type(ts["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError("timestamps datatype is not H5T_IEEE_F64LE")
    if ts["layout_class"] != 1 or ts["filters"] or int(ts["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("timestamps are not contiguous/unfiltered 8 x T bytes")
    if ts["attributes"].get("unit") != "seconds":
        raise ValueError(f"timestamps unit {ts['attributes'].get('unit')!r}")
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
def to_u8(raw: bytes) -> bytes:
    """Narrow little-endian float64 counts to uint8; any value not in {0.0..255.0} is fatal."""
    if len(raw) % 8:
        raise ValueError("float64 payload length is not a multiple of 8")
    words = array.array("Q")
    words.frombytes(raw)
    if sys.byteorder != "little":
        words.byteswap()
    try:
        return bytes(map(F64_TO_U8.__getitem__, words))
    except KeyError as exc:
        bad = struct.unpack("<d", struct.pack("<Q", exc.args[0]))[0]
        raise ValueError(f"value {bad!r} (bits {exc.args[0]:#018x}) is not an integer in 0..{VALUE_MAX}") from None


def timestamp_pauses(raw: bytes, rows: int) -> tuple[int, float, float]:
    """Return (pauses, first, last); fatal on non-increasing or sub-bin steps."""
    t = array.array("d")
    t.frombytes(raw)
    if sys.byteorder != "little":
        t.byteswap()
    if len(t) != rows:
        raise ValueError(f"{len(t)} timestamps, expected {rows}")
    pauses = 0
    for a, b in zip(t, t[1:]):
        step = b - a
        if not step >= STEP_MIN:  # also catches NaN
            raise ValueError(f"timestamp step {step!r} below one 20 ms bin")
        if step > STEP_MAX:
            pauses += 1
    return pauses, t[0], t[-1]


def sample_stats(u8: bytes) -> dict[str, object]:
    top = max(u8)
    counts = [u8.count(bytes([v])) if v <= top else 0 for v in range(VALUE_MAX + 1)]
    present = [v for v, c in enumerate(counts) if c]
    mode = max(range(VALUE_MAX + 1), key=lambda v: counts[v])
    channel_max = [max(u8[c::CHANNELS]) for c in range(CHANNELS)]
    return {
        "min": present[0],
        "max": present[-1],
        "distinct_values": len(present),
        "zero_fraction": round(counts[0] / len(u8), 6),
        "mode_value": mode,
        "mode_share": round(counts[mode] / len(u8), 6),
        "silent_channels": sum(1 for m in channel_max if m == 0),
        "value_sum": sum(v * c for v, c in enumerate(counts)),
    }


def read_exact(path: Path, size: int) -> bytes:
    data = path.read_bytes()
    if len(data) != size:
        fail(f"{path} has {len(data)} bytes, expected {size}")
    return data


# --------------------------------------------------------------- inventory
def inventory(download_dir: Path, recipe_dir: Path) -> None:
    lines = ["asset_id\tkind\tbytes\tsha256"]
    total = 0
    for session in load_sessions(recipe_dir):
        raw = read_exact(data_path(download_dir, session), int(session["data_bytes"]))
        try:
            to_u8(raw)
        except ValueError as exc:
            fail(f"session {session['session_label']}: {exc}")
        ts = read_exact(timestamps_path(download_dir, session), 8 * int(session["rows"]))
        try:
            pauses, _, _ = timestamp_pauses(ts, int(session["rows"]))
        except ValueError as exc:
            fail(f"session {session['session_label']} timestamps: {exc}")
        if pauses != session["pauses"]:
            fail(f"session {session['session_label']} has {pauses} pauses, pinned {session['pauses']}")
        for kind, blob in (("data", raw), ("timestamps", ts)):
            lines.append(f"{session['asset_id']}\t{kind}\t{len(blob)}\t{hashlib.sha256(blob).hexdigest()}")
            total += len(blob)
    (download_dir / "range_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {len(lines) - 1} ranges, {total} bytes, all values integers in 0..{VALUE_MAX}")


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
    histogram = [0] * (VALUE_MAX + 1)
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        raw = read_exact(data_path(download_dir, session), int(session["data_bytes"]))
        try:
            u8 = to_u8(raw)
        except ValueError as exc:
            fail(f"session {label}: {exc}")
        ts = read_exact(timestamps_path(download_dir, session), 8 * int(session["rows"]))
        pauses, t_first, t_last = timestamp_pauses(ts, int(session["rows"]))
        if pauses != session["pauses"]:
            fail(f"session {label} pauses {pauses} != pinned {session['pauses']}")
        stats = sample_stats(u8)
        if stats["distinct_values"] < 2:
            fail(f"session {label} is constant")
        digest = hashlib.sha256(u8).hexdigest()
        if digest in seen:
            fail(f"duplicate sample {label}")
        seen.add(digest)
        for v in range(int(stats["max"]) + 1):
            histogram[v] += u8.count(bytes([v]))
        name = f"{label}.bin"
        (sample_dir / name).write_bytes(u8)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(u8),
            "value_count": len(u8),
            "sha256": digest,
            "shape": [int(session["rows"]), CHANNELS],
            "axes": ["time_bin_20ms", "channel"],
            "session_label": label,
            "session_date": session["session_date"],
            "target_style": session["target_style"],
            "asset_id": session["asset_id"],
            "selection_rank": session["rank"],
            "recording_pauses": pauses,
            "first_bin_time_s": t_first,
            "last_bin_time_s": t_last,
            "source_float64_sha256": hashlib.sha256(raw).hexdigest(),
            **stats,
        })
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    values = sum(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "values": values,
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "value_histogram": {str(v): c for v, c in enumerate(histogram) if c},
        "zero_fraction": round(histogram[0] / values, 6),
        "sessions_with_pauses": sum(1 for r in rows if r["recording_pauses"]),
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
