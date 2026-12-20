#!/usr/bin/env python3
"""Plan, inventory and build the DANDI:000678 online pupil-diameter samples.

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate the live DANDI version JSON and the asset listing
                  (with per-asset metadata) against sessions.tsv (all 391
                  session NWB files of the version)
  meta-plan       walk the HDF5 metadata of every pinned session over locally
                  cached 4 KiB blocks; exit 3 with block_list.txt listing the
                  blocks still needed, or exit 0 after checking every
                  structural pin and writing data_ranges.tsv / data_list.txt
                  (the exact byte spans of /acquisition/pupil_diameter/data
                  and /timestamps)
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
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000678_mouse_pupil_diameter_f64"
SERIES_ID = "pupil_diameter_online_px_f64"
DANDISET = "DANDI:000678"
VERSION = "0.261020.0029"
DATASET_NAME = "Pupil and movement measurements during mouse auditory and visual discrimination"
LICENSE = ["spdx:CC-BY-4.0"]
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
SPECIES = "Mus musculus - House mouse"
SESSION_DESCRIPTION = "Behavior data. Two-alternative choice visual/auditory discrimination."
EXIT_NEED_BLOCKS = 3
BLOCK_SIZE = 4096

N_ASSETS = 391
N_SUBJECTS = 13
ASSET_PATH_RE = re.compile(r"sub-(BW\d{3})/sub-\1_(ses-(\d{8})T(\d{6}))\.nwb")

PUPIL_GROUP = "/acquisition/pupil_diameter"
PUPIL_DESCRIPTION = ("Pixel length of the long axis of the pupil per frame calculated online "
                     "during behavioral performance.")
PUPIL_UNIT = "pixels"

# Value policy. No NaN or Inf occurs in the 26 probed sessions (2 per subject);
# a quiet NaN (either sign, no payload) would be kept as stored, any other
# non-finite pattern is fatal. Exact 0.0 marks frames where the online fit
# failed (blink / tracking loss); kept as stored. Negative values and values
# above MAX_PIXELS (beyond any eye-camera frame) are fatal.
NAN_BITS = (0x7FF8000000000000, 0xFFF8000000000000)
EXP_MASK = 0x7FF0000000000000
SIGN_BIT = 0x8000000000000000
MAX_PIXELS = 1000.0
MAX_NAN_FRACTION = 0.10       # degenerate-sample guard (probed: 0)
MAX_ZERO_FRACTION = 0.20      # degenerate-sample guard (full scan: 0 .. 0.0708 outside the 2 pinned exclusions)
MIN_DISTINCT_FINITE = 1000    # degenerate-sample guard (probed: >= 23,570)
MIN_LATTICE_SHARE = 0.999     # values are written with 6 decimals (probed: 100%)

# Sessions whose online pupil fit failed for (almost) the whole session: the
# trace is a constant 0.0 (failed-fit marker), a degenerate sample. They are
# downloaded and checked like every session, then excluded from the output,
# and the exclusion is enforced: each must hold >= 99% exact +0.0 values.
# Any other session failing the value policy is fatal (no silent skipping).
# Realized (full scan of all 391 downloaded spans, 2026-12-19):
#   sub-BW046_ses-20211118T084349  218,156 of 218,161 values 0.0 (6 distinct)
#   sub-BW071_ses-20220717T143625  149,849 of 149,849 values 0.0
EXCLUDED_FAILED_FIT = {
    "sub-BW046_ses-20211118T084349": "68ede3e1-918f-4bde-8fad-afc5da7ad3c0",
    "sub-BW071_ses-20220717T143625": "5a6d604f-7ed4-41f9-a830-8336a8ae8492",
}
EXCLUDED_MIN_ZERO_FRACTION = 0.99

# Timestamps (validation and index only): ~29.5 Hz eye-camera frames
# (median step 0.0339 s in every session). Fatal: a non-finite or
# non-increasing timestamp, a median step outside [0.030, 0.040] s, fewer
# than 90% of the steps within [0.020, 0.050] s, or any step above 60 s.
# Realized over all 391 sessions (full scan): median step 0.03293..0.03391 s,
# 92.6% .. 100% in band (every out-of-band step is a dropped-frame step above
# 0.05 s; none below 0.032 s); max step 26.78 s (one acquisition pause in the
# 3-hour session sub-BW059_ses-20220306T110232), 3 sessions with one step
# above 2 s; steps above 0.88 s total at most 0.25% of any session's span.
STEP_MEDIAN_RANGE = (0.030, 0.040)
STEP_BAND = (0.020, 0.050)
MIN_BAND_SHARE = 0.90
MAX_STEP = 60.0
LONG_STEP = 0.2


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
    if len({s["subject"] for s in sessions}) != N_SUBJECTS:
        fail("sessions.tsv does not cover the 13 subjects")
    for s in sessions:
        match = ASSET_PATH_RE.fullmatch(str(s["path"]))
        if not match or s["subject"] != match.group(1) or \
                s["session_label"] != f"sub-{match.group(1)}_{match.group(2)}":
            fail(f"bad path/subject/label {s['path']} {s['subject']} {s['session_label']}")
        d, t = match.group(3), match.group(4)
        if s["session_start"] != f"{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:]}":
            fail(f"session_start {s['session_start']} does not match {s['path']}")
        if s["data_bytes"] != 8 * s["rows"] or s["rows"] <= 0:
            fail(f"{s['session_label']}: data_bytes != 8 x rows")
    return sessions


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "sessions" / str(session["asset_id"])


def data_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "pupil_data.bin"


def timestamps_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / "pupil_timestamps.bin"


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
    summary = version.get("assetsSummary") or {}
    if summary.get("numberOfFiles") != N_ASSETS or summary.get("numberOfSubjects") != N_SUBJECTS:
        fail(f"assetsSummary {summary.get('numberOfFiles')} files / {summary.get('numberOfSubjects')} subjects")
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
    """Resolve and validate /acquisition/pupil_diameter of one session file."""
    group = f.resolve(PUPIL_GROUP)
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "TimeSeries":
        raise ValueError(f"pupil_diameter neurodata_type {attrs.get('neurodata_type')!r}")
    if attrs.get("description") != PUPIL_DESCRIPTION:
        raise ValueError(f"pupil_diameter description {attrs.get('description')!r}")
    links = f.group_links(group)
    for name in ("data", "timestamps"):
        if links.get(name) is None:
            raise ValueError(f"{PUPIL_GROUP}/{name} missing or a soft link")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"pupil_diameter/data shape {shape} is not 1-D")
    if not same_type(data["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 1 or data["filters"]:
        raise ValueError("pupil_diameter/data is not contiguous and unfiltered")
    if int(data["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("data contiguous size != 8 x N")
    da = data["attributes"]
    if da.get("conversion") != 1.0 or da.get("offset", 0.0) != 0.0:
        raise ValueError(f"data conversion/offset {da.get('conversion')}/{da.get('offset')} != 1/0")
    if da.get("unit") != PUPIL_UNIT:
        raise ValueError(f"data unit {da.get('unit')!r} != {PUPIL_UNIT!r}")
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
        store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
        try:
            layouts[session["asset_id"]] = read_layout(H.H5File(store, int(session["size_bytes"])))
        except H.MissingBlock as missing:
            start, end = store.block_span(missing.index)
            requests.append((session["url"], start, end - 1, store.block_path(missing.index),
                             session["size_bytes"], session["dandi_etag"]))
        except ValueError as exc:
            fail(f"session {session['session_label']}: {exc} (chunked/filtered or changed file; not guessing)")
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
    with (download_dir / "data_list.txt").open("w", encoding="utf-8") as handle:
        for aid, _kind, start, end, url, total, etag, local in rows:
            handle.write(f"{url} {start} {end} {download_dir / local} {total} {etag}\n")
    total = sum(r[3] - r[2] + 1 for r in rows)
    print(f"meta-plan: {len(sessions)} sessions resolved, {len(rows)} ranges, {total} bytes")
    return 0


# ------------------------------------------------------------ value checks
def pupil_stats(raw: bytes) -> dict[str, object]:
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
    nan_count = 0
    run = longest = 0
    for position, word in enumerate(words):
        if word & EXP_MASK == EXP_MASK:
            if word not in NAN_BITS:
                raise ValueError(f"non-finite value bits {word:#018x} at {position} (only quiet NaN allowed)")
            nan_count += 1
            run += 1
            if run > longest:
                longest = run
        else:
            if word & SIGN_BIT:
                raise ValueError(f"negative pupil length (bits {word:#018x}) at {position}")
            run = 0
    finite = array.array("d", (v for v, w in zip(values, words) if w & EXP_MASK != EXP_MASK))
    if not finite:
        raise ValueError("no finite values")
    lo, hi = min(finite), max(finite)
    if hi > MAX_PIXELS:
        raise ValueError(f"pupil length {hi} px exceeds {MAX_PIXELS}")
    nan_fraction = nan_count / len(values)
    if nan_fraction > MAX_NAN_FRACTION:
        raise ValueError(f"NaN fraction {nan_fraction:.4f} > {MAX_NAN_FRACTION}")
    zeros = finite.count(0.0)
    if zeros / len(values) > MAX_ZERO_FRACTION:
        raise ValueError(f"zero (failed-fit) fraction {zeros / len(values):.4f} > {MAX_ZERO_FRACTION}")
    distinct_set = set(finite)
    distinct = len(distinct_set)
    if distinct < MIN_DISTINCT_FINITE:
        raise ValueError(f"only {distinct} distinct finite values")
    off_lattice = {v for v in distinct_set if round(v, 6) != v}
    lattice = len(finite) - (sum(1 for v in finite if v in off_lattice) if off_lattice else 0)
    if lattice < MIN_LATTICE_SHARE * len(finite):
        raise ValueError(f"only {lattice}/{len(finite)} values on the 6-decimal lattice")
    as_f32 = array.array("f", finite)
    f32_exact = sum(1 for a, b in zip(finite, as_f32) if a == b)
    repeats = sum(1 for a, b in zip(values, values[1:]) if a == b)  # NaN != NaN: not counted
    positive = sorted(v for v in finite if v > 0.0)
    return {
        "min": lo,
        "max": hi,
        "median_positive": positive[len(positive) // 2] if positive else 0.0,
        "nan_count": nan_count,
        "nan_fraction": round(nan_fraction, 8),
        "max_nan_run": longest,
        "zero_count": zeros,
        "distinct_finite_values": distinct,
        "six_decimal_values": lattice,
        "float32_exact_values": f32_exact,
        "repeated_consecutive_values": repeats,
        "finite_sum": math.fsum(finite),
    }


def timestamp_stats(raw: bytes, rows: int) -> dict[str, object]:
    """Classify the frame steps; fatal outside the ~29.5 Hz frame-clock policy."""
    t = array.array("d")
    t.frombytes(raw)
    if sys.byteorder != "little":
        t.byteswap()
    if len(t) != rows:
        raise ValueError(f"{len(t)} timestamps, expected {rows}")
    if not all(math.isfinite(x) for x in t):
        raise ValueError("non-finite timestamp")
    steps = array.array("d", (b - a for a, b in zip(t, t[1:])))
    if not steps:
        raise ValueError("fewer than two timestamps")
    if not min(steps) > 0.0:
        raise ValueError(f"non-increasing timestamp step {min(steps)!r}")
    ordered = sorted(steps)
    median = ordered[len(ordered) // 2]
    if not STEP_MEDIAN_RANGE[0] <= median <= STEP_MEDIAN_RANGE[1]:
        raise ValueError(f"median frame step {median} s outside {STEP_MEDIAN_RANGE}")
    in_band = sum(1 for s in steps if STEP_BAND[0] <= s <= STEP_BAND[1])
    if in_band < MIN_BAND_SHARE * len(steps):
        raise ValueError(f"only {in_band}/{len(steps)} frame steps within {STEP_BAND} s")
    if ordered[-1] > MAX_STEP:
        raise ValueError(f"frame step {ordered[-1]} s above {MAX_STEP} s")
    return {
        "first_time_s": t[0],
        "last_time_s": t[-1],
        "median_step_s": median,
        "steps_in_band": in_band,
        "long_steps": sum(1 for s in steps if s > LONG_STEP),
        "max_step_s": ordered[-1],
    }


def excluded_check(raw: bytes) -> int:
    """Confirm a pinned excluded session is a failed-fit (constant 0.0) trace."""
    count = len(raw) // 8
    zeros = sum(1 for (bits,) in struct.iter_unpack("<Q", raw) if bits == 0)
    if count == 0 or zeros < EXCLUDED_MIN_ZERO_FRACTION * count:
        raise ValueError(f"pinned failed-fit exclusion holds only {zeros}/{count} zero values")
    return zeros


def read_exact(path: Path, size: int) -> bytes:
    data = path.read_bytes()
    if len(data) != size:
        fail(f"{path} has {len(data)} bytes, expected {size}")
    return data


# --------------------------------------------------------------- inventory
def inventory(download_dir: Path, recipe_dir: Path) -> None:
    lines = ["asset_id\tkind\tbytes\tsha256"]
    total = zeros = 0
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        raw = read_exact(data_path(download_dir, session), int(session["data_bytes"]))
        ts = read_exact(timestamps_path(download_dir, session), 8 * int(session["rows"]))
        if label in EXCLUDED_FAILED_FIT:
            try:
                if EXCLUDED_FAILED_FIT[label] != session["asset_id"]:
                    raise ValueError("excluded asset id differs from sessions.tsv")
                dead = excluded_check(raw)
                timestamp_stats(ts, int(session["rows"]))
            except ValueError as exc:
                fail(f"session {label}: {exc}")
            print(f"inventory {label} rows={session['rows']} EXCLUDED failed-fit trace ({dead} zero values)")
            for kind, blob in (("data", raw), ("timestamps", ts)):
                lines.append(f"{session['asset_id']}\t{kind}\t{len(blob)}\t{hashlib.sha256(blob).hexdigest()}")
                total += len(blob)
            continue
        try:
            stats = pupil_stats(raw)
            tstats = timestamp_stats(ts, int(session["rows"]))
        except ValueError as exc:
            fail(f"session {label}: {exc}")
        zeros += int(stats["zero_count"])
        print(f"inventory {label} rows={session['rows']} nan={stats['nan_count']} zeros={stats['zero_count']} "
              f"range={stats['min']:.3f}..{stats['max']:.3f} median={stats['median_positive']:.3f} "
              f"step={tstats['median_step_s']:.5f}")
        for kind, blob in (("data", raw), ("timestamps", ts)):
            lines.append(f"{session['asset_id']}\t{kind}\t{len(blob)}\t{hashlib.sha256(blob).hexdigest()}")
            total += len(blob)
    labels = {str(session["session_label"]) for session in load_sessions(recipe_dir)}
    if not set(EXCLUDED_FAILED_FIT) <= labels:
        fail("a pinned failed-fit exclusion is not in sessions.tsv")
    (download_dir / "range_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {len(lines) - 1} ranges, {total} bytes, {zeros} failed-fit zeros, value policy satisfied")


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
    excluded: list[str] = []
    seen: set[str] = set()
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        raw = read_exact(data_path(download_dir, session), int(session["data_bytes"]))
        ts = read_exact(timestamps_path(download_dir, session), 8 * int(session["rows"]))
        if label in EXCLUDED_FAILED_FIT:
            try:
                if EXCLUDED_FAILED_FIT[label] != session["asset_id"]:
                    raise ValueError("excluded asset id differs from sessions.tsv")
                dead = excluded_check(raw)
                timestamp_stats(ts, int(session["rows"]))
            except ValueError as exc:
                fail(f"session {label}: {exc}")
            print(f"excluded {label}: failed-fit trace, {dead}/{len(raw) // 8} values 0.0")
            excluded.append(label)
            continue
        try:
            stats = pupil_stats(raw)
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
            "axes": ["eye_camera_frame"],
            "unit": "pixel",
            "session_label": label,
            "subject": session["subject"],
            "session_start": session["session_start"],
            "asset_id": session["asset_id"],
            "order": session["order"],
            **stats,
            **tstats,
        })
    if sorted(excluded) != sorted(EXCLUDED_FAILED_FIT):
        fail(f"excluded sessions {excluded} differ from the pinned set")
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    values = sum(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "excluded_failed_fit_sessions": excluded,
        "subjects": len({r["subject"] for r in rows}),
        "values": values,
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "median_positive_min": min(r["median_positive"] for r in rows),
        "median_positive_max": max(r["median_positive"] for r in rows),
        "nan_count": sum(r["nan_count"] for r in rows),
        "zero_count": sum(r["zero_count"] for r in rows),
        "zero_fraction_max": max(round(r["zero_count"] / r["value_count"], 6) for r in rows),
        "float32_exact_values": sum(r["float32_exact_values"] for r in rows),
        "six_decimal_values": sum(r["six_decimal_values"] for r in rows),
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
