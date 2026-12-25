#!/usr/bin/env python3
"""Build path of the DANDI:001038 raw 470 nm fiber-photometry recipe (pure standard library).

Commands (all local; network I/O is done by download.sh with curl):
  select          print the deterministic cohort-balanced selection from cached listing pages
  check-metadata  validate license / version / listing and the pinned selection (sessions.tsv)
  meta-plan       walk each pinned NWB file's HDF5 metadata over cached 4 KiB blocks; exit 3 with
                  block_list.txt when blocks are missing, else write data_list.txt (one chunk range
                  per session) and exit 0
  inventory       inflate every cached chunk, apply the value policy, record SHA-256s
  build           write one float64 sample per kept (session, fiber) trace plus the index
  pin             maintenance: print sessions.tsv rows from a completed metadata cache

Source object per session: /acquisition/FiberPhotometryResponseSeries/data, H5T_IEEE_F64LE,
shape (N,) for one fiber or (N, 2) for two fibers, stored as ONE deflate(4) chunk covering the
whole dataset. Rows are 10 ms bins (starting_time rate 100.0 Hz). Fibers are de-interleaved: each
fiber column becomes its own sample, values kept bit for bit in row order (NaN bins included).
"""

from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001038_snc_dopamine_fiber_photometry_rebinned_fluorescence_f64"
SERIES_ID = "snc_dopamine_470nm_raw_fluorescence_f64"
DANDISET = "001038"
VERSION = "0.261209.0921"
DANDISET_NAME = "Unique functional responses differentially map onto genetic subtypes of dopamine neurons"
LICENSE = ["spdx:CC-BY-4.0"]
LISTING_COUNT = 1238
LISTING_PAGES = 2
COHORTS = ("Anxa", "Calb", "Dat", "Raldh", "VGlut")
PER_COHORT = 26
# series_census.tsv (recipe dir) records, for every asset of the pinned version, whether its NWB
# file holds /acquisition/FiberPhotometryResponseSeries (2026-12-25 HDF5 header census over 4 KiB
# byte ranges, see README). Only sessions with the series are eligible for selection.
CENSUS_FIELDS = ["asset_id", "path", "has_series", "rows", "n_fibers"]
BLOCK_SIZE = 4096
SERIES_GROUP = "FiberPhotometryResponseSeries"
SERIES_DESCRIPTION = ("Raw green fluorescence collected during 470 nm illumination re-binned to 100 Hz "
                      "and acquired with one or two optical fibers.")
SERIES_MEMBERS = {"data", "fiber_photometry_table_region", "starting_time"}
F64_TYPE = H.H5T_IEEE_F64LE
DEFLATE_LEVEL = 4
RATE = 100.0
# Value policy.
QUIET_NANS = {0xFFF8000000000000, 0x7FF8000000000000}
VALUE_LIMIT = 10.0           # |finite value| above this (scope volts) is fatal
MIN_FINITE = 1000            # drop a trace with fewer finite values
MAX_NAN_SHARE = 0.25         # drop a trace with a larger NaN share
MIN_DISTINCT = 256           # drop a trace with fewer distinct finite values
MAX_TOP_SHARE = 0.5          # drop a trace whose most common finite value covers more

PIN_FIELDS = ["order", "cohort", "subject", "asset_id", "path", "session_label", "blob_id", "size_bytes",
              "dandi_etag", "sha256", "content_url", "rows", "n_fibers", "chunk_address",
              "chunk_stored_bytes", "meta_blocks"]


def fail(message: str) -> None:
    raise ValueError(message)


# ---------------------------------------------------------------- selection
def subject_of(path: str) -> str:
    head = path.split("/", 1)[0]
    if not head.startswith("sub-"):
        fail(f"unexpected asset path {path!r}")
    return head[4:]


def cohort_of(subject: str) -> str:
    cohort = subject.split("-", 1)[0]
    if cohort not in COHORTS:
        fail(f"unexpected cohort in subject {subject!r}")
    return cohort


def load_census(recipe_dir: Path, assets: list[dict]) -> set[str]:
    """Return the asset ids that hold the series; the census must cover the listing exactly."""
    with (recipe_dir / "series_census.tsv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != CENSUS_FIELDS:
        fail("series_census.tsv header changed")
    listed = {a["asset_id"]: a["path"] for a in assets}
    census = {r["asset_id"]: r for r in rows}
    if len(census) != len(rows) or set(census) != set(listed):
        fail("series_census.tsv does not cover exactly the listed assets")
    for asset_id, row in census.items():
        if row["path"] != listed[asset_id] or row["has_series"] not in ("0", "1"):
            fail(f"series_census.tsv row for {asset_id} is inconsistent")
    return {asset_id for asset_id, row in census.items() if row["has_series"] == "1"}


def select(assets: list[dict], qualifying: set[str]) -> list[dict]:
    """Deterministic cohort-balanced selection.

    Per cohort (Anxa, Calb, Dat, Raldh, VGlut): subjects sorted by id, each with its sessions that
    hold the series (``qualifying``, from series_census.tsv);
    PER_COHORT sessions are allotted round-robin over the subjects (one per subject per round, in
    subject order, while the subject has sessions left); a subject allotted q of its n sessions
    (sorted by path) gets those at indices floor((i + 0.5) * n / q), i = 0..q-1, i.e. spread
    evenly over its recording days.
    """
    by_subject: dict[str, list[dict]] = collections.defaultdict(list)
    for asset in assets:
        if not asset["path"].endswith(".nwb"):
            continue
        if asset["asset_id"] not in qualifying:
            continue
        by_subject[subject_of(asset["path"])].append(asset)
    chosen: list[dict] = []
    for cohort in COHORTS:
        subjects = sorted(s for s in by_subject if cohort_of(s) == cohort)
        quota = {s: 0 for s in subjects}
        total, progressed = 0, True
        while total < PER_COHORT and progressed:
            progressed = False
            for s in subjects:
                if total >= PER_COHORT:
                    break
                if quota[s] < len(by_subject[s]):
                    quota[s] += 1
                    total += 1
                    progressed = True
        if total != PER_COHORT:
            fail(f"cohort {cohort} has only {total} eligible sessions")
        for s in subjects:
            sessions = sorted(by_subject[s], key=lambda a: a["path"])
            n, q = len(sessions), quota[s]
            for i in range(q):
                asset = sessions[int((i + 0.5) * n / q)]
                chosen.append({**asset, "cohort": cohort, "subject": s})
    return chosen


def load_listing(download_dir: Path) -> list[dict]:
    assets: list[dict] = []
    for page in range(1, LISTING_PAGES + 1):
        path = download_dir / "metadata" / f"assets_page_{page}.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        # The DANDI paginator reports the total count on page 1 only (null afterwards).
        if doc.get("count") != (LISTING_COUNT if page == 1 else None) and doc.get("count") != LISTING_COUNT:
            fail(f"listing page {page} count {doc.get('count')} != pinned {LISTING_COUNT}")
        if page == LISTING_PAGES and doc.get("next") is not None:
            fail("listing has more pages than pinned")
        assets += doc["results"]
    if len(assets) != LISTING_COUNT or len({a["asset_id"] for a in assets}) != LISTING_COUNT:
        fail(f"listing holds {len(assets)} assets, expected {LISTING_COUNT} unique")
    return assets


def s3_url(asset: dict) -> str:
    urls = [u for u in asset["metadata"]["contentUrl"] if u.startswith("https://dandiarchive.s3.amazonaws.com/blobs/")]
    if len(urls) != 1:
        fail(f"asset {asset['asset_id']} lacks a unique S3 contentUrl")
    blob = asset["blob"]
    want = f"https://dandiarchive.s3.amazonaws.com/blobs/{blob[0:3]}/{blob[3:6]}/{blob}"
    if urls[0] != want:
        fail(f"asset {asset['asset_id']} contentUrl {urls[0]} != blob path {want}")
    return urls[0]


def read_pins(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "sessions.tsv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != PIN_FIELDS:
        fail("sessions.tsv header changed")
    for row in rows:
        for key in ("order", "size_bytes", "rows", "n_fibers", "chunk_address", "chunk_stored_bytes"):
            row[key] = int(row[key])
        row["meta_blocks"] = [int(x) for x in row["meta_blocks"].split(",")]
    if [r["order"] for r in rows] != list(range(1, len(rows) + 1)):
        fail("sessions.tsv order column is not 1..n")
    return rows


def check_metadata(download_dir: Path, recipe_dir: Path) -> list[dict]:
    version = json.loads((download_dir / "metadata" / "dandiset_version.json").read_text(encoding="utf-8"))
    if version.get("identifier") != f"DANDI:{DANDISET}" or version.get("version") != VERSION:
        fail(f"version metadata is {version.get('identifier')} {version.get('version')}")
    if version.get("name") != DANDISET_NAME:
        fail(f"dandiset name changed: {version.get('name')!r}")
    if version.get("license") != LICENSE:
        fail(f"license changed: {version.get('license')}")
    if [a.get("status") for a in version.get("access", [])] != ["dandi:OpenAccess"]:
        fail(f"access changed: {version.get('access')}")
    assets = load_listing(download_dir)
    pins = read_pins(recipe_dir)
    chosen = select(assets, load_census(recipe_dir, assets))
    if [a["asset_id"] for a in chosen] != [p["asset_id"] for p in pins]:
        fail("live selection differs from sessions.tsv")
    for asset, pin in zip(chosen, pins):
        meta = asset["metadata"]
        digest = meta.get("digest", {})
        live = {
            "cohort": asset["cohort"], "subject": asset["subject"], "path": asset["path"],
            "session_label": Path(asset["path"]).stem, "blob_id": asset["blob"], "size_bytes": asset["size"],
            "dandi_etag": digest.get("dandi:dandi-etag"), "sha256": digest.get("dandi:sha2-256"),
            "content_url": s3_url(asset),
        }
        for key, value in live.items():
            if pin[key] != value:
                fail(f"{pin['asset_id']}: listing {key}={value!r} != pinned {pin[key]!r}")
        if meta.get("contentSize") != asset["size"] or meta.get("encodingFormat") != "application/x-nwb":
            fail(f"{pin['asset_id']}: size/encoding metadata changed")
        if [a.get("status") for a in meta.get("access", [])] != ["dandi:OpenAccess"]:
            fail(f"{pin['asset_id']}: not OpenAccess")
        species = {p.get("species", {}).get("name") for p in meta.get("wasAttributedTo", [])}
        if species != {"Mus musculus - House mouse"}:
            fail(f"{pin['asset_id']}: species {species}")
    print(f"check-metadata ok license={LICENSE[0]} listing={LISTING_COUNT} pinned={len(pins)} "
          f"per_cohort={dict(collections.Counter(p['cohort'] for p in pins))}")
    return pins


# ------------------------------------------------------------------ HDF5 walk
def read_layout(f: H.H5File) -> dict:
    """Locate and validate /acquisition/FiberPhotometryResponseSeries; return its geometry."""
    root = f.group_links(f.root_header)
    if root.get("acquisition") is None:
        fail("no /acquisition group")
    acq = f.group_links(root["acquisition"])
    if acq.get(SERIES_GROUP) is None:
        fail(f"no /acquisition/{SERIES_GROUP} (members {sorted(acq)})")
    group = acq[SERIES_GROUP]
    attrs = f.attributes(f.messages(group))
    if (attrs.get("neurodata_type"), attrs.get("namespace")) != ("FiberPhotometryResponseSeries", "ndx-fiber-photometry"):
        fail(f"series type changed: {attrs.get('neurodata_type')} {attrs.get('namespace')}")
    if attrs.get("description") != SERIES_DESCRIPTION:
        fail(f"series description changed: {attrs.get('description')!r}")
    links = f.group_links(group)
    if set(links) != SERIES_MEMBERS or any(v is None for v in links.values()):
        fail(f"series members changed: {sorted(links)}")
    data = f.dataset(links["data"])
    dtype = bytes(data["datatype"])
    if dtype[: len(F64_TYPE)] != F64_TYPE or any(dtype[len(F64_TYPE):]):
        fail(f"data type is not H5T_IEEE_F64LE ({dtype.hex()})")
    shape = tuple(data["shape"])
    if len(shape) == 1:
        rows, fibers = shape[0], 1
    elif len(shape) == 2 and shape[1] == 2:
        rows, fibers = shape
    else:
        fail(f"data shape {shape} is neither (N,) nor (N, 2)")
    if rows <= 0:
        fail("empty data")
    if data["layout_class"] != 2:
        fail("data is not chunked")
    if tuple(data["chunk_shape"]) != shape or int(data["element_size"]) != 8:
        fail(f"chunk {data['chunk_shape']} is not one chunk covering shape {shape}")
    filters = list(data["filters"])
    if len(filters) != 1 or filters[0][0] != H.FILTER_DEFLATE or tuple(filters[0][2]) != (DEFLATE_LEVEL,):
        fail(f"filter pipeline must be deflate({DEFLATE_LEVEL}) only, got {filters}")
    a = data["attributes"]
    if (a.get("unit"), a.get("conversion"), a.get("offset"), a.get("resolution")) != ("n.a.", 1.0, 0.0, -1.0):
        fail(f"data unit/conversion/offset/resolution changed: {a}")
    chunks = f.chunks(int(data["chunk_btree"]), len(shape))
    if len(chunks) != 1:
        fail(f"expected exactly one chunk, found {len(chunks)}")
    chunk = chunks[0]
    if any(chunk["offsets"]) or chunk["filter_mask"] != 0 or chunk["stored_bytes"] <= 0:
        fail(f"bad chunk record {chunk}")
    if chunk["address"] + chunk["stored_bytes"] > f.size:
        fail("chunk extends past end of file")
    st = f.dataset(links["starting_time"])
    if st["shape"] != () or st["layout_class"] != 1 or bytes(st["datatype"])[: len(F64_TYPE)] != F64_TYPE:
        fail("starting_time is not a contiguous scalar float64")
    if st["attributes"].get("rate") != RATE or st["attributes"].get("unit") != "seconds":
        fail(f"starting_time rate/unit changed: {st['attributes']}")
    (t0,) = struct.unpack("<d", f.read(int(st["contiguous_address"]), 8))
    if not (math.isfinite(t0) and t0 >= 0.0):
        fail(f"starting_time {t0}")
    return {"rows": int(rows), "n_fibers": int(fibers), "chunk_address": int(chunk["address"]),
            "chunk_stored_bytes": int(chunk["stored_bytes"]), "starting_time": t0}


def session_dir(download_dir: Path, pin: dict) -> Path:
    return download_dir / "sessions" / pin["asset_id"]


def chunk_path(download_dir: Path, pin: dict) -> Path:
    return session_dir(download_dir, pin) / f"chunk_{pin['chunk_address']}_{pin['chunk_stored_bytes']}.bin"


def session_layout(download_dir: Path, pin: dict) -> tuple[dict, set[int]]:
    store = H.BlockStore(session_dir(download_dir, pin) / "meta", pin["size_bytes"], BLOCK_SIZE)
    layout = read_layout(H.H5File(store, pin["size_bytes"]))
    return layout, set(store.used)


def check_pins(layout: dict, pin: dict) -> None:
    for key in ("rows", "n_fibers", "chunk_address", "chunk_stored_bytes"):
        if layout[key] != pin[key]:
            fail(f"{pin['asset_id']}: {key}={layout[key]} != pinned {pin[key]}")


def range_line(pin: dict, start: int, end: int, output: Path) -> str:
    return f"{pin['content_url']} {start} {end} {output} {pin['size_bytes']} {pin['dandi_etag']}"


def meta_plan(download_dir: Path, recipe_dir: Path) -> int:
    pins = read_pins(recipe_dir)
    missing: list[str] = []
    data_lines: list[str] = []
    for pin in pins:
        meta = session_dir(download_dir, pin) / "meta"
        store = H.BlockStore(meta, pin["size_bytes"], BLOCK_SIZE)
        absent = [b for b in pin["meta_blocks"] if not store.block_path(b).is_file()]
        if not absent:
            try:
                layout, _ = session_layout(download_dir, pin)
            except H.MissingBlock as exc:
                absent = [exc.index]
            else:
                check_pins(layout, pin)
                start = pin["chunk_address"]
                data_lines.append(range_line(pin, start, start + pin["chunk_stored_bytes"] - 1,
                                             chunk_path(download_dir, pin)))
        for b in absent:
            a, e = store.block_span(b)
            missing.append(range_line(pin, a, e - 1, store.block_path(b)))
    (download_dir / "block_list.txt").write_text("".join(x + "\n" for x in missing), encoding="utf-8")
    if missing:
        print(f"meta-plan missing_blocks={len(missing)}")
        return 3
    (download_dir / "data_list.txt").write_text("".join(x + "\n" for x in data_lines), encoding="utf-8")
    print(f"meta-plan ok sessions={len(pins)} chunk_bytes={sum(p['chunk_stored_bytes'] for p in pins)}")
    return 0


# --------------------------------------------------------------- decode/policy
def decode_session(download_dir: Path, pin: dict) -> tuple[dict, bytes, list[bytes]]:
    layout, _ = session_layout(download_dir, pin)
    check_pins(layout, pin)
    payload = chunk_path(download_dir, pin).read_bytes()
    if len(payload) != pin["chunk_stored_bytes"]:
        fail(f"{pin['asset_id']}: cached chunk has {len(payload)} bytes")
    raw = H.inflate_exact(payload, pin["rows"] * pin["n_fibers"] * 8)
    # Fixed-width 8-byte slicing of the raw little-endian words; no value is reinterpreted, so
    # the column bytes are the stored bytes on any host byte order.
    values = array.array("d")
    values.frombytes(raw)
    traces = [values[k:: pin["n_fibers"]].tobytes() for k in range(pin["n_fibers"])]
    return layout, payload, traces


def trace_stats(data: bytes) -> dict:
    """Value policy for one fiber trace (stored little-endian float64 bytes)."""
    n = len(data) // 8
    words = array.array("Q")
    words.frombytes(data)
    if sys.byteorder != "little":
        words.byteswap()
    values = array.array("d")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    nan_count = leading = trailing = 0
    finite: list[float] = []
    f32_exact = 0
    pack = struct.Struct("<f")
    for i in range(n):
        w = words[i]
        if (w >> 52) & 0x7FF == 0x7FF:
            if w not in QUIET_NANS:
                fail(f"non-finite value {w:#018x} at row {i} (only quiet NaN bins are allowed)")
            nan_count += 1
            continue
        v = values[i]
        if abs(v) > VALUE_LIMIT:
            fail(f"value {v!r} at row {i} outside +-{VALUE_LIMIT}")
        finite.append(v)
        try:
            if pack.unpack(pack.pack(v))[0] == v:
                f32_exact += 1
        except OverflowError:
            pass
    while leading < n and (words[leading] >> 52) & 0x7FF == 0x7FF:
        leading += 1
    while trailing < n - leading and (words[n - 1 - trailing] >> 52) & 0x7FF == 0x7FF:
        trailing += 1
    counts = collections.Counter(finite)
    top = counts.most_common(1)[0][1] if counts else 0
    stats = {
        "value_count": n,
        "nan_count": nan_count,
        "leading_nan_run": leading,
        "trailing_nan_run": trailing,
        "interior_nan_count": nan_count - leading - trailing,
        "finite_count": len(finite),
        "finite_min": min(finite) if finite else None,
        "finite_max": max(finite) if finite else None,
        "distinct_finite_values": len(counts),
        "top_value_share": round(top / len(finite), 6) if finite else 1.0,
        "float32_exact_values": f32_exact,
    }
    reasons = []
    if len(finite) < MIN_FINITE:
        reasons.append(f"fewer than {MIN_FINITE} finite values")
    if n and nan_count / n > MAX_NAN_SHARE:
        reasons.append(f"NaN share {nan_count / n:.3f} > {MAX_NAN_SHARE}")
    if len(counts) < MIN_DISTINCT:
        reasons.append(f"fewer than {MIN_DISTINCT} distinct finite values")
    if finite and top / len(finite) > MAX_TOP_SHARE:
        reasons.append(f"top value share {top / len(finite):.3f} > {MAX_TOP_SHARE}")
    stats["quality"] = "ok" if not reasons else "degenerate: " + "; ".join(reasons)
    return stats


def sample_name(pin: dict, fiber: int) -> str:
    return f"dandi001038_{pin['session_label']}_fiber{fiber}"


def process(download_dir: Path, recipe_dir: Path, emit) -> dict:
    """Decode every pinned session; call emit(pin, fiber, data, stats) for kept traces."""
    pins = read_pins(recipe_dir)
    kept_digests: dict[str, str] = {}
    dropped: list[dict] = []
    sha_rows: list[str] = []
    kept = 0
    for pin in pins:
        layout, payload, traces = decode_session(download_dir, pin)
        sha_rows.append(f"{pin['asset_id']}\tchunk\t{hashlib.sha256(payload).hexdigest()}")
        nan_masks = []
        for fiber, data in enumerate(traces):
            stats = trace_stats(data)
            words = array.array("Q")
            words.frombytes(data)
            nan_masks.append(tuple(i for i, w in enumerate(words) if (w >> 52) & 0x7FF == 0x7FF))
            digest = hashlib.sha256(data).hexdigest()
            sha_rows.append(f"{pin['asset_id']}\tfiber{fiber}\t{digest}")
            name = sample_name(pin, fiber)
            if stats["quality"] != "ok":
                dropped.append({"sample": name, "reason": stats["quality"]})
                continue
            if digest in kept_digests:
                dropped.append({"sample": name, "reason": f"duplicate: identical bytes to {kept_digests[digest]}"})
                continue
            kept_digests[digest] = name
            emit(pin, fiber, data, {**stats, "sha256": digest, "starting_time": layout["starting_time"]})
            kept += 1
        if len(set(nan_masks)) > 1:
            print(f"note {pin['session_label']}: NaN bins differ between fibers")
    return {"sessions": len(pins), "kept": kept, "dropped": dropped, "sha_rows": sha_rows}


def inventory(download_dir: Path, recipe_dir: Path) -> None:
    totals = {"values": 0}

    def emit(pin, fiber, data, stats):
        totals["values"] += stats["value_count"]

    result = process(download_dir, recipe_dir, emit)
    (download_dir / "range_sha256.tsv").write_text("asset_id\tobject\tsha256\n" + "".join(
        r + "\n" for r in result["sha_rows"]), encoding="utf-8")
    print(f"inventory ok sessions={result['sessions']} kept_traces={result['kept']} "
          f"dropped={len(result['dropped'])} values={totals['values']}")
    for d in result["dropped"]:
        print(f"inventory dropped {d['sample']}: {d['reason']}")


def build(data_root: Path, recipe_dir: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    sample_dir.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    aggregate = hashlib.sha256()

    def emit(pin, fiber, data, stats):
        name = sample_name(pin, fiber)
        path = sample_dir / f"{name}.bin"
        path.write_bytes(data)
        aggregate.update(data)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": stats["value_count"],
            "asset_id": pin["asset_id"], "session_label": pin["session_label"], "subject": pin["subject"],
            "cohort": pin["cohort"], "fiber": fiber, "n_fibers": pin["n_fibers"], "rows": pin["rows"],
            "rate_hz": RATE, "starting_time_s": stats["starting_time"],
            "nan_count": stats["nan_count"], "leading_nan_run": stats["leading_nan_run"],
            "trailing_nan_run": stats["trailing_nan_run"], "interior_nan_count": stats["interior_nan_count"],
            "min": stats["finite_min"], "max": stats["finite_max"],
            "distinct_finite_values": stats["distinct_finite_values"], "top_value_share": stats["top_value_share"],
            "float32_exact_values": stats["float32_exact_values"], "sha256": stats["sha256"],
        })

    result = process(download_dir, recipe_dir, emit)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sessions": result["sessions"],
        "samples": len(rows), "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows), "nan_values": sum(r["nan_count"] for r in rows),
        "aggregate_sha256": aggregate.hexdigest(), "dropped": result["dropped"],
        "per_cohort_samples": dict(collections.Counter(r["cohort"] for r in rows)),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (download_dir / "range_sha256.tsv").write_text("asset_id\tobject\tsha256\n" + "".join(
        r + "\n" for r in result["sha_rows"]), encoding="utf-8")
    print(f"build ok samples={stats['samples']} values={stats['values']} bytes={stats['bytes']} "
          f"nan={stats['nan_values']} dropped={len(result['dropped'])} aggregate_sha256={stats['aggregate_sha256']}")


def pin_rows(download_dir: Path, chosen: list[dict]) -> list[list[str]]:
    """Maintenance: produce sessions.tsv rows from a completed metadata cache."""
    out = []
    for order, asset in enumerate(chosen, 1):
        digest = asset["metadata"]["digest"]
        pin = {"asset_id": asset["asset_id"], "size_bytes": asset["size"]}
        layout, used = session_layout(download_dir, pin)
        out.append([str(order), asset["cohort"], asset["subject"], asset["asset_id"], asset["path"],
                    Path(asset["path"]).stem, asset["blob"], str(asset["size"]), digest["dandi:dandi-etag"],
                    digest["dandi:sha2-256"], s3_url(asset), str(layout["rows"]), str(layout["n_fibers"]),
                    str(layout["chunk_address"]), str(layout["chunk_stored_bytes"]),
                    ",".join(str(b) for b in sorted(used))])
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["select", "check-metadata", "meta-plan", "inventory", "build", "pin"])
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--recipe-dir", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--data-root", type=Path)
    args = parser.parse_args()
    if args.command == "select":
        assets = load_listing(args.download_dir)
        for a in select(assets, load_census(args.recipe_dir, assets)):
            print(a["cohort"], a["subject"], a["asset_id"], a["path"], a["size"], sep="\t")
        return 0
    if args.command == "pin":
        print("\t".join(PIN_FIELDS))
        assets = load_listing(args.download_dir)
        for row in pin_rows(args.download_dir, select(assets, load_census(args.recipe_dir, assets))):
            print("\t".join(row))
        return 0
    if args.command == "check-metadata":
        check_metadata(args.download_dir, args.recipe_dir)
        return 0
    if args.command == "meta-plan":
        return meta_plan(args.download_dir, args.recipe_dir)
    if args.command == "inventory":
        inventory(args.download_dir, args.recipe_dir)
        return 0
    build(args.data_root, args.recipe_dir)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
