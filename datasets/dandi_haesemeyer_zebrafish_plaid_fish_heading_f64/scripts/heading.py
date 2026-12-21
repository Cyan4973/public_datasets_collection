#!/usr/bin/env python3
"""Plan, inventory and build the DANDI:000485 + DANDI:000888 larval zebrafish heading samples.

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate the live DANDI version JSON and the asset listing
                  (with per-asset metadata) of both dandisets against
                  sessions.tsv (all 37 + 52 session NWB files of the versions)
  meta-plan       walk the HDF5 metadata of every pinned session over locally
                  cached 4 KiB blocks; exit 3 with block_list.txt listing the
                  blocks still needed, or exit 0 after checking every
                  structural pin and writing data_ranges.tsv / data_list.txt
                  (the byte runs holding the deflate chunks of
                  'Fish heading/data' and 'Fish heading/timestamps')
  inventory       decode every session (value and timestamp policy) and
                  record the SHA-256 of every fetched run and decoded vector
  build           emit one float64 sample per session (decoded, in stored
                  frame order) + index
"""

from __future__ import annotations

import argparse
import array
import bisect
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

DATASET_ID = "dandi_haesemeyer_zebrafish_plaid_fish_heading_f64"
SERIES_ID = "fish_heading_rad_f64"
VERSION = "0.241014.2127"
LICENSE = ["spdx:CC-BY-4.0"]
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
SPECIES = "Danio rerio - Zebra fish"
SESSION_DESCRIPTION = "Thermal plaid experiment"
EXIT_NEED_BLOCKS = 3
BLOCK_SIZE = 4096
# Chunks whose byte gap is at most MERGE_GAP are fetched in one range (the gap
# bytes are B-tree nodes or neighbouring chunks, read but never decoded).
MERGE_GAP = 65536

# Per dandiset: name, number of files and subjects as published in the
# version's assetsSummary (000888 reports 104 subjects for 52 files; that is
# the published metadata, pinned as is), and the asset path pattern.
DANDISETS = {
    "000485": {
        "name": "Thermal Plaid Experiments",
        "files": 37,
        "subjects": 37,
        "path_re": re.compile(r"sub-(Plaid-warm-\d{2}-nachet)/sub-\1_ses-(\d{8}T\d{6})_behavior\.nwb"),
    },
    "000888": {
        "name": "Thermal Plaid Experiments - steep gradients",
        "files": 52,
        "subjects": 104,
        "path_re": re.compile(r"sub-([A-Za-z0-9#-]+)/sub-\1_ses-(\d{8}T\d{6})_behavior\.nwb"),
    },
}
N_ASSETS = sum(spec["files"] for spec in DANDISETS.values())

HEADING_PARENT = "/processing/Recorded behavior data/Heading"
HEADING_GROUP = HEADING_PARENT + "/Fish heading"
HEADING_DESCRIPTION = "Absolute fish heading in radians."
HEADING_UNIT = "radians"
DEFLATE_PIPELINE = [(H.FILTER_DEFLATE, 1, (4,))]  # zlib level 4, the only filter

# Value policy. Tracking gaps are stored upstream as NaN with the single bit
# pattern 0x7FF8000000000000 (every session starts with a ~30,000-frame NaN
# run, about 120 s before tracking begins, plus short dropouts); they are kept
# in place. Any other NaN pattern or +-Inf is fatal, as is a finite heading
# outside [0, 2*pi).
NAN_BITS = 0x7FF8000000000000
EXP_MASK = 0x7FF0000000000000
SIGN_BIT = 0x8000000000000000
MAX_NAN_FRACTION = 0.50        # degenerate-sample guard (all 89 sessions: see README)
MIN_DISTINCT_FINITE = 1000     # degenerate-sample guard (probed: >= 21,369)

# Timestamps (validation and index only): 250 Hz camera frames. Fatal: a
# non-finite, negative or non-increasing timestamp, fewer than 99% of steps
# within FRAME_TOLERANCE of FRAME_STEP, or any step above MAX_STEP.
FRAME_STEP = 0.004
FRAME_TOLERANCE = 1e-6
MIN_FRAME_SHARE = 0.99
MAX_STEP = 1.0


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


# --------------------------------------------------------------------- pins
def blob_url(blob_id: str) -> str:
    return f"{S3_PREFIX}{blob_id[:3]}/{blob_id[3:6]}/{blob_id}"


INT_FIELDS = ("order", "size_bytes", "rows", "chunk_rows", "data_btree", "data_stored_bytes",
              "timestamps_btree", "timestamps_stored_bytes")
SAMPLE_NAME_RE = re.compile(r"dandi(000485|000888)_[A-Za-z0-9._-]+")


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
    keys = [(s["dandiset"], s["path"]) for s in sessions]
    if keys != sorted(keys):
        fail("sessions.tsv is not sorted by (dandiset, path)")
    for field in ("asset_id", "sample_name", "blob_id"):
        if len({s[field] for s in sessions}) != len(sessions):
            fail(f"sessions.tsv has duplicate {field}")
    for dandiset, spec in DANDISETS.items():
        if sum(1 for s in sessions if s["dandiset"] == dandiset) != spec["files"]:
            fail(f"sessions.tsv does not hold the {spec['files']} assets of DANDI:{dandiset}")
    for s in sessions:
        spec = DANDISETS.get(str(s["dandiset"]))
        if spec is None:
            fail(f"unexpected dandiset {s['dandiset']}")
        match = spec["path_re"].fullmatch(str(s["path"]))
        if not match:
            fail(f"bad asset path {s['path']}")
        if s["session_label"] != f"sub-{match.group(1)}_ses-{match.group(2)}":
            fail(f"session_label {s['session_label']} does not match {s['path']}")
        stem = re.sub(r"[^A-Za-z0-9._-]", "_", str(s["session_label"]))
        if s["sample_name"] != f"dandi{s['dandiset']}_{stem}" or not SAMPLE_NAME_RE.fullmatch(str(s["sample_name"])):
            fail(f"sample_name {s['sample_name']} is not derived from {s['session_label']}")
        if s["rows"] <= 0 or not 0 < s["chunk_rows"] <= s["rows"]:
            fail(f"{s['session_label']}: bad rows/chunk_rows")
    return sessions


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "sessions" / str(session["asset_id"])


# ------------------------------------------------------------ check-metadata
def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    sessions = load_sessions(recipe_dir)
    for dandiset, spec in DANDISETS.items():
        meta = download_dir / "metadata" / dandiset
        version = json.loads((meta / "dandiset_version.json").read_text(encoding="utf-8"))
        if version.get("identifier") != f"DANDI:{dandiset}" or version.get("version") != VERSION:
            fail(f"unexpected dandiset identity {version.get('identifier')} {version.get('version')}")
        if version.get("name") != spec["name"]:
            fail(f"unexpected dandiset name {version.get('name')!r}")
        if version.get("license") != LICENSE:
            fail(f"DANDI:{dandiset} unexpected license {version.get('license')}")
        statuses = [item.get("status") for item in version.get("access", [])]
        if statuses != ["dandi:OpenAccess"]:
            fail(f"DANDI:{dandiset} unexpected access {statuses}")
        summary = version.get("assetsSummary") or {}
        if summary.get("numberOfFiles") != spec["files"] or summary.get("numberOfSubjects") != spec["subjects"]:
            fail(f"DANDI:{dandiset} assetsSummary {summary.get('numberOfFiles')} files / "
                 f"{summary.get('numberOfSubjects')} subjects")
        listing = json.loads((meta / "assets_listing.json").read_text(encoding="utf-8"))
        results = listing.get("results", [])
        if listing.get("next") or listing.get("count") != len(results) or len(results) != spec["files"]:
            fail(f"DANDI:{dandiset} asset listing is paginated or has {len(results)} != {spec['files']} assets")
        pinned = [s for s in sessions if s["dandiset"] == dandiset]
        ordered = sorted(results, key=lambda r: r["path"])
        if [r["asset_id"] for r in ordered] != [s["asset_id"] for s in pinned]:
            fail(f"DANDI:{dandiset} live asset listing differs from sessions.tsv (all assets are kept)")
        for session, listed in zip(pinned, ordered):
            if listed["path"] != session["path"] or listed["size"] != session["size_bytes"] \
                    or listed["blob"] != session["blob_id"]:
                fail(f"asset listing entry for {session['asset_id']} differs from sessions.tsv")
            asset = listed.get("metadata") or {}
            participant = (asset.get("wasAttributedTo") or [{}])[0]
            generated = (asset.get("wasGeneratedBy") or [{}])[0]
            checks = {
                "identifier": (asset.get("identifier"), session["asset_id"]),
                "path": (asset.get("path"), session["path"]),
                "contentSize": (asset.get("contentSize"), session["size_bytes"]),
                "dandi-etag": (asset.get("digest", {}).get("dandi:dandi-etag"), session["dandi_etag"]),
                "sha2-256": (asset.get("digest", {}).get("dandi:sha2-256"), session["sha256"]),
                "encodingFormat": (asset.get("encodingFormat"), "application/x-nwb"),
                "subject": (participant.get("identifier"), session["subject"]),
                "species": ((participant.get("species") or {}).get("name"), SPECIES),
                "session": (generated.get("description"), SESSION_DESCRIPTION),
                "session_start": (generated.get("startDate"), session["session_start"]),
            }
            for name, (seen, want) in checks.items():
                if seen != want:
                    fail(f"asset {session['asset_id']} {name}: {seen!r} != pinned {want!r}")
            if session["url"] not in asset.get("contentUrl", []):
                fail(f"asset {session['asset_id']} contentUrl does not list {session['url']}")
            if [a.get("status") for a in asset.get("access", [])] != ["dandi:OpenAccess"]:
                fail(f"asset {session['asset_id']} is not OpenAccess")
        print(f"metadata ok: DANDI:{dandiset}/{VERSION} {LICENSE[0]} OpenAccess, all {len(pinned)} session NWBs "
              f"matching every pin")


# ----------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    """Exact datatype message match; HDF5 may zero-pad the message to 8 bytes."""
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def chunk_grid(chunks: list[dict[str, object]], rows: int, chunk_rows: int, rank: int,
               size: int) -> list[dict[str, int]]:
    """Validate the exact chunk grid along axis 0 and return chunks in element order."""
    tail = (0,) * rank  # rank-2 data keys are (start, 0, 0); rank-1 keys are (start, 0)
    expected = {(start,) + tail for start in range(0, rows, chunk_rows)}
    offsets = [tuple(item["offsets"]) for item in chunks]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"chunk grid mismatch: expected {len(expected)} chunks, got {len(offsets)} "
                         f"(missing={sorted(expected - set(offsets))[:3]} extra={sorted(set(offsets) - expected)[:3]})")
    plan = []
    for item in sorted(chunks, key=lambda entry: entry["offsets"]):
        if int(item["filter_mask"]) != 0:
            raise ValueError("chunk skipped a filter (nonzero filter mask)")
        stored, address = int(item["stored_bytes"]), int(item["address"])
        if stored <= 0 or address + stored > size:
            raise ValueError(f"chunk at {address} (+{stored}) is empty or outside the file")
        start = int(item["offsets"][0])
        plan.append({"element_offset": start, "valid_elements": min(chunk_rows, rows - start),
                     "address": address, "stored_bytes": stored})
    spans = sorted((c["address"], c["address"] + c["stored_bytes"]) for c in plan)
    if any(spans[i][1] > spans[i + 1][0] for i in range(len(spans) - 1)):
        raise ValueError("overlapping chunks")
    return plan


def coalesce(plan: list[dict[str, int]]) -> list[tuple[int, int]]:
    """Merge chunk byte spans whose gap is <= MERGE_GAP into [start, end) runs."""
    runs: list[list[int]] = []
    for start, end in sorted((c["address"], c["address"] + c["stored_bytes"]) for c in plan):
        if runs and start - runs[-1][1] <= MERGE_GAP:
            runs[-1][1] = max(runs[-1][1], end)
        else:
            runs.append([start, end])
    return [(a, b) for a, b in runs]


def read_layout(f: H.H5File) -> dict[str, object]:
    """Resolve and validate 'Fish heading' (data + timestamps) of one session file."""
    parent = f.resolve(HEADING_PARENT)
    if f.attributes(f.messages(parent)).get("neurodata_type") != "CompassDirection":
        raise ValueError("Heading is not a CompassDirection")
    group = f.resolve(HEADING_GROUP)
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "SpatialSeries" or attrs.get("namespace") != "core":
        raise ValueError(f"Fish heading neurodata_type {attrs.get('neurodata_type')!r}")
    if attrs.get("description") != HEADING_DESCRIPTION:
        raise ValueError(f"Fish heading description {attrs.get('description')!r}")
    links = f.group_links(group)
    for name in ("data", "timestamps"):
        if links.get(name) is None:
            raise ValueError(f"{HEADING_GROUP}/{name} missing or a soft link")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 2 or shape[1] != 1 or shape[0] <= 0:
        raise ValueError(f"Fish heading/data shape {shape} is not (N, 1)")
    rows = shape[0]
    if not same_type(data["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 2 or data["filters"] != DEFLATE_PIPELINE:
        raise ValueError(f"Fish heading/data is not chunked deflate-4 only (filters {data['filters']})")
    if int(data["element_size"]) != 8 or len(data["chunk_shape"]) != 2 or data["chunk_shape"][1] != 1:
        raise ValueError(f"unexpected data chunk geometry {data['chunk_shape']}")
    chunk_rows = int(data["chunk_shape"][0])
    da = data["attributes"]
    if da.get("unit") != HEADING_UNIT or da.get("conversion") != 1.0 or da.get("offset", 0.0) != 0.0:
        raise ValueError(f"data unit/conversion/offset {da.get('unit')!r}/{da.get('conversion')}/{da.get('offset')}")
    ts = f.dataset(links["timestamps"])
    if tuple(ts["shape"]) != (rows,):
        raise ValueError(f"timestamps shape {tuple(ts['shape'])} != ({rows},)")
    if not same_type(ts["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError("timestamps datatype is not H5T_IEEE_F64LE")
    if ts["layout_class"] != 2 or ts["filters"] != DEFLATE_PIPELINE or int(ts["element_size"]) != 8 \
            or tuple(ts["chunk_shape"]) != (chunk_rows,):
        raise ValueError("timestamps are not chunked deflate-4 with the data's chunk length")
    if ts["attributes"].get("unit") != "seconds":
        raise ValueError(f"timestamps unit {ts['attributes'].get('unit')!r}")
    data_plan = chunk_grid(f.chunks(int(data["chunk_btree"]), 2), rows, chunk_rows, 2, f.size)
    ts_plan = chunk_grid(f.chunks(int(ts["chunk_btree"]), 1), rows, chunk_rows, 1, f.size)
    return {
        "rows": rows,
        "chunk_rows": chunk_rows,
        "data_btree": int(data["chunk_btree"]),
        "data_stored_bytes": sum(c["stored_bytes"] for c in data_plan),
        "timestamps_btree": int(ts["chunk_btree"]),
        "timestamps_stored_bytes": sum(c["stored_bytes"] for c in ts_plan),
        "data_plan": data_plan,
        "timestamps_plan": ts_plan,
    }


PIN_KEYS = ("rows", "chunk_rows", "data_btree", "data_stored_bytes", "timestamps_btree", "timestamps_stored_bytes")


def session_layout(download_dir: Path, session: dict[str, object]) -> dict[str, object]:
    """Layout of one session from its cached metadata blocks, with every pin enforced."""
    store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
    layout = read_layout(H.H5File(store, int(session["size_bytes"])))
    for key in PIN_KEYS:
        if session[key] != layout[key]:
            raise ValueError(f"{key}={layout[key]} != pinned {session[key]}")
    return layout


def run_path(download_dir: Path, session: dict[str, object], kind: str, start: int) -> Path:
    return session_dir(download_dir, session) / f"{kind}_run_{start:010d}.bin"


# --------------------------------------------------------------- meta-plan
def meta_plan(download_dir: Path, recipe_dir: Path) -> int:
    sessions = load_sessions(recipe_dir)
    requests = []
    layouts = {}
    for session in sessions:
        store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
        try:
            layouts[session["asset_id"]] = session_layout(download_dir, session)
        except H.MissingBlock as missing:
            start, end = store.block_span(missing.index)
            requests.append((session["url"], start, end - 1, store.block_path(missing.index),
                             session["size_bytes"], session["dandi_etag"]))
        except ValueError as exc:
            fail(f"session {session['session_label']}: {exc} (changed file layout; not guessing)")
    if requests:
        with (download_dir / "block_list.txt").open("w", encoding="utf-8") as handle:
            for row in requests:
                handle.write(" ".join(map(str, row)) + "\n")
        print(f"meta-plan: {len(requests)} sessions still need metadata blocks")
        return EXIT_NEED_BLOCKS
    (download_dir / "block_list.txt").write_text("", encoding="utf-8")
    rows = []
    for session in sessions:
        layout = layouts[session["asset_id"]]
        for kind, key in (("data", "data_plan"), ("timestamps", "timestamps_plan")):
            for start, end in coalesce(layout[key]):
                rows.append((session["asset_id"], kind, start, end - 1, session["url"], session["size_bytes"],
                             session["dandi_etag"],
                             str(run_path(download_dir, session, kind, start).relative_to(download_dir))))
    with (download_dir / "data_ranges.tsv").open("w", encoding="utf-8") as handle:
        handle.write("asset_id\tkind\tstart\tend\turl\ttotal\tetag\tlocal_path\n")
        for row in rows:
            handle.write("\t".join(map(str, row)) + "\n")
    with (download_dir / "data_list.txt").open("w", encoding="utf-8") as handle:
        for _aid, _kind, start, end, url, total, etag, local in rows:
            handle.write(f"{url} {start} {end} {download_dir / local} {total} {etag}\n")
    total = sum(r[3] - r[2] + 1 for r in rows)
    print(f"meta-plan: {len(sessions)} sessions resolved, {len(rows)} chunk runs, {total} bytes")
    return 0


# ------------------------------------------------------------------ decode
def decode_dataset(download_dir: Path, session: dict[str, object], kind: str, plan: list[dict[str, int]],
                   chunk_rows: int, rows: int) -> tuple[bytes, list[tuple[Path, bytes]]]:
    """Inflate every chunk of one dataset from its cached runs, in element order."""
    runs = coalesce(plan)
    loaded = []
    for start, end in runs:
        path = run_path(download_dir, session, kind, start)
        if not path.is_file():
            raise ValueError(f"missing run file {path.name}; rerun download.sh")
        blob = path.read_bytes()
        if len(blob) != end - start:
            raise ValueError(f"run file {path.name} has {len(blob)} bytes, expected {end - start}")
        loaded.append((start, blob, path))
    starts = [item[0] for item in loaded]
    out = bytearray()
    for chunk in plan:
        address, stored = chunk["address"], chunk["stored_bytes"]
        index = bisect.bisect_right(starts, address) - 1
        if index < 0:
            raise ValueError(f"chunk at {address} precedes every fetched run")
        base, blob, _ = loaded[index]
        if address + stored > base + len(blob):
            raise ValueError(f"chunk at {address} not inside a fetched run")
        raw = H.inflate_exact(blob[address - base : address - base + stored], 8 * chunk_rows)
        out += raw[: 8 * chunk["valid_elements"]]
    if len(out) != 8 * rows:
        raise ValueError(f"{kind}: decoded {len(out)} bytes, expected {8 * rows}")
    return bytes(out), [(path, blob) for _, blob, path in loaded]


# ------------------------------------------------------------ value checks
def heading_stats(raw: bytes) -> dict[str, object]:
    """Apply the value policy to one little-endian float64 vector and return its statistics."""
    if len(raw) % 8 or not raw:
        raise ValueError("float64 payload length is not a positive multiple of 8")
    words = array.array("Q")
    words.frombytes(raw)
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        words.byteswap()
        values.byteswap()
    nan_count = run = longest = 0
    leading = None
    neg_zero = 0
    for position, word in enumerate(words):
        if word & EXP_MASK == EXP_MASK:
            if word != NAN_BITS:
                raise ValueError(f"non-finite value bits {word:#018x} at {position} (only 0x7ff8000000000000 NaN)")
            nan_count += 1
            run += 1
            if run > longest:
                longest = run
        else:
            if leading is None:
                leading = position
            if word == SIGN_BIT:
                neg_zero += 1
            run = 0
    if leading is None:
        raise ValueError("no finite values")
    finite = array.array("d", (v for v, w in zip(values, words) if w & EXP_MASK != EXP_MASK))
    lo, hi = min(finite), max(finite)
    if not (lo >= 0.0 and hi < math.tau):
        raise ValueError(f"heading range {lo}..{hi} outside [0, 2*pi)")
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
        "leading_nan_run": leading,
        "max_nan_run": longest,
        "zero_count": finite.count(0.0),
        "negative_zero_count": neg_zero,
        "distinct_finite_values": distinct,
        "float32_exact_values": f32_exact,
        "repeated_consecutive_values": repeats,
        "finite_sum": math.fsum(finite),
    }


def timestamp_stats(raw: bytes, rows: int) -> dict[str, object]:
    """Check the 250 Hz frame clock; fatal outside the policy."""
    t = array.array("d")
    t.frombytes(raw)
    if sys.byteorder != "little":
        t.byteswap()
    if len(t) != rows:
        raise ValueError(f"{len(t)} timestamps, expected {rows}")
    if not all(math.isfinite(x) for x in t):
        raise ValueError("non-finite timestamp")
    if t[0] < 0.0:
        raise ValueError(f"negative first timestamp {t[0]}")
    steps = array.array("d", (b - a for a, b in zip(t, t[1:])))
    if not steps or not min(steps) > 0.0:
        raise ValueError("timestamps are not strictly increasing")
    on_clock = sum(1 for s in steps if abs(s - FRAME_STEP) <= FRAME_TOLERANCE)
    if on_clock < MIN_FRAME_SHARE * len(steps):
        raise ValueError(f"only {on_clock}/{len(steps)} steps are {FRAME_STEP} s frames")
    if max(steps) > MAX_STEP:
        raise ValueError(f"frame step {max(steps)} s above {MAX_STEP} s")
    ordered = sorted(steps)
    return {
        "first_time_s": t[0],
        "last_time_s": t[-1],
        "median_step_s": ordered[len(ordered) // 2],
        "irregular_steps": len(steps) - on_clock,
        "max_step_s": ordered[-1],
    }


def decode_session(download_dir: Path, session: dict[str, object]):
    layout = session_layout(download_dir, session)
    rows, chunk_rows = int(layout["rows"]), int(layout["chunk_rows"])
    data, data_runs = decode_dataset(download_dir, session, "data", layout["data_plan"], chunk_rows, rows)
    ts, ts_runs = decode_dataset(download_dir, session, "timestamps", layout["timestamps_plan"], chunk_rows, rows)
    return layout, data, ts, data_runs + ts_runs


# --------------------------------------------------------------- inventory
def inventory(download_dir: Path, recipe_dir: Path) -> None:
    lines = ["asset_id\tfile\tbytes\tsha256"]
    total = nans = 0
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        try:
            layout, data, ts, runs = decode_session(download_dir, session)
            stats = heading_stats(data)
            tstats = timestamp_stats(ts, int(layout["rows"]))
        except (ValueError, H.MissingBlock) as exc:
            fail(f"session {label}: {exc}")
        nans += int(stats["nan_count"])
        for path, blob in runs:
            lines.append(f"{session['asset_id']}\t{path.name}\t{len(blob)}\t{hashlib.sha256(blob).hexdigest()}")
            total += len(blob)
        lines.append(f"{session['asset_id']}\tdecoded_heading\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")
        print(f"inventory {label} rows={layout['rows']} nan={stats['nan_count']} lead={stats['leading_nan_run']} "
              f"range={stats['min']:.4f}..{stats['max']:.4f} distinct={stats['distinct_finite_values']} "
              f"step={tstats['median_step_s']:.6f} irregular={tstats['irregular_steps']}")
    (download_dir / "range_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {total} fetched run bytes, {nans} NaN kept, value and timestamp policy satisfied")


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
        try:
            layout, data, ts, _ = decode_session(download_dir, session)
            stats = heading_stats(data)
            tstats = timestamp_stats(ts, int(layout["rows"]))
        except (ValueError, H.MissingBlock) as exc:
            fail(f"session {label}: {exc}")
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            fail(f"duplicate sample {label}")
        seen.add(digest)
        name = f"{session['sample_name']}.bin"
        # The decoded little-endian float64 values are the sample, in stored frame order.
        (sample_dir / name).write_bytes(data)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(data) // 8,
            "sha256": digest,
            "shape": [int(layout["rows"])],
            "axes": ["video_frame_250hz"],
            "unit": "radian",
            "dandiset": session["dandiset"],
            "session_label": label,
            "subject": session["subject"],
            "session_start": session["session_start"],
            "asset_id": session["asset_id"],
            "order": session["order"],
            "chunk_rows": layout["chunk_rows"],
            **stats,
            **tstats,
        })
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "samples_by_dandiset": {d: sum(1 for r in rows if r["dandiset"] == d) for d in DANDISETS},
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "nan_count": sum(r["nan_count"] for r in rows),
        "nan_fraction_min": min(r["nan_fraction"] for r in rows),
        "nan_fraction_max": max(r["nan_fraction"] for r in rows),
        "leading_nan_run_min": min(r["leading_nan_run"] for r in rows),
        "leading_nan_run_max": max(r["leading_nan_run"] for r in rows),
        "max_nan_run": max(r["max_nan_run"] for r in rows),
        "negative_zero_count": sum(r["negative_zero_count"] for r in rows),
        "float32_exact_values": sum(r["float32_exact_values"] for r in rows),
        "repeated_consecutive_values": sum(r["repeated_consecutive_values"] for r in rows),
        "distinct_finite_values_min": min(r["distinct_finite_values"] for r in rows),
        "distinct_finite_values_max": max(r["distinct_finite_values"] for r in rows),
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
