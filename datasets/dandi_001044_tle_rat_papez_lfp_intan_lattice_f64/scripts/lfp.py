#!/usr/bin/env python3
"""DANDI:001044 (Zhejiang University) TLE-rat Papez-circuit LFP, R_CA1 electrode: metadata checks, HDF5 range
plan, single-chunk decode, value policy and sample build. Standard library only, no network I/O (download.sh
does every fetch with curl and calls the subcommands below).

Subcommands
  check-metadata --download-dir D --recipe-dir R   license/access of version 0.240905.0159, every pinned asset
                                                   unchanged in the live listing, selection rule reproduces
                                                   sessions.tsv
  meta-plan      --download-dir D --recipe-dir R   walk cached 64 KiB HDF5 blocks; exit 3 with block_list.txt
                                                   when blocks are missing, else exit 0 with data_list.txt
  inventory      --download-dir D --recipe-dir R   decode every R_CA1 chunk, apply the value policy, write
                                                   inventory.json and range_sha256.tsv
  build          --data-root  P --recipe-dir R     emit samples, samples.jsonl and ingest_stats.json
  pin            --download-dir D --recipe-dir R   (authoring only) select sessions from the listing, walk
                                                   their cached metadata (exit 3 + block_list.txt when blocks
                                                   are missing) and write sessions.tsv
  pin-sha        --download-dir D --recipe-dir R   (after the first download) copy chunk SHA-256s from
                                                   range_sha256.tsv into sessions.tsv

Natural record: the first ElectricalSeries segment (acquisition member '<rat>_<y>_<m>_<d>-<kind>1') of one
session NWB file, a 600 s x 12-electrode 1 kHz LFP fragment stored as an H5T_IEEE_F64LE (600000, 12) dataset
chunked (600000, 1) with deflate level 4 only. The sample is the whole column-2 chunk, i.e. the electrode whose
electrodes-table group_name is R_CA1 (right CA1): zlib-inflate the one stored chunk to exactly 4,800,000 bytes
and emit them unchanged (little-endian float64, microvolts). Every value is k * 0.195 in IEEE double for an
integer Intan ADC code k.
"""

from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001044_tle_rat_papez_lfp_intan_lattice_f64"
DANDISET = "001044"
VERSION = "0.240905.0159"
DANDISET_NAME = ("Dataset of long-term multi-site LFP activity with spontaneous chronic seizures recorded in "
                 "temporal lobe epilepsy rats.")
LICENSE = ["spdx:CC-BY-4.0"]
ASSET_COUNT = 162
SPECIES = "Rattus norvegicus - Norway rat"
BLOCK_SIZE = H.BLOCK_SIZE  # 64 KiB
SERIES_ID = "r_ca1_lfp_microvolts"
RATE_HZ = 1000.0
ROWS = 600_000  # 600 s at 1 kHz
COLS = 12
COLUMN = 2
TARGET = "R_CA1"
GROUP_NAMES = ["R_SUB", "R_DG", "R_CA1", "R_CA3", "R_AMD", "R_ANT",
               "L_SUB", "L_DG", "L_CA1", "L_CA3", "L_AMD", "L_ANT"]
FILTERS = ((1, (4,)),)  # deflate level 4, nothing else
DATA_ATTRS = {"unit": "microvolts", "conversion": 1.0, "offset": 0.0, "resolution": -1.0}
ES_LINKS = {"data", "electrodes", "starting_time"}
STEP = 0.195  # microvolts per Intan ADC code; value == k * STEP in IEEE double
PER_SUBJECT = 5
MIN_DISTINCT = 1000
MAX_F32_EXACT = 0.05
MAX_MODE_SHARE = 0.80
MIN_KEPT = 60
H5T_STD_I64LE = bytes.fromhex("10080000080000000000400000000000")
SEGMENT_RE = re.compile(r"^(?P<rat>[A-Z][0-9]+)_(?P<y>[0-9]{4})_(?P<m>[0-9]{1,2})_(?P<d>[0-9]{1,2})"
                        r"-(?P<kind>ictal|non|small)(?P<n>[0-9]+)$")
PATH_RE = re.compile(r"^sub-Rat(?P<rat>[A-Z][0-9]+)/sub-Rat(?P=rat)_ses-(?P<date>[0-9]{8})-(?P<kind>ictal|non)"
                     r"(?P<count>[0-9]*)_ecephys\.nwb$")

# Selected by the rule but holding no '<kind>1' segment (only 'small1'); found while pinning on 2026-12-25
# and excluded (not replaced). read_layout rejects them, so this list only documents and enforces the skip.
EXCLUDED = {"sub-RatC13/sub-RatC13_ses-20231219-ictal1_ecephys.nwb": "acquisition holds only 'C13_2023_12_19-small1'"}

SESSION_INT = ("order", "size_bytes", "n_segments", "data_btree", "chunk_address", "chunk_stored_bytes")
SESSION_FIELDS = ("order", "subject", "session", "asset_id", "path", "blob_id", "size_bytes", "dandi_etag",
                  "sha256", "segment", "n_segments", "data_btree", "chunk_address", "chunk_stored_bytes",
                  "chunk_sha256")


class PolicyError(Exception):
    """Fatal value-policy violation."""


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def blob_url(blob_id: str) -> str:
    """Unsigned public S3 URL of a blob; must appear in the asset's contentUrl (identity check only)."""
    return f"https://dandiarchive.s3.amazonaws.com/blobs/{blob_id[0:3]}/{blob_id[3:6]}/{blob_id}"


def download_url(asset_id: str) -> str:
    """DANDI API download endpoint; curl -L follows its 302 to the (re-signed) S3 object on every request."""
    return f"https://api.dandiarchive.org/api/assets/{asset_id}/download/"


# ----------------------------------------------------------------------------- selection and pins
def select(results: list[dict]) -> list[dict]:
    """Selection rule: per subject folder (sorted), its session files sorted by path (n files), indices
    floor(i * (n - 1) / 4 + 1/2) for i = 0..4 (duplicates removed), i.e. up to 5 evenly spaced sessions,
    minus the EXCLUDED files (no '<kind>1' segment)."""
    by_subject: dict[str, list[dict]] = collections.defaultdict(list)
    for r in results:
        m = PATH_RE.match(r.get("path", ""))
        if not m:
            raise ValueError(f"unexpected asset path {r.get('path')!r}")
        by_subject[r["path"].split("/")[0]].append(r)
    picked = []
    for subject in sorted(by_subject):
        files = sorted(by_subject[subject], key=lambda r: r["path"])
        n = len(files)
        indices = sorted({(2 * i * (n - 1) + PER_SUBJECT - 1) // (2 * (PER_SUBJECT - 1)) for i in range(PER_SUBJECT)})
        picked.extend(files[i] for i in indices if files[i]["path"] not in EXCLUDED)
    return picked


def path_parts(path: str) -> dict[str, str]:
    m = PATH_RE.match(path)
    if not m:
        raise ValueError(f"unexpected asset path {path!r}")
    return {"subject": "Rat" + m["rat"], "rat": m["rat"], "date": m["date"], "kind": m["kind"],
            "session": f"{m['date']}-{m['kind']}{m['count']}"}


def load_sessions(recipe_dir: Path) -> list[dict[str, object]]:
    with open(recipe_dir / "sessions.tsv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    out = []
    for row in rows:
        if tuple(row) != SESSION_FIELDS:
            fail(f"sessions.tsv columns {tuple(row)} != {SESSION_FIELDS}")
        item: dict[str, object] = dict(row)
        for key in SESSION_INT:
            item[key] = int(row[key])
        item["chunk_sha256"] = "" if row["chunk_sha256"] == "-" else row["chunk_sha256"]
        out.append(item)
    if [s["order"] for s in out] != list(range(1, len(out) + 1)):
        fail("sessions.tsv order column is not 1..N")
    if len({s["asset_id"] for s in out}) != len(out):
        fail("duplicate asset in sessions.tsv")
    return out


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "files" / str(session["asset_id"])


def chunk_path(download_dir: Path, session: dict[str, object]) -> Path:
    start = int(session["chunk_address"])
    end = start + int(session["chunk_stored_bytes"]) - 1
    return session_dir(download_dir, session) / f"r_ca1_chunk_{start}_{end}.bin"


def sample_name(session: dict[str, object]) -> str:
    return f"sub-{session['subject']}_ses-{session['session']}.bin"


# ----------------------------------------------------------------------- metadata
def asset_record_check(r: dict, s: dict[str, object]) -> None:
    md = r.get("metadata") or {}
    digest = md.get("digest") or {}
    found = {
        "path": r.get("path"), "size": r.get("size"), "blob": r.get("blob"),
        "dandi-etag": digest.get("dandi:dandi-etag"), "sha2-256": digest.get("dandi:sha2-256"),
        "encodingFormat": md.get("encodingFormat"),
        "access": [a.get("status") for a in md.get("access", [])],
        "s3": blob_url(str(s["blob_id"])) in (md.get("contentUrl") or []),
        "api": download_url(str(s["asset_id"])) in (md.get("contentUrl") or []),
        "participant": [p.get("identifier") for p in md.get("wasAttributedTo", [])],
        "species": [((p.get("species") or {}).get("name")) for p in md.get("wasAttributedTo", [])],
    }
    want = {
        "path": s["path"], "size": s["size_bytes"], "blob": s["blob_id"], "dandi-etag": s["dandi_etag"],
        "sha2-256": s["sha256"], "encodingFormat": "application/x-nwb", "access": ["dandi:OpenAccess"],
        "s3": True, "api": True, "participant": [s["subject"]], "species": [SPECIES],
    }
    for key in want:
        if found[key] != want[key]:
            fail(f"asset {s['path']}: {key} = {found[key]!r}, pinned {want[key]!r}")


def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    meta = download_dir / "metadata"
    version = json.loads((meta / "dandiset_version.json").read_text(encoding="utf-8"))
    checks = {
        "identifier": (version.get("identifier"), f"DANDI:{DANDISET}"),
        "version": (version.get("version"), VERSION),
        "name": (version.get("name"), DANDISET_NAME),
        "license": (version.get("license"), LICENSE),
        "access": ([a.get("status") for a in version.get("access", [])], ["dandi:OpenAccess"]),
    }
    for key, (seen, want) in checks.items():
        if seen != want:
            fail(f"dandiset version {key} = {seen!r}, expected {want!r}")
    listing = json.loads((meta / "assets_listing.json").read_text(encoding="utf-8"))
    if listing.get("next"):
        fail("asset listing is paginated; raise page_size")
    results = listing.get("results", [])
    if listing.get("count") != len(results) or len(results) != ASSET_COUNT:
        fail(f"asset listing count {listing.get('count')} / {len(results)} results != {ASSET_COUNT}")
    by_id = {r.get("asset_id"): r for r in results}
    sessions = load_sessions(recipe_dir)
    for s in sessions:
        r = by_id.get(s["asset_id"])
        if r is None:
            fail(f"pinned asset {s['asset_id']} ({s['path']}) is no longer listed")
        asset_record_check(r, s)
        parts = path_parts(str(s["path"]))
        if (parts["subject"], parts["session"]) != (s["subject"], s["session"]):
            fail(f"asset {s['path']}: subject/session pins {s['subject']}/{s['session']} do not match the path")
    picked = [r["asset_id"] for r in select(results)]
    if picked != [s["asset_id"] for s in sessions]:
        fail("the selection rule applied to the live listing no longer reproduces sessions.tsv")
    print(f"check-metadata ok: DANDI:{DANDISET} {VERSION} license {LICENSE}, {len(sessions)} pinned assets "
          f"unchanged and reproduced by the selection rule (listing count {len(results)})")


# ------------------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def contiguous_values(f: H.H5File, address: int, max_len: int = 64) -> list:
    """A small 1-D contiguous/compact dataset (strings or integers) of the electrodes table."""
    info = f.dataset(address)
    shape = tuple(info["shape"])
    if len(shape) != 1 or not 1 <= shape[0] <= max_len:
        raise ValueError(f"column shape {shape}")
    if info["layout_class"] == 1:
        data = f.read(int(info["contiguous_address"]), int(info["contiguous_size"]))
    elif info["layout_class"] == 0:
        data = bytes(info["compact_data"])
    else:
        raise ValueError("chunked electrodes column is out of scope")
    count = shape[0]
    if len(data) % count:
        raise ValueError("column size is not a multiple of its length")
    step = len(data) // count
    dtype = bytes(info["datatype"])
    return [f._decode_attribute_value(dtype, (), data[i * step:(i + 1) * step]) for i in range(count)]


def first_segment(names: list[str], parts: dict[str, str]) -> tuple[str, int]:
    """All acquisition members must be '<rat>_<y>_<m>_<d>-<kind><n>' for this file's rat and date, with kind
    the file's own kind (ictal or non) or 'small' (undocumented extra fragments present in some files), and
    the numbers of each kind exactly 1..M. The selected segment is '<file kind>1'; 'small' segments are
    never selected."""
    numbers: dict[str, list[int]] = collections.defaultdict(list)
    for name in names:
        m = SEGMENT_RE.match(name)
        if not m:
            raise ValueError(f"unexpected acquisition member {name!r}")
        date = f"{int(m['y']):04d}{int(m['m']):02d}{int(m['d']):02d}"
        if (m["rat"], date) != (parts["rat"], parts["date"]) or m["kind"] not in (parts["kind"], "small"):
            raise ValueError(f"acquisition member {name!r} does not match file rat/date/kind {parts}")
        numbers[m["kind"]].append(int(m["n"]))
    for kind, got in numbers.items():
        if sorted(got) != list(range(1, len(got) + 1)):
            raise ValueError(f"{kind} segment numbers {sorted(got)} are not 1..{len(got)}")
    if parts["kind"] not in numbers:
        raise ValueError(f"no '{parts['kind']}1' segment (members {names})")
    first = next(n for n in names if n.endswith(f"-{parts['kind']}1"))
    return first, len(names)


def read_layout(f: H.H5File, path: str) -> dict[str, object]:
    """Walk to the first ElectricalSeries segment, validate it and return the R_CA1 column chunk."""
    parts = path_parts(path)
    root = f.group_links(f.root_header)
    for need in ("acquisition", "general"):
        if need not in root:
            raise ValueError(f"root group lacks {need!r}")
    acquisition = f.group_links(f.resolve("/acquisition"))
    segment, n_segments = first_segment(sorted(acquisition), parts)
    es = f.resolve(f"/acquisition/{segment}")
    es_links = f.group_links(es)
    if set(es_links) != ES_LINKS:
        raise ValueError(f"{segment} members {sorted(es_links)} != {sorted(ES_LINKS)}")
    es_attrs = f.attributes(f.messages(es))
    if es_attrs.get("neurodata_type") != "ElectricalSeries" or es_attrs.get("namespace") != "core":
        raise ValueError(f"unexpected {segment} attributes {es_attrs}")
    info = f.dataset(es_links["data"])
    if tuple(info["shape"]) != (ROWS, COLS):
        raise ValueError(f"data shape {tuple(info['shape'])} != {(ROWS, COLS)}")
    if not same_type(info["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(info['datatype']).hex()} is not H5T_IEEE_F64LE")
    if info["layout_class"] != 2:
        raise ValueError("data is not chunked")
    if tuple(info["chunk_shape"]) != (ROWS, 1) or int(info["element_size"]) != 8:
        raise ValueError(f"chunk shape {info['chunk_shape']} element {info['element_size']}")
    filters = tuple((fid, tuple(values)) for fid, _flags, values in info["filters"])
    if filters != FILTERS:
        raise ValueError(f"filter pipeline {info['filters']} != deflate(4) only")
    attrs = info["attributes"]
    for key, want in DATA_ATTRS.items():
        if attrs.get(key) != want:
            raise ValueError(f"data attribute {key} = {attrs.get(key)!r}, expected {want!r}")
    st = f.dataset(es_links["starting_time"])
    if st["shape"] != () or not same_type(st["datatype"], H.H5T_IEEE_F64LE) or st["layout_class"] != 1:
        raise ValueError("starting_time is not a contiguous scalar float64")
    if st["attributes"].get("rate") != RATE_HZ or st["attributes"].get("unit") != "seconds":
        raise ValueError(f"starting_time attributes {st['attributes']}")
    starting_time = struct.unpack("<d", f.read(int(st["contiguous_address"]), 8))[0]
    if not math.isfinite(starting_time):
        raise ValueError("non-finite starting_time")
    region_info = f.dataset(es_links["electrodes"])
    if not same_type(region_info["datatype"], H5T_STD_I64LE):
        raise ValueError("electrodes region is not int64")
    region = contiguous_values(f, es_links["electrodes"])
    if region != list(range(COLS)):
        raise ValueError(f"electrodes region {region} != 0..{COLS - 1}")
    table = f.resolve("/general/extracellular_ephys/electrodes")
    columns = f.group_links(table)
    group_names = contiguous_values(f, columns["group_name"])
    labels = contiguous_values(f, columns["label"])
    ids = contiguous_values(f, columns["id"])
    if group_names != GROUP_NAMES:
        raise ValueError(f"electrodes group_name {group_names} != {GROUP_NAMES}")
    if ids != list(range(COLS)) or len(labels) != COLS:
        raise ValueError(f"electrodes id {ids} / {len(labels)} labels")
    if labels[COLUMN] != f"{TARGET}-electrode{COLUMN + 1}":
        raise ValueError(f"electrode label {labels[COLUMN]!r} at column {COLUMN}")
    group = f.attributes(f.messages(f.resolve(f"/general/extracellular_ephys/{TARGET}")))
    if group.get("neurodata_type") != "ElectrodeGroup" or group.get("location") != TARGET:
        raise ValueError(f"electrode group {TARGET} attributes {group}")
    chunks = f.chunks(int(info["chunk_btree"]), 2)
    expected = {(0, c, 0) for c in range(COLS)}
    offsets = [tuple(c["offsets"]) for c in chunks]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"incomplete chunk grid: {sorted(offsets)}")
    if any(int(c["filter_mask"]) != 0 or int(c["stored_bytes"]) <= 0 for c in chunks):
        raise ValueError("chunk with a nonzero filter mask or zero stored bytes")
    spans = sorted((int(c["address"]), int(c["address"]) + int(c["stored_bytes"])) for c in chunks)
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])) or spans[-1][1] > f.size:
        raise ValueError("overlapping or out-of-file chunks")
    target = next(c for c in chunks if tuple(c["offsets"]) == (0, COLUMN, 0))
    return {
        "segment": segment, "n_segments": n_segments, "data_btree": int(info["chunk_btree"]),
        "chunk_address": int(target["address"]), "chunk_stored_bytes": int(target["stored_bytes"]),
        "starting_time": starting_time, "label": labels[COLUMN],
    }


def open_session(download_dir: Path, session: dict[str, object]) -> H.H5File:
    store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
    return H.H5File(store, int(session["size_bytes"]))


def check_layout(layout: dict[str, object], session: dict[str, object]) -> None:
    for key in ("segment", "n_segments", "data_btree", "chunk_address", "chunk_stored_bytes"):
        if layout[key] != session[key]:
            raise ValueError(f"{session['path']}: {key} = {layout[key]!r}, pinned {session[key]!r}")


def missing_line(download_dir: Path, s: dict[str, object], index: int) -> str:
    start = index * BLOCK_SIZE
    end = min(int(s["size_bytes"]), start + BLOCK_SIZE) - 1
    out = session_dir(download_dir, s) / "meta" / f"blk_{index:06d}.bin"
    return f"{download_url(str(s['asset_id']))} {start} {end} {out} {s['size_bytes']} {s['dandi_etag']}"


def meta_plan(download_dir: Path, recipe_dir: Path) -> int:
    sessions = load_sessions(recipe_dir)
    missing, data = [], []
    for s in sessions:
        try:
            layout = read_layout(open_session(download_dir, s), str(s["path"]))
        except H.MissingBlock as exc:
            missing.append(missing_line(download_dir, s, exc.index))
            continue
        except ValueError as exc:
            fail(f"{s['path']}: {exc}")
        try:
            check_layout(layout, s)
        except ValueError as exc:
            fail(str(exc))
        end = int(s["chunk_address"]) + int(s["chunk_stored_bytes"]) - 1
        data.append(f"{download_url(str(s['asset_id']))} {s['chunk_address']} {end} {chunk_path(download_dir, s)} "
                    f"{s['size_bytes']} {s['dandi_etag']}")
    (download_dir / "block_list.txt").write_text("".join(line + "\n" for line in missing))
    if missing:
        return 3
    (download_dir / "data_list.txt").write_text("".join(line + "\n" for line in data))
    print(f"meta-plan ok: {len(data)} sessions resolved, R_CA1 chunks "
          f"{sum(int(s['chunk_stored_bytes']) for s in sessions)} bytes")
    return 0


# -------------------------------------------------------------------------- decode
def decode_session(download_dir: Path, session: dict[str, object]) -> tuple[array.array, str]:
    """Return (600000 float64 values of the R_CA1 column, sha256 of the stored chunk)."""
    stored = chunk_path(download_dir, session).read_bytes()
    if len(stored) != int(session["chunk_stored_bytes"]):
        raise ValueError(f"{session['path']}: chunk has {len(stored)} bytes")
    sha = hashlib.sha256(stored).hexdigest()
    if session["chunk_sha256"] and session["chunk_sha256"] != sha:
        raise ValueError(f"{session['path']}: chunk sha256 {sha} != pinned {session['chunk_sha256']}")
    raw = H.inflate_exact(stored, ROWS * 8)
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != ROWS:
        raise ValueError(f"{session['path']}: decoded {len(values)} values")
    return values, sha


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def column_stats(column: array.array) -> dict[str, object]:
    counts = collections.Counter(column)
    n = len(column)
    nonfinite = sum(c for x, c in counts.items() if not math.isfinite(x))
    if nonfinite:
        raise PolicyError(f"{nonfinite} non-finite values")
    off = 0
    codes = []
    for x in counts:
        k = round(x / STEP)
        if k * STEP != x:
            off += counts[x]
        else:
            codes.append(k)
    mode = max(counts.values())
    return {
        "values": n,
        "distinct_values": len(counts),
        "f32_exact_fraction": round(sum(c for x, c in counts.items() if f32(x) == x) / n, 6),
        "mode_share": round(mode / n, 6),
        "off_lattice_values": off,
        "code_min": min(codes) if codes else None,
        "code_max": max(codes) if codes else None,
        "min": min(counts),
        "max": max(counts),
        "rms": round(math.sqrt(sum(x * x * c for x, c in counts.items()) / n), 6),
    }


def drop_reasons(stats: dict[str, object]) -> list[str]:
    reasons = []
    if stats["off_lattice_values"]:
        reasons.append(f"{stats['off_lattice_values']} values off the k * 0.195 lattice")
    if stats["distinct_values"] < MIN_DISTINCT:
        reasons.append(f"only {stats['distinct_values']} distinct values (< {MIN_DISTINCT})")
    if stats["f32_exact_fraction"] > MAX_F32_EXACT:
        reasons.append(f"float32-exact fraction {stats['f32_exact_fraction']} > {MAX_F32_EXACT}")
    if stats["mode_share"] > MAX_MODE_SHARE:
        reasons.append(f"most common value covers {stats['mode_share']} > {MAX_MODE_SHARE} (flat/saturated)")
    return reasons


ANCHOR_WINDOW = 24
ANCHOR_MASK = 127
ANCHOR_MIN_RANGE = 15
OVERLAP_MIN_SHARE = 0.01


def overlap_anchors(values) -> dict[bytes, int]:
    """Content-defined anchors of a sample (offset independent): integer codes k = round(v / 0.195); at every
    position i with (k[i]*2654435761 + k[i+1]*40503 + k[i+2]) & 127 == 0, the 24-code window k[i:i+24]
    (skipped when max - min < 15, i.e. flat) keyed by its blake2b digest, mapped to i (first occurrence)."""
    k = [round(x / STEP) for x in values]
    out: dict[bytes, int] = {}
    for i in range(len(k) - ANCHOR_WINDOW + 1):
        if (k[i] * 2654435761 + k[i + 1] * 40503 + k[i + 2]) & ANCHOR_MASK:
            continue
        window = k[i:i + ANCHOR_WINDOW]
        if max(window) - min(window) < ANCHOR_MIN_RANGE:
            continue
        key = hashlib.blake2b(struct.pack(f"<{ANCHOR_WINDOW}q", *window), digest_size=16).digest()
        out.setdefault(key, i)
    return out


def overlap_reason(anchors: dict[bytes, int], kept: list[tuple[str, dict[bytes, int]]]) -> str | None:
    """Drop reason when the candidate shares >= 1% of its anchors with an earlier kept sample, else None."""
    if not anchors:
        return None
    for path, other in kept:
        offsets = collections.Counter(i - other[key] for key, i in anchors.items() if key in other)
        shared = sum(offsets.values())
        if shared and shared >= OVERLAP_MIN_SHARE * len(anchors):
            dominant = offsets.most_common(1)[0][0]
            return (f"overlaps {path}: {shared} shared anchors (of {len(anchors)}), dominant offset {dominant} "
                    f"({offsets[dominant]} anchors)")
    return None


def evaluate(download_dir: Path, recipe_dir: Path):
    """Decode every pinned session and apply the policy. Returns a list of records."""
    sessions = load_sessions(recipe_dir)
    records = []
    seen: dict[str, str] = {}
    kept_anchors: list[tuple[str, dict[bytes, int]]] = []
    for s in sessions:
        values, chunk_sha = decode_session(download_dir, s)
        try:
            stats = column_stats(values)
        except PolicyError as exc:
            fail(f"{s['path']}: {exc}")
        sha = hashlib.sha256(values.tobytes()).hexdigest()
        reasons = drop_reasons(stats)
        if sha in seen:
            reasons.append(f"byte-identical to {seen[sha]}")
        anchors = None
        if not reasons:
            anchors = overlap_anchors(values)
            reason = overlap_reason(anchors, kept_anchors)
            if reason:
                reasons.append(reason)
        entry = {"session": s, "chunk_sha256": chunk_sha, "sha256": sha, **stats}
        if anchors is not None:
            entry["overlap_anchors"] = len(anchors)
        if reasons:
            entry["decision"] = "dropped: " + "; ".join(reasons)
        else:
            entry["decision"] = "kept"
            seen[sha] = str(s["path"])
            kept_anchors.append((str(s["path"]), anchors))
            entry["_values"] = values
        records.append(entry)
    kept = sum(1 for r in records if r["decision"] == "kept")
    if kept < MIN_KEPT:
        fail(f"only {kept} kept samples (< {MIN_KEPT}); the pinned scope is not realized")
    return records


def public(entry: dict[str, object]) -> dict[str, object]:
    out = {k: v for k, v in entry.items() if not k.startswith("_") and k != "session"}
    s = entry["session"]
    out.update({"subject": s["subject"], "session": s["session"], "asset_id": s["asset_id"],
                "segment": s["segment"]})
    return out


def inventory(download_dir: Path, recipe_dir: Path) -> None:
    records = evaluate(download_dir, recipe_dir)
    with open(download_dir / "range_sha256.tsv", "w", encoding="utf-8") as handle:
        handle.write("asset_id\tpath\taddress\tstored_bytes\tsha256\n")
        for r in records:
            s = r["session"]
            handle.write(f"{s['asset_id']}\t{s['path']}\t{s['chunk_address']}\t{s['chunk_stored_bytes']}\t"
                         f"{r['chunk_sha256']}\n")
    summary = [public(r) for r in records]
    (download_dir / "inventory.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    for r in records:
        s = r["session"]
        print(f"{s['subject']} {s['session']} {s['segment']}: distinct={r['distinct_values']} "
              f"f32exact={r['f32_exact_fraction']:.4f} mode={r['mode_share']:.4f} "
              f"codes=[{r['code_min']},{r['code_max']}] {r['decision']}")
    print(f"inventory ok: {sum(1 for r in records if r['decision'] == 'kept')} of {len(records)} kept")


# --------------------------------------------------------------------------- build
def build(data_root: Path, recipe_dir: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    unpinned = [s["path"] for s in load_sessions(recipe_dir) if not s["chunk_sha256"]]
    if unpinned:
        fail(f"sessions.tsv has {len(unpinned)} unpinned chunk_sha256 cells (e.g. {unpinned[0]})")
    records = evaluate(download_dir, recipe_dir)
    target = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    target.mkdir(parents=True, exist_ok=True)
    for old in target.glob("*.bin"):
        old.unlink()
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for r in records:
        if r["decision"] != "kept":
            continue
        s = r["session"]
        values = r["_values"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(s)}"
        out = array.array("d", values)
        if sys.byteorder != "little":
            out.byteswap()
        data = out.tobytes()
        (data_root / rel).write_bytes(data)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(values),
            "subject": s["subject"], "session": s["session"], "state": str(s["session"]).split("-")[1].rstrip("0123456789"),
            "segment": s["segment"], "n_segments_in_file": s["n_segments"], "asset_id": s["asset_id"],
            "source_path": s["path"], "source_column": COLUMN, "electrode": TARGET, "rate_hz": RATE_HZ,
            "duration_s": len(values) / RATE_HZ, "unit": "microvolts", "lattice_step": STEP,
            "code_min": r["code_min"], "code_max": r["code_max"], "min": r["min"], "max": r["max"],
            "distinct_values": r["distinct_values"], "f32_exact_fraction": r["f32_exact_fraction"],
            "mode_share": r["mode_share"], "sha256": r["sha256"],
        })
    rows.sort(key=lambda row: row["sample_path"])
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "rows": ROWS, "rate_hz": RATE_HZ, "column": COLUMN, "electrode": TARGET,
        "sessions": [public(r) for r in records],
        "series": {SERIES_ID: {"sample_count": len(rows),
                               "total_size_bytes": sum(row["sample_size_bytes"] for row in rows),
                               "subjects": len({row["subject"] for row in rows}),
                               "states": dict(collections.Counter(row["state"] for row in rows))}},
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    info = stats["series"][SERIES_ID]
    print(f"series {SERIES_ID}: samples={info['sample_count']} bytes={info['total_size_bytes']} "
          f"subjects={info['subjects']} states={info['states']}")
    print(f"build ok: {len(rows)} samples")


# ------------------------------------------------------------------------ authoring
def pin(download_dir: Path, recipe_dir: Path) -> int:
    listing = json.loads((download_dir / "metadata" / "assets_listing.json").read_text(encoding="utf-8"))
    sessions, missing = [], []
    for order, r in enumerate(select(listing["results"]), 1):
        digest = r["metadata"]["digest"]
        parts = path_parts(r["path"])
        s = {"order": order, "subject": parts["subject"], "session": parts["session"], "asset_id": r["asset_id"],
             "path": r["path"], "blob_id": r["blob"], "size_bytes": r["size"],
             "dandi_etag": digest["dandi:dandi-etag"], "sha256": digest["dandi:sha2-256"]}
        try:
            layout = read_layout(open_session(download_dir, s), r["path"])
        except H.MissingBlock as exc:
            missing.append(missing_line(download_dir, s, exc.index))
            continue
        s.update({k: layout[k] for k in ("segment", "n_segments", "data_btree", "chunk_address",
                                          "chunk_stored_bytes")})
        s["chunk_sha256"] = "-"
        sessions.append(s)
    (download_dir / "block_list.txt").write_text("".join(line + "\n" for line in missing))
    if missing:
        print(f"pin: {len(missing)} sessions need more metadata blocks")
        return 3
    with open(recipe_dir / "sessions.tsv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, SESSION_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(sessions)
    print(f"pinned {len(sessions)} sessions, R_CA1 chunks {sum(s['chunk_stored_bytes'] for s in sessions)} bytes")
    return 0


def pin_sha(download_dir: Path, recipe_dir: Path) -> None:
    with open(download_dir / "range_sha256.tsv", newline="", encoding="utf-8") as handle:
        got = {r["asset_id"]: r["sha256"] for r in csv.DictReader(handle, delimiter="\t")}
    path = recipe_dir / "sessions.tsv"
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    for row in rows:
        sha = got[row["asset_id"]]
        if row["chunk_sha256"] not in ("-", sha):
            fail(f"chunk of {row['path']} sha changed")
        row["chunk_sha256"] = sha
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, SESSION_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"pinned sha256 of {len(rows)} chunks")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["check-metadata", "meta-plan", "inventory", "build", "pin", "pin-sha"])
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        build(args.data_root, args.recipe_dir)
        return 0
    commands = {
        "check-metadata": lambda: check_metadata(args.download_dir, args.recipe_dir),
        "meta-plan": lambda: meta_plan(args.download_dir, args.recipe_dir),
        "inventory": lambda: inventory(args.download_dir, args.recipe_dir),
        "pin": lambda: pin(args.download_dir, args.recipe_dir),
        "pin-sha": lambda: pin_sha(args.download_dir, args.recipe_dir),
    }
    result = commands[args.command]()
    return int(result or 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
