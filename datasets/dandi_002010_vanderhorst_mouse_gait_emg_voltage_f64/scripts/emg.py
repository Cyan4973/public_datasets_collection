#!/usr/bin/env python3
"""DANDI:002010 (VanderHorst lab) mouse hindlimb EMG voltage: metadata checks, HDF5 range plan,
leading-run decode, value policy and sample build. Standard library only, no network I/O
(download.sh does every fetch with curl and calls the subcommands below).

Subcommands
  check-metadata --download-dir D --recipe-dir R   license/access + every pinned asset in the live listing
  meta-plan      --download-dir D --recipe-dir R   walk cached 64 KiB HDF5 blocks; exit 3 with block_list.txt
                                                   when blocks are missing, else exit 0 with data_list.txt
  inventory      --download-dir D --recipe-dir R   decode every leading run, apply the value policy, write
                                                   inventory.json and range_sha256.tsv
  build          --data-root  P --recipe-dir R     emit samples, samples.jsonl and ingest_stats.json
  pin            --download-dir D --recipe-dir R --subjects ...   (authoring only) write sessions.tsv/chunks.tsv
  pin-sha        --download-dir D --recipe-dir R   (authoring only) copy chunk SHA-256s from range_sha256.tsv

Decode of one stored chunk (HDF5 filter pipeline [deflate level 3, shuffle element 8], applied in that
order on write, so reversed on read): HDF5 unshuffle with element size 8 (the trailing len % 8 bytes stay
in place) -> zlib inflate to exactly chunk_rows * cols * 8 bytes -> little-endian float64, row-major
(chunk_rows, cols). The leading chunks are concatenated, clipped to RUN_ROWS rows and the column whose
electrodes-table location is TA_L (tibialis anterior, left) or GCN_L (gastrocnemius, left) is
de-interleaved into its own series. Values are emitted unchanged.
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

DATASET_ID = "dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64"
DANDISET = "002010"
DANDISET_NAME = "VanderHorst Contrasting Walking Styles"
LICENSE = ["spdx:CC-BY-4.0"]
BLOCK_SIZE = H.BLOCK_SIZE  # 64 KiB
RATE_HZ = 5000.0
RUN_ROWS = 1_250_000  # 250.0 s at 5 kHz
LSB_DEN = 32768  # value = shortest_float32_decimal(k * 10 / 32768), |k| <= 32768
SERIES = {"tibialis_anterior_left": "TA_L", "gastrocnemius_left": "GCN_L"}
LOCATIONS = {"TA_L", "GCN_L", "TA_R"}  # every cohort file: exactly these three electrodes, file-specific order
COLS = 3
CHUNK_ROWS = 416667
MIN_KEPT = {"tibialis_anterior_left": 9, "gastrocnemius_left": 9}
FILTERS = ((1, (3,)), (2, (8,)))  # (filter id, client values): deflate level 3, then shuffle element 8
DATA_ATTRS = {"unit": "volts", "conversion": 1.0, "offset": 0.0, "resolution": -1.0}
ES_LINKS = {"data", "electrodes", "starting_time"}
FLATLINE_MODE_SHARE = 0.80
FLATLINE_MIN_DISTINCT = 16

SESSION_INT = ("order", "size_bytes", "rows", "cols", "chunk_rows", "n_chunks", "data_btree",
               "lead_chunks", "lead_start", "lead_end", "lead_stored_bytes")
SESSION_FIELDS = ("order", "subject", "asset_id", "path", "blob_id", "size_bytes", "dandi_etag", "sha256",
                  "rows", "cols", "chunk_rows", "n_chunks", "data_btree", "locations", "filtering",
                  "lead_chunks", "lead_start", "lead_end", "lead_stored_bytes")
CHUNK_FIELDS = ("subject", "chunk_index", "row_offset", "address", "stored_bytes", "sha256")


class PolicyError(Exception):
    """Fatal value-policy violation."""


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def blob_url(blob_id: str) -> str:
    return f"https://dandiarchive.s3.amazonaws.com/blobs/{blob_id[0:3]}/{blob_id[3:6]}/{blob_id}"


# ----------------------------------------------------------------------------- pins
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
        item["locations"] = row["locations"].split(",")
        item["filtering"] = row["filtering"].split(",")
        out.append(item)
    if [s["order"] for s in out] != list(range(1, len(out) + 1)):
        fail("sessions.tsv order column is not 1..N")
    if len({s["subject"] for s in out}) != len(out):
        fail("duplicate subject in sessions.tsv")
    return out


def load_chunks(recipe_dir: Path) -> dict[str, list[dict[str, object]]]:
    with open(recipe_dir / "chunks.tsv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    out: dict[str, list[dict[str, object]]] = collections.defaultdict(list)
    for row in rows:
        if tuple(row) != CHUNK_FIELDS:
            fail(f"chunks.tsv columns {tuple(row)} != {CHUNK_FIELDS}")
        out[row["subject"]].append({"chunk_index": int(row["chunk_index"]), "row_offset": int(row["row_offset"]),
                                    "address": int(row["address"]), "stored_bytes": int(row["stored_bytes"]),
                                    "sha256": "" if row["sha256"] == "-" else row["sha256"]})
    return dict(out)


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "files" / f"sub-{session['subject']}"


def run_path(download_dir: Path, session: dict[str, object]) -> Path:
    return session_dir(download_dir, session) / f"lead_{session['lead_start']}_{session['lead_end']}.bin"


def series_columns(session: dict[str, object]) -> dict[str, int]:
    """Series id -> column index, from the pinned electrodes-table locations."""
    locations = list(session["locations"])
    if len(locations) != COLS or set(locations) != LOCATIONS:
        fail(f"sub-{session['subject']}: electrode locations {locations} are not a permutation of {sorted(LOCATIONS)}")
    return {series_id: locations.index(location) for series_id, location in SERIES.items()}


# ----------------------------------------------------------------------- metadata
def check_metadata(download_dir: Path, recipe_dir: Path) -> None:
    meta = download_dir / "metadata"
    version = json.loads((meta / "dandiset_version.json").read_text(encoding="utf-8"))
    checks = {
        "identifier": (version.get("identifier"), f"DANDI:{DANDISET}"),
        "version": (version.get("version"), "draft"),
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
    if listing.get("count") != len(results):
        fail(f"asset listing count {listing.get('count')} != {len(results)} results")
    by_id = {r.get("asset_id"): r for r in results}
    sessions = load_sessions(recipe_dir)
    for s in sessions:
        r = by_id.get(s["asset_id"])
        if r is None:
            fail(f"pinned asset {s['asset_id']} ({s['path']}) is no longer listed")
        md = r.get("metadata") or {}
        digest = md.get("digest") or {}
        found = {
            "path": r.get("path"), "size": r.get("size"), "blob": r.get("blob"),
            "dandi-etag": digest.get("dandi:dandi-etag"), "sha2-256": digest.get("dandi:sha2-256"),
            "encodingFormat": md.get("encodingFormat"),
            "access": [a.get("status") for a in md.get("access", [])],
            "s3": blob_url(str(s["blob_id"])) in (md.get("contentUrl") or []),
            "participant": [p.get("identifier") for p in md.get("wasAttributedTo", [])],
            "species": [((p.get("species") or {}).get("name")) for p in md.get("wasAttributedTo", [])],
        }
        want = {
            "path": s["path"], "size": s["size_bytes"], "blob": s["blob_id"], "dandi-etag": s["dandi_etag"],
            "sha2-256": s["sha256"], "encodingFormat": "application/x-nwb", "access": ["dandi:OpenAccess"],
            "s3": True, "participant": [s["subject"]], "species": ["Mus musculus - House mouse"],
        }
        for key in want:
            if found[key] != want[key]:
                fail(f"asset {s['path']}: {key} = {found[key]!r}, pinned {want[key]!r}")
    pinned = {s["asset_id"] for s in sessions}
    others = sorted(r.get("path", "?") for r in results if r.get("asset_id") not in pinned)
    print(f"check-metadata ok: license {LICENSE}, {len(sessions)} pinned assets unchanged, "
          f"{len(others)} unpinned assets ignored (listing count {len(results)})")


# ------------------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want):])


def string_column(f: H.H5File, address: int) -> list[str]:
    """A 1-D variable-length (or fixed-length) string dataset of the electrodes table."""
    info = f.dataset(address)
    shape = tuple(info["shape"])
    if len(shape) != 1 or not 1 <= shape[0] <= 16:
        raise ValueError(f"electrodes column shape {shape}")
    if info["layout_class"] == 1:
        data = f.read(int(info["contiguous_address"]), int(info["contiguous_size"]))
    elif info["layout_class"] == 0:
        data = bytes(info["compact_data"])
    else:
        raise ValueError("chunked electrodes column is out of scope")
    count = shape[0]
    if len(data) % count:
        raise ValueError("electrodes column size is not a multiple of its length")
    step = len(data) // count
    values = [f._decode_attribute_value(bytes(info["datatype"]), (), data[i * step:(i + 1) * step]) for i in range(count)]
    if not all(isinstance(v, str) for v in values):
        raise ValueError("electrodes column is not a string column")
    return [v.rstrip("\0") for v in values]


def read_layout(f: H.H5File) -> dict[str, object]:
    """Walk to /acquisition/ElectricalSeries, validate it, return its layout and leading-chunk plan."""
    root = f.group_links(f.root_header)
    for need in ("acquisition", "general", "intervals"):
        if need not in root:
            raise ValueError(f"root group lacks {need!r}")
    acquisition = f.group_links(f.resolve("/acquisition"))
    if set(acquisition) != {"ElectricalSeries"}:
        raise ValueError(f"/acquisition members {sorted(acquisition)} != ['ElectricalSeries']")
    es = f.resolve("/acquisition/ElectricalSeries")
    es_links = f.group_links(es)
    if set(es_links) != ES_LINKS:
        raise ValueError(f"ElectricalSeries members {sorted(es_links)} != {sorted(ES_LINKS)}")
    es_attrs = f.attributes(f.messages(es))
    if es_attrs.get("neurodata_type") != "ElectricalSeries" or es_attrs.get("namespace") != "core":
        raise ValueError(f"unexpected ElectricalSeries attributes {es_attrs}")
    info = f.dataset(es_links["data"])
    shape = tuple(info["shape"])
    if len(shape) != 2 or shape[1] != COLS or shape[0] < RUN_ROWS:
        raise ValueError(f"data shape {shape}")
    if not same_type(info["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"data datatype {bytes(info['datatype']).hex()} is not H5T_IEEE_F64LE")
    if info["layout_class"] != 2:
        raise ValueError("data is not chunked")
    chunk = tuple(info["chunk_shape"])
    if chunk != (CHUNK_ROWS, COLS) or int(info["element_size"]) != 8:
        raise ValueError(f"chunk shape {chunk} element {info['element_size']}")
    filters = tuple((fid, tuple(values)) for fid, _flags, values in info["filters"])
    if filters != FILTERS:
        raise ValueError(f"filter pipeline {info['filters']} != deflate(3) then shuffle(8)")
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
    electrodes = f.group_links(f.resolve("/general/extracellular_ephys/electrodes"))
    locations = string_column(f, electrodes["location"])
    filtering = string_column(f, electrodes["filtering"])
    if len(locations) != shape[1] or len(filtering) != shape[1]:
        raise ValueError(f"electrodes table has {len(locations)} rows for {shape[1]} data columns")
    rows, cols, chunk_rows = shape[0], shape[1], chunk[0]
    chunks = f.chunks(int(info["chunk_btree"]), 2)
    expected = {(start, 0, 0) for start in range(0, rows, chunk_rows)}
    offsets = [tuple(c["offsets"]) for c in chunks]
    if len(offsets) != len(set(offsets)) or set(offsets) != expected:
        raise ValueError(f"incomplete chunk grid: {len(offsets)} chunks for {len(expected)} grid cells")
    ordered = sorted(chunks, key=lambda c: c["offsets"])
    if any(int(c["filter_mask"]) != 0 or int(c["stored_bytes"]) <= 0 for c in ordered):
        raise ValueError("chunk with a nonzero filter mask or zero stored bytes")
    spans = sorted((int(c["address"]), int(c["address"]) + int(c["stored_bytes"])) for c in ordered)
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])) or spans[-1][1] > f.size:
        raise ValueError("overlapping or out-of-file chunks")
    lead_chunks = -(-RUN_ROWS // chunk_rows)
    plan = [{"chunk_index": i, "row_offset": int(c["offsets"][0]), "address": int(c["address"]),
             "stored_bytes": int(c["stored_bytes"])} for i, c in enumerate(ordered[:lead_chunks])]
    for a, b in zip(plan, plan[1:]):
        if a["address"] + a["stored_bytes"] != b["address"]:
            raise ValueError("leading chunks are not one gap-free byte run")
    return {
        "rows": rows, "cols": cols, "chunk_rows": chunk_rows, "n_chunks": len(ordered),
        "data_btree": int(info["chunk_btree"]), "locations": locations, "filtering": filtering,
        "starting_time": starting_time, "lead_chunks": lead_chunks, "lead_plan": plan,
        "lead_start": plan[0]["address"], "lead_end": plan[-1]["address"] + plan[-1]["stored_bytes"] - 1,
        "lead_stored_bytes": sum(c["stored_bytes"] for c in plan),
    }


def open_session(download_dir: Path, session: dict[str, object]) -> H.H5File:
    store = H.BlockStore(session_dir(download_dir, session) / "meta", int(session["size_bytes"]), BLOCK_SIZE)
    return H.H5File(store, int(session["size_bytes"]))


def check_layout(layout: dict[str, object], session: dict[str, object], pins: list[dict[str, object]]) -> None:
    for key in ("rows", "cols", "chunk_rows", "n_chunks", "data_btree", "locations", "filtering",
                "lead_chunks", "lead_start", "lead_end", "lead_stored_bytes"):
        if layout[key] != session[key]:
            raise ValueError(f"sub-{session['subject']}: {key} = {layout[key]!r}, pinned {session[key]!r}")
    got = [(c["chunk_index"], c["row_offset"], c["address"], c["stored_bytes"]) for c in layout["lead_plan"]]
    want = [(c["chunk_index"], c["row_offset"], c["address"], c["stored_bytes"]) for c in pins]
    if got != want:
        raise ValueError(f"sub-{session['subject']}: leading chunk plan differs from chunks.tsv")
    if layout["starting_time"] != 0.0:
        raise ValueError(f"sub-{session['subject']}: starting_time {layout['starting_time']} != 0.0")


def meta_plan(download_dir: Path, recipe_dir: Path) -> int:
    sessions = load_sessions(recipe_dir)
    chunk_pins = load_chunks(recipe_dir)
    missing, data = [], []
    for s in sessions:
        url = blob_url(str(s["blob_id"]))
        try:
            layout = read_layout(open_session(download_dir, s))
        except H.MissingBlock as exc:
            start = exc.index * BLOCK_SIZE
            end = min(int(s["size_bytes"]), start + BLOCK_SIZE) - 1
            out = session_dir(download_dir, s) / "meta" / f"blk_{exc.index:06d}.bin"
            missing.append(f"{url} {start} {end} {out} {s['size_bytes']} {s['dandi_etag']}")
            continue
        except ValueError as exc:
            fail(f"sub-{s['subject']}: {exc}")
        try:
            check_layout(layout, s, chunk_pins.get(str(s["subject"]), []))
        except ValueError as exc:
            fail(str(exc))
        data.append(f"{url} {s['lead_start']} {s['lead_end']} {run_path(download_dir, s)} {s['size_bytes']} {s['dandi_etag']}")
    (download_dir / "block_list.txt").write_text("".join(line + "\n" for line in missing))
    if missing:
        return 3
    (download_dir / "data_list.txt").write_text("".join(line + "\n" for line in data))
    print(f"meta-plan ok: {len(data)} sessions resolved, leading runs "
          f"{sum(int(s['lead_stored_bytes']) for s in sessions)} bytes")
    return 0


# -------------------------------------------------------------------------- decode
def unshuffle(buf: bytes, element: int = 8) -> bytes:
    """Inverse of the HDF5 shuffle filter: byte planes back to elements; trailing len % element bytes kept."""
    n = len(buf) // element
    out = bytearray(len(buf))
    for b in range(element):
        out[b: n * element: element] = buf[b * n:(b + 1) * n]
    out[n * element:] = buf[n * element:]
    return bytes(out)


def decode_session(download_dir: Path, session: dict[str, object], pins: list[dict[str, object]]):
    """Return (interleaved float64 array clipped to RUN_ROWS rows, per-chunk sha256 list)."""
    run = run_path(download_dir, session).read_bytes()
    if len(run) != int(session["lead_end"]) - int(session["lead_start"]) + 1:
        raise ValueError(f"sub-{session['subject']}: leading run has {len(run)} bytes")
    cols, chunk_rows = int(session["cols"]), int(session["chunk_rows"])
    values = array.array("d")
    shas = []
    for c in pins:
        lo = c["address"] - int(session["lead_start"])
        stored = run[lo: lo + c["stored_bytes"]]
        sha = hashlib.sha256(stored).hexdigest()
        if c["sha256"] and c["sha256"] != sha:
            raise ValueError(f"sub-{session['subject']} chunk {c['chunk_index']}: sha256 {sha} != pinned {c['sha256']}")
        shas.append((c, sha))
        raw = H.inflate_exact(unshuffle(stored, 8), chunk_rows * cols * 8)
        part = array.array("d")
        part.frombytes(raw)
        values.extend(part)
    if sys.byteorder != "little":
        values.byteswap()
    del values[RUN_ROWS * cols:]
    if len(values) != RUN_ROWS * cols:
        raise ValueError(f"sub-{session['subject']}: decoded {len(values)} values")
    return values, shas


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


_SHORT: dict[int, float] = {}


def lattice_value(k: int) -> float:
    """float64(shortest decimal that round-trips float32(k * 10 / 32768))."""
    hit = _SHORT.get(k)
    if hit is None:
        v32 = k * 10 / LSB_DEN  # exact dyadic, exactly representable in float32 for |k| <= 32768
        for digits in range(1, 10):
            text = "%.*g" % (digits, v32)
            if f32(float(text)) == v32:
                hit = float(text)
                break
        else:  # pragma: no cover - 9 digits always round-trip a float32
            raise AssertionError(k)
        _SHORT[k] = hit
    return hit


def column_stats(column: array.array) -> dict[str, object]:
    counts = collections.Counter(column)
    n = len(column)
    nonfinite = sum(c for x, c in counts.items() if not math.isfinite(x))
    if nonfinite:
        raise PolicyError(f"{nonfinite} non-finite values")
    off = 0
    for x, c in counts.items():
        k = round(x * 3.2768e3)
        if abs(k) > LSB_DEN or lattice_value(k) != x:
            off += c
    mode = max(counts.values())
    return {
        "values": n,
        "distinct_values": len(counts),
        "f32_exact_fraction": round(sum(c for x, c in counts.items() if f32(x) == x) / n, 6),
        "mode_share": round(mode / n, 6),
        "off_lattice_values": off,
        "min": min(counts),
        "max": max(counts),
        "rms": round(math.sqrt(sum(x * x * c for x, c in counts.items()) / n), 9),
    }


def evaluate(download_dir: Path, recipe_dir: Path):
    """Decode every pinned session and apply the policy. Returns (records, shas)."""
    sessions = load_sessions(recipe_dir)
    chunk_pins = load_chunks(recipe_dir)
    records, all_shas = [], []
    seen: dict[str, dict[str, str]] = collections.defaultdict(dict)
    for s in sessions:
        pins = chunk_pins.get(str(s["subject"]), [])
        values, shas = decode_session(download_dir, s, pins)
        all_shas.append((s, shas))
        cols = int(s["cols"])
        mapping = series_columns(s)
        columns_out = []
        for k in range(cols):
            column = values[k::cols]
            location = s["locations"][k]
            try:
                stats = column_stats(column)
            except PolicyError as exc:
                fail(f"sub-{s['subject']} column {k} ({location}): {exc}")
            entry = {"column": k, "location": location, "filtering": s["filtering"][k], **stats}
            if location == "TA_R":
                entry["decision"] = "not emitted (TA_R: Strict v2 sibling clone of TA_L, see README)"
            else:
                series_id = next(sid for sid, col in mapping.items() if col == k)
                sha = hashlib.sha256(column.tobytes()).hexdigest()
                reasons = []
                if stats["off_lattice_values"]:
                    reasons.append(f"{stats['off_lattice_values']} values off the float32-decimal 10/32768 V lattice")
                if stats["mode_share"] > FLATLINE_MODE_SHARE or stats["distinct_values"] < FLATLINE_MIN_DISTINCT:
                    reasons.append("flatline")
                if sha in seen[series_id]:
                    reasons.append(f"duplicate of sub-{seen[series_id][sha]}")
                entry.update({"series_id": series_id, "sha256": sha})
                if reasons:
                    entry["decision"] = "dropped: " + "; ".join(reasons)
                else:
                    entry["decision"] = "kept"
                    seen[series_id][sha] = str(s["subject"])
                    entry["_column"] = column
            columns_out.append(entry)
        records.append({"session": s, "columns": columns_out})
    kept = collections.Counter(c["series_id"] for r in records for c in r["columns"] if c["decision"] == "kept")
    for series_id, floor in MIN_KEPT.items():
        if kept[series_id] < floor:
            fail(f"only {kept[series_id]} kept samples for {series_id} (< {floor}); the pinned scope is not realized")
    return records, all_shas


def public(entry: dict[str, object]) -> dict[str, object]:
    return {k: v for k, v in entry.items() if not k.startswith("_")}


def inventory(download_dir: Path, recipe_dir: Path) -> None:
    records, all_shas = evaluate(download_dir, recipe_dir)
    with open(download_dir / "range_sha256.tsv", "w", encoding="utf-8") as handle:
        handle.write("subject\tkind\tchunk_index\taddress\tstored_bytes\tsha256\n")
        for s, shas in all_shas:
            run = run_path(download_dir, s)
            handle.write(f"{s['subject']}\trun\t\t{s['lead_start']}\t{run.stat().st_size}\t"
                         f"{hashlib.sha256(run.read_bytes()).hexdigest()}\n")
            for c, sha in shas:
                handle.write(f"{s['subject']}\tchunk\t{c['chunk_index']}\t{c['address']}\t{c['stored_bytes']}\t{sha}\n")
    summary = [{"subject": r["session"]["subject"], "columns": [public(c) for c in r["columns"]]} for r in records]
    (download_dir / "inventory.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    for r in records:
        print(f"sub-{r['session']['subject']}: " + "; ".join(
            f"{c['location']} f32exact={c['f32_exact_fraction']:.4f} distinct={c['distinct_values']} {c['decision']}"
            for c in r["columns"]))
    print("inventory ok")


# --------------------------------------------------------------------------- build
def build(data_root: Path, recipe_dir: Path) -> None:
    download_dir = data_root / "downloads" / DATASET_ID
    unpinned = [(s, c["chunk_index"]) for s, cs in load_chunks(recipe_dir).items() for c in cs if not c["sha256"]]
    if unpinned:
        fail(f"chunks.tsv has {len(unpinned)} unpinned chunk sha256 cells (e.g. {unpinned[0]})")
    records, _ = evaluate(download_dir, recipe_dir)
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for series_id in SERIES:
        target = samples_root / series_id
        target.mkdir(parents=True, exist_ok=True)
        for old in target.glob("*.bin"):
            old.unlink()
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for r in records:
        s = r["session"]
        for c in r["columns"]:
            if c["decision"] != "kept":
                continue
            column = c["_column"]
            rel = f"samples/{DATASET_ID}/{c['series_id']}/sub-{s['subject']}.bin"
            data = column.tobytes()
            (data_root / rel).write_bytes(data)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": c["series_id"], "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(column),
                "subject": f"sub-{s['subject']}", "asset_id": s["asset_id"], "source_path": s["path"],
                "source_column": c["column"], "electrode_location": c["location"],
                "electrode_filtering": c["filtering"], "start_row": 0, "rate_hz": RATE_HZ,
                "duration_s": len(column) / RATE_HZ, "min": c["min"], "max": c["max"],
                "distinct_values": c["distinct_values"], "f32_exact_fraction": c["f32_exact_fraction"],
                "mode_share": c["mode_share"], "sha256": c["sha256"],
            })
    rows.sort(key=lambda row: (row["series_id"], row["sample_path"]))
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "run_rows": RUN_ROWS, "rate_hz": RATE_HZ,
        "sessions": [{"subject": r["session"]["subject"], "asset_id": r["session"]["asset_id"],
                      "columns": [public(c) for c in r["columns"]]} for r in records],
        "series": {sid: {"sample_count": sum(1 for row in rows if row["series_id"] == sid),
                         "total_size_bytes": sum(row["sample_size_bytes"] for row in rows if row["series_id"] == sid)}
                   for sid in SERIES},
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    for sid, info in stats["series"].items():
        print(f"series {sid}: samples={info['sample_count']} bytes={info['total_size_bytes']}")
    print(f"build ok: {len(rows)} samples")


# ------------------------------------------------------------------------ authoring
def pin(download_dir: Path, recipe_dir: Path, subjects: list[str]) -> None:
    listing = json.loads((download_dir / "metadata" / "assets_listing.json").read_text(encoding="utf-8"))
    by_subject = {}
    for r in listing["results"]:
        sub = r["path"].split("/")[0]
        if sub.startswith("sub-") and r["path"] == f"{sub}/{sub}.nwb":
            by_subject[sub[4:]] = r
    sessions, chunk_rows_out = [], []
    for order, subject in enumerate(subjects, 1):
        r = by_subject[subject]
        digest = r["metadata"]["digest"]
        s = {"order": order, "subject": subject, "asset_id": r["asset_id"], "path": r["path"], "blob_id": r["blob"],
             "size_bytes": r["size"], "dandi_etag": digest["dandi:dandi-etag"], "sha256": digest["dandi:sha2-256"]}
        layout = read_layout(open_session(download_dir, s))
        s.update({k: layout[k] for k in ("rows", "cols", "chunk_rows", "n_chunks", "data_btree", "lead_chunks",
                                          "lead_start", "lead_end", "lead_stored_bytes")})
        s["locations"] = ",".join(layout["locations"])
        s["filtering"] = ",".join(layout["filtering"])
        sessions.append(s)
        for c in layout["lead_plan"]:
            chunk_rows_out.append({"subject": subject, **c, "sha256": "-"})  # "-" = not pinned yet
    with open(recipe_dir / "sessions.tsv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, SESSION_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(sessions)
    with open(recipe_dir / "chunks.tsv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, CHUNK_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(chunk_rows_out)
    print(f"pinned {len(sessions)} sessions, {len(chunk_rows_out)} chunks, "
          f"{sum(s['lead_stored_bytes'] for s in sessions)} leading-run bytes")


def pin_sha(download_dir: Path, recipe_dir: Path) -> None:
    with open(download_dir / "range_sha256.tsv", newline="", encoding="utf-8") as handle:
        got = {(r["subject"], r["chunk_index"]): r["sha256"] for r in csv.DictReader(handle, delimiter="\t")
               if r["kind"] == "chunk"}
    path = recipe_dir / "chunks.tsv"
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    for row in rows:
        sha = got[(row["subject"], row["chunk_index"])]
        if row["sha256"] not in ("-", sha):
            fail(f"chunk {row['subject']}/{row['chunk_index']} sha changed")
        row["sha256"] = sha
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, CHUNK_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"pinned sha256 of {len(rows)} chunks")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["check-metadata", "meta-plan", "inventory", "build", "pin", "pin-sha"])
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    parser.add_argument("--subjects", nargs="*", default=[])
    args = parser.parse_args()
    if args.command == "build":
        build(args.data_root, args.recipe_dir)
        return 0
    commands = {
        "check-metadata": lambda: check_metadata(args.download_dir, args.recipe_dir),
        "meta-plan": lambda: meta_plan(args.download_dir, args.recipe_dir),
        "inventory": lambda: inventory(args.download_dir, args.recipe_dir),
        "pin": lambda: pin(args.download_dir, args.recipe_dir, args.subjects),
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
