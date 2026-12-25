#!/usr/bin/env python3
"""Plan, inventory and build the DANDI:000168 loose-seal cell-attached voltage samples.

Source: DANDI:000168 (draft version; never published, unchanged since
2023-06-20), one NWB file per cell. One sample = the complete stored
/acquisition/loose seal recording for movie <M>/data array (CurrentClampSeries,
volts, 50 kHz) of one pinned recording; recordings.tsv pins 13 recordings from
13 distinct animals (selection rule in README.md / probe_selection.py).

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate the live dandiset / version JSON and the asset
                  listing (with per-asset metadata) against recordings.tsv:
                  license, access, and each pinned asset's id, path, blob,
                  size, sha2-256, etag and S3 contentUrl (drift is fatal)
  meta-plan       walk the HDF5 metadata of every pinned file over locally
                  cached blocks; exit 3 with block_list.txt listing the blocks
                  still needed, or exit 0 after checking every structural pin
                  and writing data_list.txt (the exact byte span of every
                  pinned contiguous data array, split into 20,000,000-byte
                  transfer pieces)
                  --discover prints the walked layout instead of enforcing the
                  rows / data-address pins (author-time pinning only)
  inventory       assemble every recording from its transfer pieces, apply the
                  value policy, record SHA-256s, reject duplicates
  build           emit one float64 sample per recording (stored bytes) + index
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

DATASET_ID = "dandi_000168_gcamp8_loose_seal_cell_attached_voltage_f64"
SERIES_ID = "loose_seal_cell_attached_voltage_f64"
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
DANDISET = "000168"
VERSION = "draft"
NAME = ("Simultaneous loose seal cell-attached recordings  and two-photon imaging of GCaMP8 "
        "expressing mouse V1 neurons with drifting gratings visual stimuli")
LICENSE = ["spdx:CC-BY-4.0"]
SPECIES = "Mus musculus - House mouse"
EXIT_NEED_BLOCKS = 3
BLOCK_SIZE = 8192
N_RECORDINGS = 13
GROUPS = ("jGCaMP8s", "jGCaMP8m", "jGCaMP8f", "jGCaMP7f", "XCaMPgf")
PATH_RE = re.compile(r"(jGCaMP8s|jGCaMP8m|jGCaMP8f|jGCaMP7f|XCaMPgf)/\1_ANM(\d{6})_cell(\d{2})\.nwb")
SERIES_FMT = "loose seal recording for movie {movie}"
SERIES_RE = re.compile(r"loose seal recording for movie (\d+)")

# Layout pins checked on every recording (all 13 walked at author time).
NEURODATA_TYPE = "CurrentClampSeries"
PIECE_BYTES = 20_000_000   # transfer granularity of the range fetches (not a sample boundary)
RATE_HZ = 50000.0
GAIN = 0.02
DATA_UNIT = "volts"
DATA_CONVERSION = 1.0

# Value policy (fatal in inventory, build and verify alike). Author-time probe
# (2026-12-25): the first 50,000 values of 140 CurrentClampSeries recordings over
# all 5 groups: all finite, -0.0067 .. +0.0094 V, 14-1,503 distinct levels per
# window, every nearest level gap 3.28896e-5 V, 0 float32-exact values, top
# value share <= 0.29.
STEP_RANGE = (3.28890e-5, 3.28902e-5)   # fitted affine lattice step (V)
MAX_LATTICE_DEV = 0.01                  # max |code - round(code)| of any level, in steps
V_ABS_MAX = 1.0                         # plausibility bound (V); probed |v| <= 0.0095
MIN_ROWS = 7_000_000                    # complete movie-length recordings (probed 7.9M-9.7M)
MIN_DISTINCT = 12                       # degenerate-sample guard
MAX_TOP_SHARE = 0.50                    # fill guard: one value must not dominate a recording
MAX_F32_SHARE = 0.01                    # width-honesty guard (probed 0)
EXP_MASK = 0x7FF0000000000000


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


# --------------------------------------------------------------------- pins
def blob_url(blob_id: str) -> str:
    return f"{S3_PREFIX}{blob_id[:3]}/{blob_id[3:6]}/{blob_id}"


INT_FIELDS = ("order", "movie", "size_bytes", "rows", "data_address")


def load_recordings(recipe_dir: Path) -> list[dict[str, object]]:
    with (recipe_dir / "recordings.tsv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    recs = []
    for row in rows:
        rec: dict[str, object] = dict(row)
        for key in INT_FIELDS:
            rec[key] = int(row[key])
        rec["url"] = blob_url(str(row["blob_id"]))
        recs.append(rec)
    if len(recs) != N_RECORDINGS:
        fail(f"recordings.tsv has {len(recs)} rows, expected {N_RECORDINGS}")
    if [r["order"] for r in recs] != list(range(1, len(recs) + 1)):
        fail("recordings.tsv order column must be 1..n")
    for key in ("asset_id", "label", "animal", "blob_id"):
        if len({r[key] for r in recs}) != len(recs):
            fail(f"recordings.tsv has duplicate {key} values (one recording per animal)")
    for r in recs:
        match = PATH_RE.fullmatch(str(r["path"]))
        if not match or match.group(1) != r["group"] or match.group(2) != r["animal"] \
                or match.group(3) != r["cell"]:
            fail(f"bad path/group/animal/cell {r['path']} {r['group']} {r['animal']} {r['cell']}")
        if r["series"] != SERIES_FMT.format(movie=r["movie"]):
            fail(f"{r['label']}: series {r['series']!r} does not match movie {r['movie']}")
        if r["label"] != f"{r['group']}_ANM{r['animal']}_cell{r['cell']}_movie{r['movie']}":
            fail(f"bad label {r['label']}")
        if r["subject"] != r["animal"]:
            fail(f"{r['label']}: subject {r['subject']} != animal {r['animal']}")
        if r["rows"] < MIN_ROWS:
            fail(f"{r['label']}: rows {r['rows']} below {MIN_ROWS}")
        if not 0 < r["data_address"] < r["data_address"] + 8 * r["rows"] <= r["size_bytes"]:
            fail(f"{r['label']}: data span outside the file")
    return recs


def rec_dir(download_dir: Path, rec: dict[str, object]) -> Path:
    return download_dir / "recordings" / str(rec["label"])


def piece_path(download_dir: Path, rec: dict[str, object], k: int) -> Path:
    return rec_dir(download_dir, rec) / f"data_piece_{k:02d}.bin"


def piece_spans(rec: dict[str, object]) -> list[tuple[int, int, int]]:
    """(k, first_byte, byte_count) of the transfer pieces covering the pinned data span."""
    start, size = int(rec["data_address"]), 8 * int(rec["rows"])
    return [(k, start + offset, min(PIECE_BYTES, size - offset))
            for k, offset in enumerate(range(0, size, PIECE_BYTES))]


def assemble(download_dir: Path, rec: dict[str, object]) -> bytes:
    parts = []
    for k, _start, size in piece_spans(rec):
        path = piece_path(download_dir, rec, k)
        data = path.read_bytes() if path.is_file() else b""
        if len(data) != size:
            fail(f"{path} has {len(data)} bytes, expected {size}")
        parts.append(data)
    raw = b"".join(parts)
    if len(raw) != 8 * int(rec["rows"]):
        fail(f"{rec['label']}: assembled {len(raw)} bytes != 8 x {rec['rows']}")
    return raw


# ------------------------------------------------------------ check-metadata
def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    meta = download_dir / "metadata"
    recs = load_recordings(recipe_dir)
    version = json.loads((meta / "version.json").read_text(encoding="utf-8"))
    if version.get("identifier") != f"DANDI:{DANDISET}" or version.get("version") != VERSION:
        fail(f"unexpected dandiset identity {version.get('identifier')} {version.get('version')}")
    if version.get("name") != NAME:
        fail(f"unexpected dandiset name {version.get('name')!r}")
    if version.get("license") != LICENSE:
        fail(f"unexpected license {version.get('license')}")
    statuses = [item.get("status") for item in version.get("access", [])]
    if statuses != ["dandi:OpenAccess"]:
        fail(f"unexpected access {statuses}")
    dandiset = json.loads((meta / "dandiset.json").read_text(encoding="utf-8"))
    draft = dandiset.get("draft_version") or {}
    if dandiset.get("embargo_status") != "OPEN":
        fail(f"embargo_status {dandiset.get('embargo_status')!r}")
    # Informational only: the draft may get unrelated edits; every used asset is
    # pinned by content (blob id, size, sha2-256, etag) below, which is fatal.
    print(f"dandiset draft modified={draft.get('modified')} status={draft.get('status')} "
          f"assets={draft.get('asset_count')} size={draft.get('size')} "
          f"published={dandiset.get('most_recent_published_version')}")
    listing = json.loads((meta / "assets.json").read_text(encoding="utf-8"))
    results = listing.get("results", [])
    if listing.get("next") or listing.get("count") != len(results):
        fail(f"asset listing is paginated or truncated ({len(results)} of {listing.get('count')})")
    by_id = {r["asset_id"]: r for r in results}
    for rec in recs:
        listed = by_id.get(str(rec["asset_id"]))
        if listed is None:
            fail(f"pinned asset {rec['asset_id']} ({rec['path']}) is no longer listed")
        if listed["path"] != rec["path"] or listed["size"] != rec["size_bytes"] or listed["blob"] != rec["blob_id"]:
            fail(f"asset listing entry for {rec['asset_id']} differs from recordings.tsv")
        asset = listed.get("metadata") or {}
        participant = (asset.get("wasAttributedTo") or [{}])[0]
        checks = {
            "identifier": (asset.get("identifier"), rec["asset_id"]),
            "path": (asset.get("path"), rec["path"]),
            "contentSize": (asset.get("contentSize"), rec["size_bytes"]),
            "dandi-etag": (asset.get("digest", {}).get("dandi:dandi-etag"), rec["dandi_etag"]),
            "sha2-256": (asset.get("digest", {}).get("dandi:sha2-256"), rec["sha256"]),
            "encodingFormat": (asset.get("encodingFormat"), "application/x-nwb"),
            "subject": (participant.get("identifier"), rec["subject"]),
            "species": ((participant.get("species") or {}).get("name"), SPECIES),
        }
        for name, (seen, want) in checks.items():
            if seen != want:
                fail(f"asset {rec['asset_id']} {name}: {seen!r} != pinned {want!r}")
        if rec["url"] not in asset.get("contentUrl", []):
            fail(f"asset {rec['asset_id']} contentUrl does not list {rec['url']}")
        if [a.get("status") for a in asset.get("access", [])] != ["dandi:OpenAccess"]:
            fail(f"asset {rec['asset_id']} is not OpenAccess")
    print(f"metadata ok: DANDI:{DANDISET}/{VERSION} {LICENSE[0]} OpenAccess, {len(results)} assets listed, "
          f"{len(recs)} pinned recordings' assets match id/path/blob/size/sha2-256/etag")


# ----------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    """Exact datatype message match; HDF5 may zero-pad the message to 8 bytes."""
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def scalar_f64(f: H.H5File, header: int) -> tuple[float, dict[str, object]]:
    """Value and attributes of a scalar H5T_IEEE_F64LE dataset (contiguous or compact)."""
    info = f.dataset(header)
    if tuple(info["shape"]) != () or not same_type(info["datatype"], H.H5T_IEEE_F64LE) or info["filters"]:
        raise ValueError("expected an unfiltered scalar float64 dataset")
    if info["layout_class"] == 1:
        if int(info["contiguous_size"]) != 8:
            raise ValueError("scalar float64 dataset is not 8 bytes")
        raw = f.read(int(info["contiguous_address"]), 8)
    elif info["layout_class"] == 0:
        raw = bytes(info["compact_data"])[:8]
        if len(raw) != 8:
            raise ValueError("compact scalar float64 dataset is short")
    else:
        raise ValueError("chunked scalar dataset is out of scope")
    return H.struct.unpack("<d", raw)[0], info["attributes"]


def read_layout(f: H.H5File, series: str, movie: int) -> dict[str, object]:
    """Resolve and validate /acquisition/<series> of one cell file; return rows and data address.

    Also re-checks the per-file selection rule: no 'loose seal recording for
    movie m' with m < movie is a CurrentClampSeries.
    """
    acq = f.group_links(f.resolve("/acquisition"))
    if acq.get(series) is None:
        raise ValueError(f"/acquisition lacks {series!r}; have {sorted(acq)}")
    for name, target in sorted(acq.items()):
        match = SERIES_RE.fullmatch(name)
        if match and int(match.group(1)) < movie:
            if target is None:
                raise ValueError(f"{name!r} is a soft link")
            earlier = f.attributes(f.messages(target)).get("neurodata_type")
            if earlier == NEURODATA_TYPE:
                raise ValueError(f"earlier {name!r} is already a {NEURODATA_TYPE} (selection rule)")
    group = acq[series]
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != NEURODATA_TYPE or attrs.get("namespace") != "core":
        raise ValueError(f"{series} neurodata_type {attrs.get('neurodata_type')!r} "
                         f"namespace {attrs.get('namespace')!r}")
    links = f.group_links(group)
    for member in ("data", "starting_time", "gain"):
        if links.get(member) is None:
            raise ValueError(f"{series}/{member} missing or a soft link; have {sorted(links)}")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"{series}/data shape {shape} is not 1-D")
    rows = int(shape[0])
    if not same_type(data["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 1 or data["filters"]:
        raise ValueError(f"{series}/data is not contiguous-unfiltered (layout {data['layout_class']}, "
                         f"filters {data['filters']})")
    address = int(data["contiguous_address"])
    if int(data["contiguous_size"]) != 8 * rows:
        raise ValueError(f"data contiguous size {data['contiguous_size']} != 8 x {rows}")
    if not 0 < address < address + 8 * rows <= f.size:
        raise ValueError("data span runs past the end of the file")
    da = data["attributes"]
    if da.get("unit") != DATA_UNIT or da.get("conversion") != DATA_CONVERSION:
        raise ValueError(f"data unit {da.get('unit')!r} conversion {da.get('conversion')!r}")
    resolution = da.get("resolution")
    if not (isinstance(resolution, float) and (math.isnan(resolution) or resolution == -1.0)):
        raise ValueError(f"data resolution {resolution!r}")
    start, st_attrs = scalar_f64(f, links["starting_time"])
    if st_attrs.get("rate") != RATE_HZ or st_attrs.get("unit") != "seconds" or not math.isfinite(start):
        raise ValueError(f"starting_time {start!r} rate {st_attrs.get('rate')!r} unit {st_attrs.get('unit')!r}")
    gain, _ = scalar_f64(f, links["gain"])
    if gain != GAIN:
        raise ValueError(f"gain {gain!r} != {GAIN} (different amplifier regime)")
    return {"rows": rows, "data_address": address, "starting_time": start}


# --------------------------------------------------------------- meta-plan
def meta_plan(download_dir: Path, recipe_dir: Path, discover: bool = False) -> int:
    recs = load_recordings(recipe_dir)
    requests = []
    layouts = {}
    for rec in recs:
        store = H.BlockStore(rec_dir(download_dir, rec) / "meta", int(rec["size_bytes"]), BLOCK_SIZE)
        try:
            f = H.H5File(store, int(rec["size_bytes"]))
            layouts[rec["label"]] = read_layout(f, str(rec["series"]), int(rec["movie"]))
        except H.MissingBlock as missing:
            start, end = store.block_span(missing.index)
            requests.append((rec["url"], start, end - 1, store.block_path(missing.index),
                             rec["size_bytes"], rec["dandi_etag"]))
        except ValueError as exc:
            fail(f"recording {rec['label']}: {exc} (changed file layout; not guessing)")
    if requests:
        with (download_dir / "block_list.txt").open("w", encoding="utf-8") as handle:
            for row in requests:
                handle.write(" ".join(map(str, row)) + "\n")
        print(f"meta-plan: {len(requests)} files still need metadata blocks")
        return EXIT_NEED_BLOCKS
    (download_dir / "block_list.txt").write_text("", encoding="utf-8")
    if discover:
        for rec in recs:
            lay = layouts[rec["label"]]
            print(f"discover\t{rec['label']}\t{lay['rows']}\t{lay['data_address']}\t{lay['starting_time']!r}")
        return 0
    lines = []
    total = 0
    for rec in recs:
        lay = layouts[rec["label"]]
        if lay["rows"] != rec["rows"] or lay["data_address"] != rec["data_address"]:
            fail(f"recording {rec['label']}: walked rows={lay['rows']} address={lay['data_address']} "
                 f"!= pinned rows={rec['rows']} address={rec['data_address']}")
        for k, start, size in piece_spans(rec):
            lines.append(f"{rec['url']} {start} {start + size - 1} {piece_path(download_dir, rec, k)} "
                         f"{rec['size_bytes']} {rec['dandi_etag']}")
            total += size
    (download_dir / "data_list.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"meta-plan: {len(recs)} recordings resolved, {len(lines)} range pieces, {total} bytes")
    return 0


# ------------------------------------------------------------ value checks
def lsr_stats(raw: bytes) -> dict[str, object]:
    """Apply the value policy to one little-endian float64 recording and return its statistics."""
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
    n = len(values)
    counts = Counter(values)
    levels = sorted(counts)
    lo, hi = levels[0], levels[-1]
    if not (-V_ABS_MAX < lo and hi < V_ABS_MAX):
        raise ValueError(f"value range {lo}..{hi} V outside +-{V_ABS_MAX} V")
    distinct = len(levels)
    if distinct < MIN_DISTINCT:
        raise ValueError(f"only {distinct} distinct values")
    top_value, top_count = max(counts.items(), key=lambda item: (item[1], -item[0]))
    if top_count > MAX_TOP_SHARE * n:
        raise ValueError(f"top value {top_value} holds {top_count}/{n} samples")
    nearest = min(b - a for a, b in zip(levels, levels[1:]))
    span_steps = round((hi - lo) / nearest)
    step = (hi - lo) / span_steps
    if not STEP_RANGE[0] <= step <= STEP_RANGE[1]:
        raise ValueError(f"fitted lattice step {step:.9e} V outside {STEP_RANGE}")
    worst = 0.0
    for v in levels:
        x = (v - lo) / step
        worst = max(worst, abs(x - round(x)))
    if worst > MAX_LATTICE_DEV:
        raise ValueError(f"level off the {step:.9e} V affine lattice by {worst:.3g} steps")
    as_f32 = array.array("f", values)
    f32_exact = sum(1 for a, b in zip(values, as_f32) if a == b)
    if f32_exact > MAX_F32_SHARE * n:
        raise ValueError(f"{f32_exact}/{n} values are float32-exact (width honesty)")
    repeats = sum(1 for a, b in zip(values, values[1:]) if a == b)
    return {
        "min": lo,
        "max": hi,
        "distinct_values": distinct,
        "lattice_step_v": step,
        "lattice_span_steps": span_steps,
        "lattice_max_dev_steps": worst,
        "top_value": top_value,
        "top_count": top_count,
        "float32_exact_values": f32_exact,
        "repeated_consecutive_values": repeats,
    }


# --------------------------------------------------------------- inventory
def inventory(download_dir: Path, recipe_dir: Path) -> None:
    lines = ["label\tbytes\tsha256"]
    problems = []
    seen: dict[str, str] = {}
    total = 0
    for rec in load_recordings(recipe_dir):
        label = str(rec["label"])
        raw = assemble(download_dir, rec)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            problems.append(f"{label}: byte-identical to {seen[digest]}")
        seen[digest] = label
        try:
            stats = lsr_stats(raw)
        except ValueError as exc:
            problems.append(f"{label}: {exc}")
            print(f"inventory {label} FAILED: {exc}")
            continue
        print(f"inventory {label} rows={rec['rows']} range={stats['min']:.6f}..{stats['max']:.6f} "
              f"distinct={stats['distinct_values']} step={stats['lattice_step_v']:.9e} "
              f"dev={stats['lattice_max_dev_steps']:.2e} top_share={stats['top_count'] / rec['rows']:.4f} "
              f"f32={stats['float32_exact_values']} repeats={stats['repeated_consecutive_values'] / rec['rows']:.3f}")
        lines.append(f"{label}\t{len(raw)}\t{digest}")
        total += len(raw)
    if problems:
        fail("value policy / dedup failed for " + "; ".join(problems))
    (download_dir / "recording_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {len(lines) - 1} recordings, {total} bytes, value policy satisfied, no duplicates")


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
    for rec in load_recordings(recipe_dir):
        label = str(rec["label"])
        raw = assemble(download_dir, rec)
        try:
            stats = lsr_stats(raw)
        except ValueError as exc:
            fail(f"recording {label}: {exc}")
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            fail(f"duplicate recording {label}")
        seen.add(digest)
        name = f"{label}.bin"
        # The stored little-endian float64 bytes of the contiguous data array are the sample.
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
            "shape": [int(rec["rows"])],
            "axes": ["time_50khz"],
            "unit": "V",
            "label": label,
            "sensor_group": rec["group"],
            "animal": rec["animal"],
            "cell": rec["cell"],
            "movie": rec["movie"],
            "dandiset": DANDISET,
            "dandiset_version": VERSION,
            "asset_id": rec["asset_id"],
            "source_series": f"/acquisition/{rec['series']}/data",
            "order": rec["order"],
            **stats,
        })
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "samples_by_group": dict(Counter(r["sensor_group"] for r in rows)),
        "animals": len({r["animal"] for r in rows}),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "distinct_values_min": min(r["distinct_values"] for r in rows),
        "distinct_values_max": max(r["distinct_values"] for r in rows),
        "lattice_step_min": min(r["lattice_step_v"] for r in rows),
        "lattice_step_max": max(r["lattice_step_v"] for r in rows),
        "lattice_max_dev_steps": max(r["lattice_max_dev_steps"] for r in rows),
        "top_share_max": max(round(r["top_count"] / r["value_count"], 6) for r in rows),
        "float32_exact_share_max": max(round(r["float32_exact_values"] / r["value_count"], 6) for r in rows),
        "repeat_share_min": min(round(r["repeated_consecutive_values"] / r["value_count"], 6) for r in rows),
        "repeat_share_max": max(round(r["repeated_consecutive_values"] / r["value_count"], 6) for r in rows),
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
    parser.add_argument("--discover", action="store_true")
    args = parser.parse_args()
    if args.command == "build":
        build(args.data_root, args.recipe_dir)
        return 0
    if args.command == "check-metadata":
        check_metadata(args.download_dir, args.recipe_dir)
        return 0
    if args.command == "meta-plan":
        return meta_plan(args.download_dir, args.recipe_dir, args.discover)
    inventory(args.download_dir, args.recipe_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
