#!/usr/bin/env python3
"""Plan, inventory and build the Allen OpenScope running-wheel encoder voltage samples.

Sources: DANDI:000253 version 0.240923.1441 (Global/Local Oddball, the 14
*_ogen.nwb session files) and DANDI:001191 version 0.260624.2038 (Loop, the 14
per-subject *_ecephys.nwb files). One sample = the complete
/acquisition/running_wheel_signal_voltage[_new]/data series of one session.

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate both live DANDI version JSONs and asset listings
                  (with per-asset metadata) against sessions.tsv
  meta-plan       walk the HDF5 metadata of every pinned session over locally
                  cached 4 KiB blocks; exit 3 with block_list.txt listing the
                  blocks still needed, or exit 0 after checking every
                  structural pin and writing data_ranges.tsv / data_list.txt
                  (exact byte spans of the signal-voltage data and of the
                  rotation timestamps its `timestamps` soft link points to)
  inventory       check every fetched span (value and timestamp policy) and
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
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
SERIES_ID = "running_wheel_encoder_signal_voltage_f64"
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
LICENSE = ["spdx:CC-BY-4.0"]
SPECIES = "Mus musculus - House mouse"
EXIT_NEED_BLOCKS = 3
BLOCK_SIZE = 4096
N_SESSIONS = 28

# Per-dandiset pins. `kept` matches the session files used; every other asset
# of the version must match `other` (000253: the 84 per-probe LFP files, which
# carry no wheel data) so a new or renamed asset stops the run.
DANDISETS = {
    "000253": {
        "version": "0.240923.1441",
        "name": "Allen Institute Openscope - Global/Local Oddball project",
        "files": 98,
        "subjects": 14,
        "kept": re.compile(r"sub-(\d{6})/sub-\1_ses-(\d{10})_ogen\.nwb"),
        "other": re.compile(r"sub-(\d{6})/sub-\1_ses-(\d{10})_probe-\d_ecephys\.nwb"),
        "n_kept": 14,
        "series": "running_wheel_signal_voltage",
        "rotation": "raw_running_wheel_rotation",
    },
    "001191": {
        "version": "0.260624.2038",
        "name": "Allen Institute Openscope - Loop project",
        "files": 14,
        "subjects": 14,
        "kept": re.compile(r"sub-(\d{6})/sub-\1_ecephys\.nwb"),
        "other": None,
        "n_kept": 14,
        "series": "running_wheel_signal_voltage_new",
        "rotation": "raw_running_wheel_rotation_new",
    },
}

# Layout pins checked on every session (all 28 walked 2026-12-23).
SERIES_DESCRIPTION = "no description"
DATA_ATTRS = {"unit": "V", "conversion": 1.0, "offset": 0.0, "resolution": -1.0}

# Value policy (fatal in inventory, build and verify alike). Probe of four
# complete sessions (2026-12-23): no NaN/Inf, no negative value, 0.0098 ..
# 4.9919 V, every distinct value v satisfies v / STEP = k + PHASE for an
# integer code k (max deviation 1.13e-4), 3,825-3,859 distinct values,
# top-value share <= 1.02%, float32-exact share <= 0.31%.
STEP = 0.0012903775          # V per ADC code (rounded to 10 significant digits)
PHASE = 0.5622021            # fractional code of the lattice origin (v = (k + PHASE) * STEP)
MAX_LATTICE_DEV = 1e-3       # in codes; rounding of STEP alone gives <= 1.6e-4 over 3,875 codes
V_MAX = 5.0
MIN_DISTINCT = 256           # degenerate-sample guard
MAX_TOP_SHARE = 0.80         # fill guard: one value must not dominate a session
MAX_F32_SHARE = 0.10         # width-honesty guard (probed <= 0.31%)
WRAP_JUMP = 2.5              # |dv| above this (V) counts as a revolution wrap (index field only)
EXP_MASK = 0x7FF0000000000000
SIGN_BIT = 0x8000000000000000

# Timestamps (validation and index only): the stimulus-frame clock of the
# Allen pipeline, ~59.95 Hz (first/last probe of all 28 sessions: mean step
# 0.016680-0.016685 s). Fatal: non-finite or non-increasing timestamps, or a
# median step outside STEP_MEDIAN_RANGE.
STEP_MEDIAN_RANGE = (0.0160, 0.0175)
LONG_STEP = 0.025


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
    if len(sessions) != N_SESSIONS:
        fail(f"sessions.tsv has {len(sessions)} rows, expected {N_SESSIONS}")
    if [s["order"] for s in sessions] != list(range(1, len(sessions) + 1)):
        fail("sessions.tsv order column must be 1..n")
    keys = [(s["dandiset"], s["path"]) for s in sessions]
    if keys != sorted(keys):
        fail("sessions.tsv is not sorted by (dandiset, path)")
    if len({s["asset_id"] for s in sessions}) != len(sessions) or \
            len({s["session_label"] for s in sessions}) != len(sessions):
        fail("sessions.tsv has duplicate assets or labels")
    for ds, pins in DANDISETS.items():
        mine = [s for s in sessions if s["dandiset"] == ds]
        if len(mine) != pins["n_kept"]:
            fail(f"sessions.tsv has {len(mine)} rows of {ds}, expected {pins['n_kept']}")
    for s in sessions:
        pins = DANDISETS.get(str(s["dandiset"]))
        if pins is None:
            fail(f"unknown dandiset {s['dandiset']}")
        match = pins["kept"].fullmatch(str(s["path"]))
        if not match or s["version"] != pins["version"] or s["subject"] != match.group(1):
            fail(f"bad path/version/subject {s['path']} {s['version']} {s['subject']}")
        if s["dandiset"] == "000253":
            want = f"000253_sub-{match.group(1)}_ses-{match.group(2)}"
            if s["session_id"] != match.group(2):
                fail(f"session_id {s['session_id']} does not match {s['path']}")
        else:
            want = f"001191_sub-{match.group(1)}"
        if s["session_label"] != want:
            fail(f"session_label {s['session_label']} != {want}")
        if s["series"] != pins["series"] or s["rotation_series"] != pins["rotation"]:
            fail(f"{s['session_label']}: series names differ from the {s['dandiset']} pins")
        if s["data_bytes"] != 8 * s["rows"] or s["rows"] <= 0:
            fail(f"{s['session_label']}: data_bytes != 8 x rows")
    return sessions


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "sessions" / str(session["asset_id"])


def data_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "signal_voltage_data.bin"


def timestamps_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "rotation_timestamps.bin"


# ------------------------------------------------------------ check-metadata
def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    meta = download_dir / "metadata"
    sessions = load_sessions(recipe_dir)
    for ds, pins in DANDISETS.items():
        version = json.loads((meta / f"{ds}_version.json").read_text(encoding="utf-8"))
        if version.get("identifier") != f"DANDI:{ds}" or version.get("version") != pins["version"]:
            fail(f"unexpected dandiset identity {version.get('identifier')} {version.get('version')}")
        if version.get("name") != pins["name"]:
            fail(f"unexpected dandiset name {version.get('name')!r}")
        if version.get("license") != LICENSE:
            fail(f"{ds}: unexpected license {version.get('license')}")
        statuses = [item.get("status") for item in version.get("access", [])]
        if statuses != ["dandi:OpenAccess"]:
            fail(f"{ds}: unexpected access {statuses}")
        summary = version.get("assetsSummary") or {}
        if summary.get("numberOfFiles") != pins["files"] or summary.get("numberOfSubjects") != pins["subjects"]:
            fail(f"{ds}: assetsSummary {summary.get('numberOfFiles')} files / "
                 f"{summary.get('numberOfSubjects')} subjects")
        listing = json.loads((meta / f"{ds}_assets.json").read_text(encoding="utf-8"))
        results = listing.get("results", [])
        if listing.get("next") or listing.get("count") != len(results) or len(results) != pins["files"]:
            fail(f"{ds}: asset listing is paginated or has {len(results)} != {pins['files']} assets")
        kept = []
        for r in results:
            if pins["kept"].fullmatch(r["path"]):
                kept.append(r)
            elif not (pins["other"] and pins["other"].fullmatch(r["path"])):
                fail(f"{ds}: unexpected asset path {r['path']}")
        kept.sort(key=lambda r: r["path"])
        mine = [s for s in sessions if s["dandiset"] == ds]
        if [r["asset_id"] for r in kept] != [s["asset_id"] for s in mine]:
            fail(f"{ds}: live session assets differ from sessions.tsv")
        for session, listed in zip(mine, kept):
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
                "session": (generated.get("identifier"), session["session_id"]),
            }
            for name, (seen, want) in checks.items():
                if seen != want:
                    fail(f"asset {session['asset_id']} {name}: {seen!r} != pinned {want!r}")
            if session["url"] not in asset.get("contentUrl", []):
                fail(f"asset {session['asset_id']} contentUrl does not list {session['url']}")
            if [a.get("status") for a in asset.get("access", [])] != ["dandi:OpenAccess"]:
                fail(f"asset {session['asset_id']} is not OpenAccess")
        print(f"metadata ok: DANDI:{ds}/{pins['version']} {LICENSE[0]} OpenAccess, "
              f"{len(results)} assets, {len(mine)} session files matching every pin")


# ----------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    """Exact datatype message match; HDF5 may zero-pad the message to 8 bytes."""
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def soft_links(f: H.H5File, header: int) -> dict[str, str]:
    """name -> target path for every soft link of a symbol-table group.

    In a v0 symbol-table entry, cache type 2 marks a soft link; the first four
    bytes of the scratch pad are the local-heap offset of the target path.
    """
    _, payload = f.only(f.messages(header), H.MSG_SYMBOL_TABLE)
    btree, heap = H.u64(payload, 0), H.u64(payload, 8)
    heap_data, heap_size = f._heap_data(heap)
    found: dict[str, str] = {}
    pending = [btree]
    seen: set[int] = set()
    while pending:
        node = pending.pop()
        if node in seen:
            raise ValueError(f"cyclic group B-tree at {node}")
        seen.add(node)
        head = f.read(node, 24)
        if head[:4] != b"TREE" or head[4] != 0:
            raise ValueError(f"bad group B-tree node at {node}")
        entries = H.u16(head, 6)
        body = f.read(node + 24, entries * 16 + 8)
        children = [H.u64(body, i * 16 + 8) for i in range(entries)]
        if head[5]:
            pending.extend(children)
            continue
        for child in children:
            snod = f.read(child, 8)
            if snod[:4] != b"SNOD" or snod[4] != 1:
                raise ValueError(f"bad symbol-table node at {child}")
            count = H.u16(snod, 6)
            table = f.read(child + 8, count * 40)
            for k in range(count):
                entry = 40 * k
                if H.u32(table, entry + 16) == 2:
                    name = f._heap_name(heap_data, heap_size, H.u64(table, entry))
                    found[name] = f._heap_name(heap_data, heap_size, H.u32(table, entry + 24))
    return found


def read_layout(f: H.H5File, series: str, rotation: str) -> dict[str, int]:
    """Resolve and validate /acquisition/<series> (and its timestamps) of one session file."""
    acquisition = f.resolve("/acquisition")
    acq = f.group_links(acquisition)
    if acq.get(series) is None or acq.get(rotation) is None:
        raise ValueError(f"/acquisition lacks {series} or {rotation}; have {sorted(acq)}")
    group = acq[series]
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "TimeSeries" or attrs.get("description") != SERIES_DESCRIPTION:
        raise ValueError(f"{series} attributes {attrs.get('neurodata_type')!r} {attrs.get('description')!r}")
    links = f.group_links(group)
    if sorted(links) != ["data", "timestamps"] or links["data"] is None:
        raise ValueError(f"{series} members {sorted(links)}")
    if links["timestamps"] is not None:
        raise ValueError(f"{series}/timestamps is a hard link, expected a soft link")
    target = soft_links(f, group).get("timestamps")
    if target != f"/acquisition/{rotation}/timestamps":
        raise ValueError(f"{series}/timestamps soft link -> {target!r}")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"{series}/data shape {shape} is not 1-D")
    if not same_type(data["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 1 or data["filters"]:
        raise ValueError(f"{series}/data is not contiguous and unfiltered")
    if int(data["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("data contiguous size != 8 x N")
    da = data["attributes"]
    for key, want in DATA_ATTRS.items():
        if da.get(key) != want:
            raise ValueError(f"data attribute {key}={da.get(key)!r} != {want!r}")
    rot_links = f.group_links(acq[rotation])
    if rot_links.get("timestamps") is None:
        raise ValueError(f"{rotation}/timestamps missing or a soft link")
    ts = f.dataset(rot_links["timestamps"])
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
        store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
        try:
            f = H.H5File(store, int(session["size_bytes"]))
            layouts[session["asset_id"]] = read_layout(f, str(session["series"]), str(session["rotation_series"]))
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
        for key, value in layout.items():
            if session[key] != value:
                fail(f"session {session['session_label']} {key}={value} != pinned {session[key]}")
        for kind, start, path in (("data", layout["data_address"], data_path(download_dir, session)),
                                  ("timestamps", layout["timestamps_address"],
                                   timestamps_path(download_dir, session))):
            rows.append((session["asset_id"], kind, start, start + 8 * layout["rows"] - 1, session["url"],
                         session["size_bytes"], session["dandi_etag"], str(path.relative_to(download_dir))))
    with (download_dir / "data_ranges.tsv").open("w", encoding="utf-8") as handle:
        handle.write("asset_id\tkind\tstart\tend\turl\ttotal\tetag\tlocal_path\n")
        for row in rows:
            handle.write("\t".join(map(str, row)) + "\n")
    with (download_dir / "data_list.txt").open("w", encoding="utf-8") as handle:
        for _aid, _kind, start, end, url, total, etag, local in rows:
            handle.write(f"{url} {start} {end} {download_dir / local} {total} {etag}\n")
    total = sum(r[3] - r[2] + 1 for r in rows)
    print(f"meta-plan: {len(sessions)} sessions resolved, {len(rows)} ranges, {total} bytes")
    return 0


# ------------------------------------------------------------ value checks
def wheel_stats(raw: bytes) -> dict[str, object]:
    """Apply the value policy to one little-endian float64 span and return its statistics."""
    if len(raw) % 8 or not raw:
        raise ValueError("float64 payload length is not a positive multiple of 8")
    words = array.array("Q")
    words.frombytes(raw)
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        words.byteswap()
        values.byteswap()
    for position, word in enumerate(words):
        if word & EXP_MASK == EXP_MASK:
            raise ValueError(f"non-finite value bits {word:#018x} at {position}")
        if word & SIGN_BIT:
            raise ValueError(f"negative voltage (bits {word:#018x}) at {position}")
    n = len(values)
    lo, hi = min(values), max(values)
    if hi > V_MAX:
        raise ValueError(f"voltage {hi} V above {V_MAX} V")
    counts = Counter(values)
    distinct = len(counts)
    if distinct < MIN_DISTINCT:
        raise ValueError(f"only {distinct} distinct values")
    top_value, top_count = max(counts.items(), key=lambda item: (item[1], -item[0]))
    if top_count > MAX_TOP_SHARE * n:
        raise ValueError(f"top value {top_value} holds {top_count}/{n} samples")
    worst = 0.0
    codes = []
    for v in counts:
        x = v / STEP - PHASE
        k = round(x)
        worst = max(worst, abs(x - k))
        codes.append(k)
    if worst > MAX_LATTICE_DEV:
        raise ValueError(f"value off the {STEP} V lattice by {worst:.3g} codes")
    as_f32 = array.array("f", values)
    f32_exact = sum(1 for a, b in zip(values, as_f32) if a == b)
    if f32_exact > MAX_F32_SHARE * n:
        raise ValueError(f"{f32_exact}/{n} values are float32-exact (width honesty)")
    repeats = sum(1 for a, b in zip(values, values[1:]) if a == b)
    wraps = sum(1 for a, b in zip(values, values[1:]) if abs(b - a) > WRAP_JUMP)
    return {
        "min": lo,
        "max": hi,
        "code_min": min(codes),
        "code_max": max(codes),
        "distinct_values": distinct,
        "top_value": top_value,
        "top_count": top_count,
        "float32_exact_values": f32_exact,
        "repeated_consecutive_values": repeats,
        "wraps": wraps,
    }


def timestamp_stats(raw: bytes, rows: int) -> dict[str, object]:
    """Frame-clock checks on the rotation timestamps (validation and index only)."""
    t = array.array("d")
    t.frombytes(raw)
    if sys.byteorder != "little":
        t.byteswap()
    if len(t) != rows or rows < 2:
        raise ValueError(f"{len(t)} timestamps, expected {rows}")
    if not all(math.isfinite(x) for x in t):
        raise ValueError("non-finite timestamp")
    steps = array.array("d", (b - a for a, b in zip(t, t[1:])))
    if not min(steps) > 0.0:
        raise ValueError(f"non-increasing timestamp step {min(steps)!r}")
    ordered = sorted(steps)
    median = ordered[len(ordered) // 2]
    if not STEP_MEDIAN_RANGE[0] <= median <= STEP_MEDIAN_RANGE[1]:
        raise ValueError(f"median frame step {median} s outside {STEP_MEDIAN_RANGE}")
    return {
        "first_time_s": t[0],
        "last_time_s": t[-1],
        "median_step_s": median,
        "long_steps": sum(1 for s in steps if s > LONG_STEP),
        "max_step_s": ordered[-1],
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
    problems = []
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        raw = read_exact(data_path(download_dir, session), int(session["data_bytes"]))
        ts = read_exact(timestamps_path(download_dir, session), 8 * int(session["rows"]))
        try:
            stats = wheel_stats(raw)
            tstats = timestamp_stats(ts, int(session["rows"]))
        except ValueError as exc:
            # Report every failing session before stopping, so one run shows them all.
            problems.append(f"{label}: {exc}")
            print(f"inventory {label} FAILED: {exc}")
            continue
        print(f"inventory {label} rows={session['rows']} range={stats['min']:.4f}..{stats['max']:.4f} "
              f"distinct={stats['distinct_values']} top_share={stats['top_count'] / session['rows']:.4f} "
              f"f32={stats['float32_exact_values']} wraps={stats['wraps']} "
              f"step={tstats['median_step_s']:.5f} long_steps={tstats['long_steps']} "
              f"max_step={tstats['max_step_s']:.3f}")
        for kind, blob in (("data", raw), ("timestamps", ts)):
            lines.append(f"{session['asset_id']}\t{kind}\t{len(blob)}\t{hashlib.sha256(blob).hexdigest()}")
            total += len(blob)
    if problems:
        fail("value/timestamp policy failed for " + "; ".join(problems))
    (download_dir / "range_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {len(lines) - 1} ranges, {total} bytes, value policy satisfied")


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
            stats = wheel_stats(raw)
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
            "axes": ["stimulus_frame"],
            "unit": "V",
            "session_label": label,
            "dandiset": session["dandiset"],
            "dandiset_version": session["version"],
            "source_series": f"/acquisition/{session['series']}/data",
            "subject": session["subject"],
            "session_id": session["session_id"],
            "asset_id": session["asset_id"],
            "order": session["order"],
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
        "samples_by_dandiset": dict(Counter(r["dandiset"] for r in rows)),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "code_min": min(r["code_min"] for r in rows),
        "code_max": max(r["code_max"] for r in rows),
        "distinct_values_min": min(r["distinct_values"] for r in rows),
        "top_share_max": max(round(r["top_count"] / r["value_count"], 6) for r in rows),
        "float32_exact_share_max": max(round(r["float32_exact_values"] / r["value_count"], 6) for r in rows),
        "repeat_share_min": min(round(r["repeated_consecutive_values"] / r["value_count"], 6) for r in rows),
        "repeat_share_max": max(round(r["repeated_consecutive_values"] / r["value_count"], 6) for r in rows),
        "wraps_min": min(r["wraps"] for r in rows),
        "wraps_max": max(r["wraps"] for r in rows),
        "long_steps": sum(r["long_steps"] for r in rows),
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
