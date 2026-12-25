#!/usr/bin/env python3
"""Plan, inventory and build the DANDI:001211 head-fixed mouse body-accelerometer voltage samples.

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate the live DANDI draft-version JSON and the asset
                  listing (with per-asset metadata) against sessions.tsv
  meta-plan       walk the HDF5 metadata of every pinned session over locally
                  cached 4 KiB blocks; exit 3 with block_list.txt listing the
                  blocks still needed, or exit 0 after checking every
                  structural pin (sessions.tsv + chunks.tsv) and writing
                  data_list.txt (one byte run per session holding the leading
                  deflate chunks of accelerometer/data)
  inventory       decode every session's leading run (value policy, lattice,
                  quality and duplicate rules) and record the SHA-256 of every
                  fetched run, compressed chunk and decoded vector
  build           emit one float64 sample per kept session + index + stats
  pin             (maintenance only) print sessions.tsv / chunks.tsv rows from
                  the cached metadata of a fresh walk, without enforcing pins
"""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import operator
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001211_mouse_body_accelerometer_voltage_lattice_f64"
SERIES_ID = "body_accelerometer_voltage_f64"
DANDISET = "001211"
VERSION = "draft"
DANDISET_NAME = ("Neurovascular impulse response function (IRF) during spontaneous activity differentially "
                 "reflects intrinsic neuromodulation across cortical regions")
LICENSE = ["spdx:CC-BY-4.0"]
N_ASSETS = 77
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
SPECIES = "Mus musculus - House mouse"
SESSION_DESCRIPTION = ("Neurovascular IRF during spontaneous activity differentially reflects intrinsic "
                       "neuromodulation across cortical regions")
PATH_RE = re.compile(r"sub-(Thy1-\d+)/(sub-\1_ses-\d{8}T\d{6}(?:_obj-[a-z0-9]+)?)_behavior\+ophys\.nwb")
EXIT_NEED_BLOCKS = 3
BLOCK_SIZE = 4096
MERGE_GAP = 65536

ACC_GROUP = "/processing/behavior/BehavioralTimeSeries/accelerometer"
ACC_DESCRIPTION = "body movement of the subject measured over time"
DEFLATE_PIPELINE = [(H.FILTER_DEFLATE, 1, (3,))]  # zlib level 3, the only filter
RATE_HZ = 30000.0

# Bounded leading run: the first RUN_VALUES samples (25.0 s at 30 kHz) of every
# session, taken from the leading ceil(RUN_VALUES / C) whole chunks.
RUN_VALUES = 750_000

# Value policy (fatal): finite, |v| <= VOLT_LIMIT (DAQ full scale is ~+-10 V),
# zero share < ZERO_LIMIT, every value on one affine lattice whose step is
# within STEP_TOL of STEP_NOMINAL, all distinct values within LATTICE_TOL steps
# of the lattice. For (C, 2) chunks the padding column must be all 0x0 bits.
VOLT_LIMIT = 10.5
ZERO_LIMIT = 0.5
STEP_NOMINAL = 0.000322
STEP_TOL = 0.005
LATTICE_TOL = 1e-3
# Quality rule (drop, recorded): a sample whose most common value, or whose
# min/max rail values together, cover more than FLAT_SHARE of the run, or
# that has fewer than MIN_DISTINCT distinct values, is flatlined/rail-pinned.
FLAT_SHARE = 0.80
MIN_DISTINCT = 16
# Duplicate rule (drop, recorded): identical bytes (any session), identical
# lattice-difference sequence (an offset-shifted copy, any session), or within
# one subject >= NEAR_EQUAL of positions holding the identical value or
# >= NEAR_DIFF of positions holding the identical lattice step code.
NEAR_EQUAL = 0.5
NEAR_DIFF = 0.98


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


# --------------------------------------------------------------------- pins
def blob_url(blob_id: str) -> str:
    return f"{S3_PREFIX}{blob_id[:3]}/{blob_id[3:6]}/{blob_id}"


SESSION_FIELDS = ("order", "asset_id", "path", "subject", "session_label", "sample_name", "session_start",
                  "blob_id", "size_bytes", "dandi_etag", "sha256", "rows", "chunk_rows", "chunk_cols", "n_chunks",
                  "data_btree", "lead_chunks", "lead_start", "lead_end", "lead_stored_bytes")
INT_FIELDS = ("order", "size_bytes", "rows", "chunk_rows", "chunk_cols", "n_chunks", "data_btree", "lead_chunks",
              "lead_start", "lead_end", "lead_stored_bytes")
CHUNK_FIELDS = ("asset_id", "chunk_index", "row_offset", "address", "stored_bytes", "sha256")


def load_chunks(recipe_dir: Path) -> dict[str, list[dict[str, object]]]:
    out: dict[str, list[dict[str, object]]] = {}
    with (recipe_dir / "chunks.tsv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if tuple(reader.fieldnames or ()) != CHUNK_FIELDS:
            fail(f"chunks.tsv header {reader.fieldnames}")
        for row in reader:
            item: dict[str, object] = {k: int(row[k]) for k in ("chunk_index", "row_offset", "address",
                                                               "stored_bytes")}
            # "-" = not pinned yet (filled from range_sha256.tsv after the first download)
            item["sha256"] = "" if row["sha256"] == "-" else row["sha256"]
            out.setdefault(row["asset_id"], []).append(item)
    return out


def load_sessions(recipe_dir: Path) -> list[dict[str, object]]:
    with (recipe_dir / "sessions.tsv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if tuple(reader.fieldnames or ()) != SESSION_FIELDS:
            fail(f"sessions.tsv header {reader.fieldnames}")
        rows = list(reader)
    chunks = load_chunks(recipe_dir)
    sessions = []
    for row in rows:
        session: dict[str, object] = dict(row)
        for key in INT_FIELDS:
            session[key] = int(row[key])
        session["url"] = blob_url(str(row["blob_id"]))
        session["chunks"] = chunks.get(str(row["asset_id"]), [])
        sessions.append(session)
    if len(sessions) != N_ASSETS:
        fail(f"sessions.tsv has {len(sessions)} rows, expected {N_ASSETS}")
    if [s["order"] for s in sessions] != list(range(1, len(sessions) + 1)):
        fail("sessions.tsv order column must be 1..n")
    if [s["path"] for s in sessions] != sorted(s["path"] for s in sessions):
        fail("sessions.tsv is not sorted by path")
    for field in ("asset_id", "sample_name", "blob_id", "path"):
        if len({s[field] for s in sessions}) != len(sessions):
            fail(f"sessions.tsv has duplicate {field}")
    if set(chunks) != {s["asset_id"] for s in sessions}:
        fail("chunks.tsv assets differ from sessions.tsv")
    for s in sessions:
        match = PATH_RE.fullmatch(str(s["path"]))
        if not match:
            fail(f"bad asset path {s['path']}")
        if s["session_label"] != match.group(2) or s["subject"] != match.group(1).replace("-", "_"):
            fail(f"session_label/subject {s['session_label']}/{s['subject']} do not match {s['path']}")
        if s["sample_name"] != f"dandi{DANDISET}_{s['session_label']}":
            fail(f"sample_name {s['sample_name']} is not derived from {s['session_label']}")
        c = int(s["chunk_rows"])
        if s["chunk_cols"] not in (1, 2) or c <= 0 or s["rows"] < RUN_VALUES:
            fail(f"{s['session_label']}: bad rows/chunk geometry")
        if s["lead_chunks"] != -(-RUN_VALUES // c) or s["n_chunks"] != -(-int(s["rows"]) // c):
            fail(f"{s['session_label']}: lead_chunks/n_chunks inconsistent with RUN_VALUES and chunk_rows")
        pins = s["chunks"]
        if [p["chunk_index"] for p in pins] != list(range(s["lead_chunks"])) \
                or [p["row_offset"] for p in pins] != [i * c for i in range(s["lead_chunks"])]:
            fail(f"{s['session_label']}: chunks.tsv rows do not cover the leading chunks")
        if sum(p["stored_bytes"] for p in pins) != s["lead_stored_bytes"]:
            fail(f"{s['session_label']}: chunks.tsv stored bytes differ from lead_stored_bytes")
    return sessions


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "sessions" / str(session["asset_id"])


def run_path(download_dir: Path, session: dict[str, object], start: int) -> Path:
    return session_dir(download_dir, session) / f"lead_run_{start:012d}.bin"


# ------------------------------------------------------------ check-metadata
def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    sessions = load_sessions(recipe_dir)
    meta = download_dir / "metadata"
    version = json.loads((meta / "dandiset_version.json").read_text(encoding="utf-8"))
    if version.get("identifier") != f"DANDI:{DANDISET}" or version.get("version") != VERSION:
        fail(f"unexpected dandiset identity {version.get('identifier')} {version.get('version')}")
    if version.get("name") != DANDISET_NAME:
        fail(f"unexpected dandiset name {version.get('name')!r}")
    if version.get("license") != LICENSE:
        fail(f"unexpected license {version.get('license')}")
    if [item.get("status") for item in version.get("access", [])] != ["dandi:OpenAccess"]:
        fail(f"unexpected access {version.get('access')}")
    listing = json.loads((meta / "assets_listing.json").read_text(encoding="utf-8"))
    results = listing.get("results", [])
    if listing.get("next") or listing.get("count") != len(results):
        fail("asset listing is paginated or truncated")
    by_id = {r["asset_id"]: r for r in results}
    missing = [s["asset_id"] for s in sessions if s["asset_id"] not in by_id]
    if missing:
        fail(f"{len(missing)} pinned assets are gone from the draft listing, e.g. {missing[:3]}")
    extra = sorted(r["path"] for r in results if r["asset_id"] not in {s["asset_id"] for s in sessions})
    if extra:
        # Draft dandiset: new uploads are reported, never silently added.
        print(f"WARNING: {len(extra)} unpinned assets in the draft listing are ignored, e.g. {extra[:3]}")
    for session in sessions:
        listed = by_id[session["asset_id"]]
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
    print(f"metadata ok: DANDI:{DANDISET}/{VERSION} {LICENSE[0]} OpenAccess, all {len(sessions)} pinned session "
          f"NWBs listed with matching identity")


# ----------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    """Exact datatype message match; HDF5 may zero-pad the message to 8 bytes."""
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def read_layout(f: H.H5File) -> dict[str, object]:
    """Resolve and validate accelerometer/data + starting_time of one session file."""
    group = f.resolve(ACC_GROUP)
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "TimeSeries" or attrs.get("namespace") != "core":
        raise ValueError(f"accelerometer neurodata_type {attrs.get('neurodata_type')!r}")
    if attrs.get("description") != ACC_DESCRIPTION:
        raise ValueError(f"accelerometer description {attrs.get('description')!r}")
    links = f.group_links(group)
    if sorted(links) != ["data", "starting_time"] or None in links.values():
        raise ValueError(f"accelerometer links {sorted(links)} (want data + starting_time, hard links)")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 2 or shape[1] != 1 or shape[0] < RUN_VALUES:
        raise ValueError(f"accelerometer/data shape {shape} is not (N >= {RUN_VALUES}, 1)")
    rows = int(shape[0])
    if not same_type(data["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 2 or data["filters"] != DEFLATE_PIPELINE:
        raise ValueError(f"accelerometer/data is not chunked deflate-3 only (filters {data['filters']})")
    chunk = tuple(data["chunk_shape"])
    if int(data["element_size"]) != 8 or len(chunk) != 2 or chunk[1] not in (1, 2) or chunk[0] <= 0:
        raise ValueError(f"unexpected data chunk geometry {chunk}")
    chunk_rows, chunk_cols = int(chunk[0]), int(chunk[1])
    da = data["attributes"]
    if da.get("unit") != "V" or da.get("conversion") != 1.0 or da.get("offset") != 0.0 \
            or da.get("resolution") != -1.0:
        raise ValueError(f"data unit/conversion/offset/resolution {da.get('unit')!r}/{da.get('conversion')}/"
                         f"{da.get('offset')}/{da.get('resolution')}")
    st = f.dataset(links["starting_time"])
    if tuple(st["shape"]) != () or not same_type(st["datatype"], H.H5T_IEEE_F64LE) or st["layout_class"] != 1 \
            or int(st["contiguous_size"]) != 8:
        raise ValueError("starting_time is not a contiguous scalar float64")
    if st["attributes"].get("rate") != RATE_HZ or st["attributes"].get("unit") != "seconds":
        raise ValueError(f"starting_time rate/unit {st['attributes'].get('rate')}/{st['attributes'].get('unit')}")
    starting_time = array.array("d", f.read(int(st["contiguous_address"]), 8))
    if sys.byteorder != "little":
        starting_time.byteswap()
    starting_time_s = starting_time[0]
    if not (math.isfinite(starting_time_s) and 0.0 <= starting_time_s < 1.0):
        raise ValueError(f"starting_time {starting_time_s}")
    chunks = f.chunks(int(data["chunk_btree"]), 2)
    expected = {(start, 0, 0) for start in range(0, rows, chunk_rows)}
    offsets = [tuple(item["offsets"]) for item in chunks]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"chunk grid mismatch: expected {len(expected)} chunks, got {len(offsets)}")
    plan = []
    for item in sorted(chunks, key=lambda entry: entry["offsets"]):
        if int(item["filter_mask"]) != 0:
            raise ValueError("chunk skipped a filter (nonzero filter mask)")
        stored, address = int(item["stored_bytes"]), int(item["address"])
        if stored <= 0 or address + stored > f.size:
            raise ValueError(f"chunk at {address} (+{stored}) is empty or outside the file")
        plan.append({"row_offset": int(item["offsets"][0]), "address": address, "stored_bytes": stored})
    spans = sorted((c["address"], c["address"] + c["stored_bytes"]) for c in plan)
    if any(spans[i][1] > spans[i + 1][0] for i in range(len(spans) - 1)):
        raise ValueError("overlapping chunks")
    lead = plan[: -(-RUN_VALUES // chunk_rows)]
    lead_spans = sorted((c["address"], c["address"] + c["stored_bytes"]) for c in lead)
    if any(b[0] - a[1] > MERGE_GAP for a, b in zip(lead_spans, lead_spans[1:])):
        raise ValueError("leading chunks are not one contiguous byte run")
    return {
        "rows": rows,
        "chunk_rows": chunk_rows,
        "chunk_cols": chunk_cols,
        "n_chunks": len(plan),
        "data_btree": int(data["chunk_btree"]),
        "lead_chunks": len(lead),
        "lead_start": lead_spans[0][0],
        "lead_end": lead_spans[-1][1],
        "lead_stored_bytes": sum(c["stored_bytes"] for c in lead),
        "starting_time_s": starting_time_s,
        "lead_plan": lead,
    }


PIN_KEYS = ("rows", "chunk_rows", "chunk_cols", "n_chunks", "data_btree", "lead_chunks", "lead_start", "lead_end",
            "lead_stored_bytes")


def open_session(download_dir: Path, session: dict[str, object]) -> H.H5File:
    store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
    return H.H5File(store, int(session["size_bytes"]))


def session_layout(download_dir: Path, session: dict[str, object]) -> dict[str, object]:
    """Layout of one session from its cached metadata blocks, with every pin enforced."""
    layout = read_layout(open_session(download_dir, session))
    for key in PIN_KEYS:
        if session[key] != layout[key]:
            raise ValueError(f"{key}={layout[key]} != pinned {session[key]}")
    pinned = [(p["row_offset"], p["address"], p["stored_bytes"]) for p in session["chunks"]]
    seen = [(c["row_offset"], c["address"], c["stored_bytes"]) for c in layout["lead_plan"]]
    if pinned != seen:
        raise ValueError("leading chunk addresses/sizes differ from chunks.tsv")
    return layout


# --------------------------------------------------------------- meta-plan
def meta_plan(download_dir: Path, recipe_dir: Path) -> int:
    sessions = load_sessions(recipe_dir)
    requests = []
    for session in sessions:
        store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
        try:
            session_layout(download_dir, session)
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
    total = 0
    with (download_dir / "data_list.txt").open("w", encoding="utf-8") as handle:
        for s in sessions:
            start, end = int(s["lead_start"]), int(s["lead_end"])
            handle.write(f"{s['url']} {start} {end - 1} {run_path(download_dir, s, start)} {s['size_bytes']} "
                         f"{s['dandi_etag']}\n")
            total += end - start
    print(f"meta-plan: {len(sessions)} sessions resolved, {len(sessions)} leading runs, {total} bytes")
    return 0


# ------------------------------------------------------------------ decode
def decode_session(download_dir: Path, session: dict[str, object]):
    """Inflate the leading chunks from the cached run, keep column 0, clip to RUN_VALUES."""
    layout = session_layout(download_dir, session)
    start, end = int(layout["lead_start"]), int(layout["lead_end"])
    path = run_path(download_dir, session, start)
    if not path.is_file():
        raise ValueError(f"missing run file {path.name}; rerun download.sh")
    blob = path.read_bytes()
    if len(blob) != end - start:
        raise ValueError(f"run file {path.name} has {len(blob)} bytes, expected {end - start}")
    rows, c, cols = int(layout["rows"]), int(layout["chunk_rows"]), int(layout["chunk_cols"])
    out = array.array("d")
    chunk_hashes = []
    for chunk in layout["lead_plan"]:
        lo = chunk["address"] - start
        stored = blob[lo : lo + chunk["stored_bytes"]]
        chunk_hashes.append(hashlib.sha256(stored).hexdigest())
        raw = H.inflate_exact(stored, 8 * c * cols)
        values = array.array("d", raw)
        if sys.byteorder != "little":
            values.byteswap()
        if cols == 2:
            words = array.array("Q", raw)
            if any(words[1::2]):
                raise ValueError(f"padding column of chunk at row {chunk['row_offset']} is not all zero")
            values = values[0::2]
        out.extend(values[: min(c, rows - chunk["row_offset"])])
    if len(out) < RUN_VALUES:
        raise ValueError(f"leading chunks hold {len(out)} values < {RUN_VALUES}")
    del out[RUN_VALUES:]
    for pin, digest in zip(session["chunks"], chunk_hashes):
        if pin["sha256"] and pin["sha256"] != digest:
            raise ValueError(f"chunk {pin['chunk_index']} sha256 {digest} != pinned {pin['sha256']}")
    data = out.tobytes() if sys.byteorder == "little" else _swapped(out)
    return layout, data, out, (path, blob), chunk_hashes


def _swapped(values: array.array) -> bytes:
    copy = array.array("d", values)
    copy.byteswap()
    return copy.tobytes()


# ------------------------------------------------------------ value checks
def accel_stats(values: array.array) -> tuple[dict[str, object], array.array | None]:
    """Apply the fatal value policy and compute statistics plus the quality verdict.

    Returns (stats, lattice difference codes or None when the sample is degenerate).
    """
    n = len(values)
    if n != RUN_VALUES:
        raise ValueError(f"{n} values, expected {RUN_VALUES}")
    for position, v in enumerate(values):
        if not math.isfinite(v) or abs(v) > VOLT_LIMIT:
            raise ValueError(f"value {v!r} at {position} is non-finite or beyond +-{VOLT_LIMIT} V")
    zeros = values.count(0.0)
    if zeros >= ZERO_LIMIT * n:
        raise ValueError(f"zero share {zeros / n:.4f} >= {ZERO_LIMIT} (padding column leaked?)")
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    levels = sorted(counts)
    lo, hi = levels[0], levels[-1]
    top = max(counts.values())
    rails = counts[lo] + (counts[hi] if hi != lo else 0)
    reasons = []
    if top > FLAT_SHARE * n:
        reasons.append(f"top value share {top / n:.4f} > {FLAT_SHARE}")
    if rails > FLAT_SHARE * n:
        reasons.append(f"min/max rail share {rails / n:.4f} > {FLAT_SHARE}")
    if len(levels) < MIN_DISTINCT:
        reasons.append(f"{len(levels)} distinct values < {MIN_DISTINCT}")
    stats: dict[str, object] = {
        "min": lo,
        "max": hi,
        "distinct_values": len(levels),
        "top_value_share": round(top / n, 8),
        "rail_value_share": round(rails / n, 8),
        "zero_count": zeros,
        "float32_exact_values": sum(1 for a, b in zip(values, array.array("f", values)) if a == b),
        "repeated_consecutive_values": sum(map(operator.eq, values, values[1:])),
        "value_sum": math.fsum(values),
        "quality": "flatline" if reasons else "ok",
        "quality_reasons": reasons,
    }
    if len(levels) < 2:
        stats.update({"lattice_step_v": None, "lattice_span_steps": 0})
        return stats, None
    g0 = min(b - a for a, b in zip(levels, levels[1:]))
    span_steps = round((hi - lo) / g0)
    step = (hi - lo) / span_steps
    if abs(step / STEP_NOMINAL - 1.0) > STEP_TOL:
        raise ValueError(f"lattice step {step!r} V outside {STEP_NOMINAL} V +-{STEP_TOL:.1%}")
    worst = max(abs((v - lo) / step - round((v - lo) / step)) for v in levels)
    if worst > LATTICE_TOL:
        raise ValueError(f"value off the {step!r} V lattice by {worst:.2e} steps")
    code = {v: round((v - lo) / step) for v in levels}
    codes = array.array("l", (code[v] for v in values))
    diffs = array.array("l", map(operator.sub, codes[1:], codes[:-1]))
    stats.update({"lattice_step_v": step, "lattice_span_steps": span_steps})
    return stats, diffs


def decode_all(download_dir: Path, recipe_dir: Path, keep_runs: bool = False):
    """Decode, check and select every session; yields per-session results in order."""
    records = []
    current_subject = None
    for session in load_sessions(recipe_dir):
        label = session["session_label"]
        try:
            layout, data, values, run, chunk_hashes = decode_session(download_dir, session)
            stats, diffs = accel_stats(values)
        except (ValueError, H.MissingBlock) as exc:
            fail(f"session {label}: {exc}")
        if session["subject"] != current_subject:
            # Sessions are path-ordered, so a subject's files are contiguous; free the
            # previous subject's vectors (near-duplicate checks are within-subject).
            for rec in records:
                if rec["subject"] == current_subject:
                    rec.pop("values", None)
                    rec.pop("diffs", None)
            current_subject = session["subject"]
        rec = {"label": label, "subject": session["subject"], "session": session, "layout": layout,
               "sha256": hashlib.sha256(data).hexdigest(), "values": values, "diffs": diffs, "stats": stats,
               "chunk_hashes": chunk_hashes, "run": run if keep_runs else (run[0], None),
               "run_sha256": hashlib.sha256(run[1]).hexdigest(), "run_bytes": len(run[1])}
        records.append(rec)
        select_one(records)
        yield rec, data


def select_one(records: list[dict[str, object]]) -> None:
    """Mark the newest record as kept (drop == "") or dropped (flatline / duplicate).

    Records arrive in sessions.tsv (path) order and earlier verdicts are final: the
    first session of a duplicate group is kept. Exact-byte and lattice-difference
    duplicates are checked against every kept session; near-duplicates only
    against kept sessions of the same subject (whose vectors are still held).
    """
    rec = records[-1]
    done = records[:-1]
    stats = rec["stats"]
    if stats["quality"] != "ok":
        rec["drop"] = "flatline: " + "; ".join(stats["quality_reasons"])
        return
    kept = [r for r in done if r["drop"] == ""]
    for other in kept:
        if other["sha256"] == rec["sha256"]:
            rec["drop"] = f"duplicate: identical bytes to {other['label']}"
            return
    rec["diff_sha256"] = hashlib.sha256(rec["diffs"].tobytes()).hexdigest()
    for other in kept:
        if other["diff_sha256"] == rec["diff_sha256"]:
            rec["drop"] = f"duplicate: identical lattice-difference sequence to {other['label']}"
            return
    n = len(rec["values"])
    best = [0.0, 0.0]
    for other in kept:
        if other["subject"] != rec["subject"]:
            continue
        equal = sum(map(operator.eq, rec["values"], other["values"])) / n
        same_steps = sum(map(operator.eq, rec["diffs"], other["diffs"])) / (n - 1)
        best = [max(best[0], equal), max(best[1], same_steps)]
        if equal >= NEAR_EQUAL or same_steps >= NEAR_DIFF:
            rec["drop"] = (f"duplicate: near-identical to {other['label']} (equal values {equal:.4f}, "
                           f"equal steps {same_steps:.4f})")
            return
    rec["drop"] = ""
    rec["stats"]["max_same_subject_equal_value_share"] = round(best[0], 8)
    rec["stats"]["max_same_subject_equal_step_share"] = round(best[1], 8)


# --------------------------------------------------------------- inventory
def inventory(download_dir: Path, recipe_dir: Path) -> None:
    lines = ["asset_id\tobject\tbytes\tsha256"]
    total = kept = 0
    for rec, data in decode_all(download_dir, recipe_dir):
        aid = rec["session"]["asset_id"]
        lines.append(f"{aid}\t{rec['run'][0].name}\t{rec['run_bytes']}\t{rec['run_sha256']}")
        for pin, digest in zip(rec["session"]["chunks"], rec["chunk_hashes"]):
            lines.append(f"{aid}\tchunk_{pin['chunk_index']:03d}@{pin['address']}\t{pin['stored_bytes']}\t{digest}")
        lines.append(f"{aid}\tdecoded_leading_run\t{len(data)}\t{rec['sha256']}")
        total += rec["run_bytes"]
        kept += rec["drop"] == ""
        s = rec["stats"]
        print(f"inventory {rec['label']} rows={rec['layout']['rows']} C={rec['layout']['chunk_rows']}x"
              f"{rec['layout']['chunk_cols']} range={s['min']:.4f}..{s['max']:.4f} distinct={s['distinct_values']} "
              f"step={s['lattice_step_v']} top={s['top_value_share']:.4f} "
              f"{'KEEP' if rec['drop'] == '' else 'DROP ' + rec['drop']}")
    (download_dir / "range_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {total} fetched run bytes, {kept} of {N_ASSETS} sessions kept")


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
    rows, dropped = [], []
    for rec, data in decode_all(download_dir, recipe_dir):
        session, layout, stats = rec["session"], rec["layout"], rec["stats"]
        if rec["drop"]:
            dropped.append({"session_label": rec["label"], "asset_id": session["asset_id"], "reason": rec["drop"]})
            print(f"dropped {rec['label']}: {rec['drop']}")
            continue
        name = f"{session['sample_name']}.bin"
        # The decoded little-endian float64 column-0 values of the leading run are the sample.
        (sample_dir / name).write_bytes(data)
        row = {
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
            "sha256": rec["sha256"],
            "shape": [len(data) // 8],
            "axes": ["daq_sample_30khz"],
            "unit": "V",
            "sampling_rate_hz": RATE_HZ,
            "duration_s": RUN_VALUES / RATE_HZ,
            "starting_time_s": layout["starting_time_s"],
            "session_label": rec["label"],
            "subject": session["subject"],
            "session_start": session["session_start"],
            "asset_id": session["asset_id"],
            "order": session["order"],
            "source_rows": layout["rows"],
            "chunk_rows": layout["chunk_rows"],
            "chunk_cols": layout["chunk_cols"],
            "lead_chunks": layout["lead_chunks"],
        }
        row.update({k: v for k, v in stats.items() if k not in ("quality", "quality_reasons")})
        rows.append(row)
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    steps = [r["lattice_step_v"] for r in rows]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "pinned_sessions": N_ASSETS,
        "samples": len(rows),
        "dropped": dropped,
        "subjects": len({r["subject"] for r in rows}),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "run_values": RUN_VALUES,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "lattice_step_v_min": min(steps),
        "lattice_step_v_max": max(steps),
        "distinct_values_min": min(r["distinct_values"] for r in rows),
        "distinct_values_max": max(r["distinct_values"] for r in rows),
        "top_value_share_max": max(r["top_value_share"] for r in rows),
        "zero_count": sum(r["zero_count"] for r in rows),
        "float32_exact_values": sum(r["float32_exact_values"] for r in rows),
        "max_same_subject_equal_value_share": max(r["max_same_subject_equal_value_share"] for r in rows),
        "max_same_subject_equal_step_share": max(r["max_same_subject_equal_step_share"] for r in rows),
        "chunk_layouts": sorted({f"{r['chunk_rows']}x{r['chunk_cols']}" for r in rows}),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))


# --------------------------------------------------------------------- pin
def pin(download_dir: Path, listing: Path) -> int:
    """Maintenance: walk cached metadata (fetching nothing) and print pins for every listed asset."""
    results = sorted(json.loads(listing.read_text(encoding="utf-8"))["results"], key=lambda r: r["path"])
    session_rows, chunk_rows, requests = [], [], []
    for order, r in enumerate(results, 1):
        m = r["metadata"]
        match = PATH_RE.fullmatch(r["path"])
        if not match:
            fail(f"unexpected path {r['path']}")
        s = {"asset_id": r["asset_id"], "size_bytes": r["size"]}
        store = H.BlockStore(session_dir(download_dir, s) / "meta", r["size"], BLOCK_SIZE)
        try:
            layout = read_layout(H.H5File(store, r["size"]))
        except H.MissingBlock as missing:
            start, end = store.block_span(missing.index)
            requests.append(f"{blob_url(r['blob'])} {start} {end - 1} {store.block_path(missing.index)} "
                            f"{r['size']} {m['digest']['dandi:dandi-etag']}")
            continue
        label = match.group(2)
        session_rows.append([order, r["asset_id"], r["path"], m["wasAttributedTo"][0]["identifier"], label,
                             f"dandi{DANDISET}_{label}", m["wasGeneratedBy"][0]["startDate"], r["blob"], r["size"],
                             m["digest"]["dandi:dandi-etag"], m["digest"]["dandi:sha2-256"]]
                            + [layout[k] for k in PIN_KEYS])
        for i, c in enumerate(layout["lead_plan"]):
            chunk_rows.append([r["asset_id"], i, c["row_offset"], c["address"], c["stored_bytes"], "-"])
    if requests:
        (download_dir / "block_list.txt").write_text("\n".join(requests) + "\n", encoding="utf-8")
        print(f"pin: {len(requests)} assets still need metadata blocks", file=sys.stderr)
        return EXIT_NEED_BLOCKS
    with open(download_dir / "sessions.pin.tsv", "w", encoding="utf-8") as handle:
        handle.write("\t".join(SESSION_FIELDS) + "\n")
        for row in session_rows:
            handle.write("\t".join(map(str, row)) + "\n")
    with open(download_dir / "chunks.pin.tsv", "w", encoding="utf-8") as handle:
        handle.write("\t".join(CHUNK_FIELDS) + "\n")
        for row in chunk_rows:
            handle.write("\t".join(map(str, row)) + "\n")
    print(f"pin: wrote {len(session_rows)} sessions, {len(chunk_rows)} leading chunks")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["check-metadata", "meta-plan", "inventory", "build", "pin"])
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--recipe-dir", type=Path)
    parser.add_argument("--listing", type=Path)
    args = parser.parse_args()
    if args.command == "build":
        build(args.data_root, args.recipe_dir)
        return 0
    if args.command == "check-metadata":
        check_metadata(args.download_dir, args.recipe_dir)
        return 0
    if args.command == "meta-plan":
        return meta_plan(args.download_dir, args.recipe_dir)
    if args.command == "pin":
        return pin(args.download_dir, args.listing)
    inventory(args.download_dir, args.recipe_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
