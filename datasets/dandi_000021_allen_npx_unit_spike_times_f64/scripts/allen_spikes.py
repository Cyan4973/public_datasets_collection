#!/usr/bin/env python3
"""Plan, inventory and build the Allen Visual Coding Neuropixels spike-time samples.

Subcommands (standard library only, no network access; download.sh does every
fetch with curl and calls these to decide what to fetch next):

  check-metadata  validate the live DANDI version/asset JSON against sessions.tsv
  meta-plan       walk the HDF5 metadata of every pinned session over locally
                  cached 64 KiB blocks; exit 3 with block_requests.tsv listing
                  the blocks still needed, or exit 0 after writing
                  plan/<asset_id>.json per session and data_ranges.tsv (exact
                  byte ranges of whole-unit blocks of /units/spike_times)
  inventory       check every fetched range (size, finiteness, range, order) and
                  record its SHA-256
  build           emit one little-endian float64 sample per kept unit + index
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

DATASET_ID = "dandi_000021_allen_npx_unit_spike_times_f64"
SERIES_ID = "allen_npx_unit_spike_times_s_f64"
DANDISET = "DANDI:000021"
VERSION = "0.251116.2246"
DATASET_NAME = "Allen Institute - Visual Coding - Neuropixels (Brain Observatory 1.1 Stimulus Set)"
LICENSE = ["spdx:CC-BY-4.0"]
S3_PREFIX = "https://dandiarchive.s3.amazonaws.com/blobs/"
EXIT_NEED_BLOCKS = 3

# Selection rule (see README.md "Bounded subset").
BLOCKS_PER_PROBE = 3          # anchors at 1/6, 1/2 and 5/6 of each probe's unit rows
BLOCK_BUDGET_BYTES = 1 << 20  # whole consecutive units while the block stays <= 1 MiB
MIN_SPIKES = 1000             # kept units need at least this many spikes
# Sanity window for spike times (seconds on the session master clock).
TIME_MIN = 0.0
TIME_MAX = 14_400.0
SPIKE_TIMES_DESCRIPTION = "times (s) of detected spiking events"
LATTICE_HZ = 30_000.0

# Signed: bit 3 of the class bit field is set (the card said <u8; the files store <i8).
H5T_STD_I64LE = bytes.fromhex("10080000080000000000400000000000")


# --------------------------------------------------------------------- pins
def blob_url(blob_id: str) -> str:
    return f"{S3_PREFIX}{blob_id[:3]}/{blob_id[3:6]}/{blob_id}"


SESSION_INT_FIELDS = ("order", "size_bytes", "units", "spikes", "probes", "spike_times_address",
                      "index_address", "ranges", "range_bytes", "selected_units", "kept_units",
                      "kept_spikes")


def load_sessions(recipe_dir: Path) -> list[dict[str, object]]:
    with (recipe_dir / "sessions.tsv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    sessions = []
    for row in rows:
        session: dict[str, object] = dict(row)
        for key in SESSION_INT_FIELDS:
            if key in row:
                session[key] = int(row[key])
        session["url"] = blob_url(str(row["blob_id"]))
        sessions.append(session)
    if [s["order"] for s in sessions] != list(range(1, len(sessions) + 1)):
        raise SystemExit("sessions.tsv order column must be 1..n")
    if len({s["asset_id"] for s in sessions}) != len(sessions):
        raise SystemExit("sessions.tsv has duplicate assets")
    return sessions


def session_dir(download_dir: Path, session: dict[str, object]) -> Path:
    return download_dir / "sessions" / str(session["asset_id"])


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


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
    if listing.get("next") or listing.get("count") != len(listing.get("results", [])):
        fail("asset listing is paginated or incomplete")
    session_assets = {r["asset_id"]: r for r in listing["results"]
                      if re.fullmatch(r"sub-\d+/sub-\d+_ses-\d+\.nwb", r["path"])}
    if set(session_assets) != {s["asset_id"] for s in sessions}:
        fail(f"version lists {len(session_assets)} session NWBs; they differ from the {len(sessions)} pinned")
    for session in sessions:
        listed = session_assets[session["asset_id"]]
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
        if subject != session["subject_id"]:
            fail(f"asset {session['asset_id']} subject {subject} != {session['subject_id']}")
    print(f"metadata ok: {DANDISET}/{VERSION} {LICENSE[0]} OpenAccess, "
          f"{len(sessions)} session NWBs of {listing['count']} assets")


# ----------------------------------------------------------------- layout
def same_type(dtype: bytes, want: bytes) -> bool:
    """Exact datatype message match; HDF5 may zero-pad the message to 8 bytes."""
    dtype = bytes(dtype)
    return dtype[: len(want)] == want and not any(dtype[len(want) :])


def contiguous_ints(f: H.H5File, address: int, expected_len: int | None = None) -> tuple[int, ...]:
    """Read a contiguous, unfiltered, little-endian 1-D integer dataset."""
    info = f.dataset(address)
    shape = tuple(info["shape"])
    if len(shape) != 1:
        raise ValueError(f"expected 1-D integer dataset, got {shape}")
    if info["layout_class"] != 1 or info["filters"]:
        raise ValueError("integer dataset is not contiguous/unfiltered")
    dtype = bytes(info["datatype"])
    if dtype[0] & 0x0F != 0 or dtype[1] & 1:
        raise ValueError(f"not a little-endian integer datatype: {dtype.hex()}")
    size = struct.unpack_from("<I", dtype, 4)[0]
    code = {4: "i", 8: "q"}[size]
    code = code if dtype[1] & 0x08 else code.upper()
    if int(info["contiguous_size"]) != size * shape[0]:
        raise ValueError("contiguous size mismatch")
    if expected_len is not None and shape[0] != expected_len:
        raise ValueError(f"integer dataset length {shape[0]} != {expected_len}")
    raw = f.read(int(info["contiguous_address"]), int(info["contiguous_size"]))
    return struct.unpack(f"<{shape[0]}{code}", raw)


def read_layout(f: H.H5File) -> dict[str, object]:
    """Resolve and validate everything the selection needs from one session file."""
    units = f.group_links(f.resolve("/units"))
    for name in ("spike_times", "spike_times_index", "id", "peak_channel_id"):
        if units.get(name) is None:
            raise ValueError(f"/units/{name} missing")
    st = f.dataset(units["spike_times"])
    shape = tuple(st["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"spike_times shape {shape}")
    if not same_type(st["datatype"], H.H5T_IEEE_F64LE):
        raise ValueError(f"spike_times datatype {bytes(st['datatype']).hex()} is not H5T_IEEE_F64LE")
    if st["layout_class"] != 1 or st["filters"]:
        raise ValueError("spike_times is not contiguous and unfiltered")
    if int(st["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("spike_times contiguous size != 8 x length")
    if st["attributes"].get("description") != SPIKE_TIMES_DESCRIPTION:
        raise ValueError(f"spike_times description {st['attributes'].get('description')!r}")
    ix = f.dataset(units["spike_times_index"])
    if not same_type(ix["datatype"], H5T_STD_I64LE):
        raise ValueError(f"spike_times_index datatype {bytes(ix['datatype']).hex()} is not H5T_STD_I64LE")
    if ix["layout_class"] != 1 or ix["filters"]:
        raise ValueError("spike_times_index is not contiguous and unfiltered")
    n_units = tuple(ix["shape"])[0]
    index = contiguous_ints(f, units["spike_times_index"], n_units)
    if any(b < a for a, b in zip((0,) + index[:-1], index)):
        raise ValueError("spike_times_index is not monotone")
    if index[-1] != shape[0]:
        raise ValueError(f"last index entry {index[-1]} != spike count {shape[0]}")
    unit_ids = contiguous_ints(f, units["id"], n_units)
    if len(set(unit_ids)) != n_units:
        raise ValueError("duplicate unit ids")
    peak = contiguous_ints(f, units["peak_channel_id"], n_units)
    electrodes = f.group_links(f.resolve("/general/extracellular_ephys/electrodes"))
    eid = contiguous_ints(f, electrodes["id"])
    probe_col = contiguous_ints(f, electrodes["probe_id"], len(eid))
    channel_probe = dict(zip(eid, probe_col))
    if len(channel_probe) != len(eid):
        raise ValueError("duplicate electrode ids")
    try:
        unit_probe = [channel_probe[c] for c in peak]
    except KeyError as exc:
        raise ValueError(f"peak channel {exc} not in electrodes table") from exc
    runs: list[list[int]] = []  # [probe_id, first_row, row_count]
    for row, probe in enumerate(unit_probe):
        if runs and runs[-1][0] == probe:
            runs[-1][2] += 1
        else:
            runs.append([probe, row, 1])
    if len({r[0] for r in runs}) != len(runs):
        raise ValueError("units of one probe are not contiguous in table order")
    return {
        "n_units": n_units,
        "n_spikes": shape[0],
        "spike_times_address": int(st["contiguous_address"]),
        "index_address": int(ix["contiguous_address"]),
        "index": list(index),
        "unit_ids": list(unit_ids),
        "probe_runs": runs,
    }


def select_blocks(index: list[int], probe_runs: list[list[int]],
                  blocks_per_probe: int = BLOCKS_PER_PROBE,
                  budget: int = BLOCK_BUDGET_BYTES) -> list[dict[str, int]]:
    """Deterministic whole-unit blocks spread over each probe's depth-ordered rows.

    For a probe owning rows [a, a + n): anchors r_j = a + floor(n * (2j + 1) / (2K)),
    j = 0..K-1. Block j starts at r_j and takes consecutive units (never past the
    next anchor or the probe's last row) while the block's spike_times bytes
    stay <= budget; it always holds at least its anchor unit.
    """
    def start(row: int) -> int:
        return index[row - 1] if row else 0

    blocks = []
    for probe_id, first, count in probe_runs:
        anchors = sorted({first + (count * (2 * j + 1)) // (2 * blocks_per_probe)
                          for j in range(blocks_per_probe)})
        for number, anchor in enumerate(anchors):
            limit = anchors[number + 1] if number + 1 < len(anchors) else first + count
            last = anchor
            while last + 1 < limit and 8 * (index[last + 1] - start(anchor)) <= budget:
                last += 1
            spike_start, spike_end = start(anchor), index[last]
            if spike_end == spike_start:
                continue
            blocks.append({"probe_id": probe_id, "first_row": anchor, "last_row": last,
                           "spike_start": spike_start, "spike_end": spike_end})
    return blocks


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
    if requests:
        with (download_dir / "block_requests.tsv").open("w", encoding="utf-8") as handle:
            handle.write("asset_id\tblock\tstart\tend\turl\ttotal\tetag\n")
            for row in requests:
                handle.write("\t".join(map(str, row)) + "\n")
        print(f"meta-plan: {len(requests)} sessions still need metadata blocks")
        return EXIT_NEED_BLOCKS

    plan_dir = download_dir / "plan"
    plan_dir.mkdir(parents=True, exist_ok=True)
    range_rows = []
    summary = []
    for session in sessions:
        layout = layouts[session["asset_id"]]
        blocks = select_blocks(layout["index"], layout["probe_runs"])
        index = layout["index"]
        units = []
        for number, block in enumerate(blocks):
            block["range_id"] = number
            block["start"] = layout["spike_times_address"] + 8 * block["spike_start"]
            block["end"] = layout["spike_times_address"] + 8 * block["spike_end"] - 1
            block["local_path"] = (f"sessions/{session['asset_id']}/ranges/"
                                   f"r{number:03d}_{block['start']}_{block['end']}.bin")
            for row in range(block["first_row"], block["last_row"] + 1):
                lo = index[row - 1] if row else 0
                units.append({"row": row, "unit_id": layout["unit_ids"][row], "probe_id": block["probe_id"],
                              "range_id": number, "spike_start": lo, "spike_end": index[row],
                              "kept": index[row] - lo >= MIN_SPIKES})
            range_rows.append((session["asset_id"], number, block["probe_id"], block["first_row"],
                               block["last_row"], block["start"], block["end"],
                               block["end"] - block["start"] + 1, session["url"], session["size_bytes"],
                               session["dandi_etag"], block["local_path"]))
        kept = [u for u in units if u["kept"]]
        realized = {
            "units": layout["n_units"],
            "spikes": layout["n_spikes"],
            "probes": len(layout["probe_runs"]),
            "spike_times_address": layout["spike_times_address"],
            "index_address": layout["index_address"],
            "ranges": len(blocks),
            "range_bytes": sum(8 * (b["spike_end"] - b["spike_start"]) for b in blocks),
            "selected_units": len(units),
            "kept_units": len(kept),
            "kept_spikes": sum(u["spike_end"] - u["spike_start"] for u in kept),
        }
        for key, value in realized.items():
            if key in session and session[key] != value:
                fail(f"session {session['session_id']} {key}={value} != pinned {session[key]}")
        summary.append({"asset_id": session["asset_id"], "session_id": session["session_id"], **realized})
        plan = {"asset_id": session["asset_id"], "session_id": session["session_id"],
                "subject_id": session["subject_id"], "probe_runs": layout["probe_runs"],
                "spike_times_address": layout["spike_times_address"], "n_spikes": layout["n_spikes"],
                "blocks": blocks, "units": units}
        (plan_dir / f"{session['asset_id']}.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    with (download_dir / "data_ranges.tsv").open("w", encoding="utf-8") as handle:
        handle.write("asset_id\trange_id\tprobe_id\tfirst_row\tlast_row\tstart\tend\tlength\turl\ttotal\tetag\tlocal_path\n")
        for row in range_rows:
            handle.write("\t".join(map(str, row)) + "\n")
    with (download_dir / "plan_summary.tsv").open("w", encoding="utf-8") as handle:
        keys = list(summary[0])
        handle.write("\t".join(keys) + "\n")
        for row in summary:
            handle.write("\t".join(str(row[k]) for k in keys) + "\n")
    total = sum(r[7] for r in range_rows)
    print(f"meta-plan: {len(range_rows)} ranges, {total} bytes, "
          f"{sum(s['kept_units'] for s in summary)} kept units")
    return 0


# ------------------------------------------------------------ value checks
def unit_values(raw: bytes) -> array.array:
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def unit_stats(values: array.array) -> dict[str, object]:
    """Fatal on non-finite, out-of-window or decreasing values; count the rest."""
    if len(values) == 0:
        raise ValueError("empty unit")
    previous = -math.inf
    equal = 0
    lattice = 0
    for value in values:
        if not math.isfinite(value):
            raise ValueError(f"non-finite spike time {value}")
        if value < TIME_MIN or value > TIME_MAX:
            raise ValueError(f"spike time {value} outside [{TIME_MIN}, {TIME_MAX}]")
        if value < previous:
            raise ValueError(f"spike times decrease ({previous} -> {value})")
        if value == previous:
            equal += 1
        previous = value
        ticks = value * LATTICE_HZ
        if abs(ticks - round(ticks)) < 1e-6:
            lattice += 1
    f32_exact = sum(1 for a, b in zip(values, array.array("f", values)) if a == b)
    # Non-decreasing order (checked above) makes the ends the extremes.
    return {
        "min": values[0],
        "max": values[-1],
        "equal_adjacent_pairs": equal,
        "float32_exact_values": f32_exact,
        "lattice_30khz_values": lattice,
        "distinct_values": len(values) - equal,
    }


def load_plans(download_dir: Path, recipe_dir: Path) -> list[tuple[dict, dict]]:
    out = []
    for session in load_sessions(recipe_dir):
        plan = json.loads((download_dir / "plan" / f"{session['asset_id']}.json").read_text(encoding="utf-8"))
        out.append((session, plan))
    return out


def range_bytes(download_dir: Path, block: dict) -> bytes:
    path = download_dir / block["local_path"]
    data = path.read_bytes()
    want = block["end"] - block["start"] + 1
    if len(data) != want:
        fail(f"{path} has {len(data)} bytes, expected {want}")
    return data


# --------------------------------------------------------------- inventory
def inventory(download_dir: Path, recipe_dir: Path) -> None:
    lines = ["asset_id\trange_id\tbytes\tsha256"]
    totals = {"ranges": 0, "bytes": 0, "units": 0, "equal_adjacent_pairs": 0}
    for session, plan in load_plans(download_dir, recipe_dir):
        for block in plan["blocks"]:
            data = range_bytes(download_dir, block)
            for unit in (u for u in plan["units"] if u["range_id"] == block["range_id"]):
                lo = 8 * (unit["spike_start"] - block["spike_start"])
                hi = 8 * (unit["spike_end"] - block["spike_start"])
                try:
                    stats = unit_stats(unit_values(data[lo:hi]))
                except ValueError as exc:
                    fail(f"session {session['session_id']} unit row {unit['row']}: {exc}")
                totals["units"] += 1
                totals["equal_adjacent_pairs"] += int(stats["equal_adjacent_pairs"])
            lines.append(f"{session['asset_id']}\t{block['range_id']}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")
            totals["ranges"] += 1
            totals["bytes"] += len(data)
    (download_dir / "range_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"inventory ok: {totals}")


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
    per_session = []
    seen_hashes: set[str] = set()
    for session, plan in load_plans(download_dir, recipe_dir):
        stats_session = {"session_id": session["session_id"], "asset_id": session["asset_id"],
                         "selected_units": 0, "kept_units": 0, "dropped_units": 0, "dropped_spikes": 0,
                         "kept_spikes": 0, "equal_adjacent_pairs": 0, "float32_exact_values": 0,
                         "lattice_30khz_values": 0, "probes": len(plan["probe_runs"])}
        blocks = {b["range_id"]: b for b in plan["blocks"]}
        cache: dict[int, bytes] = {}
        for unit in plan["units"]:
            block = blocks[unit["range_id"]]
            if unit["range_id"] not in cache:
                cache.clear()
                cache[unit["range_id"]] = range_bytes(download_dir, block)
            data = cache[unit["range_id"]]
            count = unit["spike_end"] - unit["spike_start"]
            stats_session["selected_units"] += 1
            if count < MIN_SPIKES:
                stats_session["dropped_units"] += 1
                stats_session["dropped_spikes"] += count
                continue
            lo = 8 * (unit["spike_start"] - block["spike_start"])
            raw = data[lo : lo + 8 * count]
            values = unit_values(raw)
            try:
                stats = unit_stats(values)
            except ValueError as exc:
                fail(f"session {session['session_id']} unit {unit['unit_id']}: {exc}")
            if stats["distinct_values"] < 2:
                fail(f"session {session['session_id']} unit {unit['unit_id']} is constant")
            digest = hashlib.sha256(raw).hexdigest()
            if digest in seen_hashes:
                fail(f"duplicate sample for unit {unit['unit_id']}")
            seen_hashes.add(digest)
            name = f"ses-{session['session_id']}_probe-{unit['probe_id']}_unit-{unit['unit_id']}.bin"
            (sample_dir / name).write_bytes(raw)
            stats_session["kept_units"] += 1
            stats_session["kept_spikes"] += count
            for key in ("equal_adjacent_pairs", "float32_exact_values", "lattice_30khz_values"):
                stats_session[key] += int(stats[key])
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
                "value_count": count,
                "sha256": digest,
                "session_id": session["session_id"],
                "subject_id": session["subject_id"],
                "asset_id": session["asset_id"],
                "probe_id": unit["probe_id"],
                "unit_row": unit["row"],
                "unit_id": unit["unit_id"],
                "range_id": unit["range_id"],
                "min": stats["min"],
                "max": stats["max"],
                "equal_adjacent_pairs": stats["equal_adjacent_pairs"],
                "float32_exact_values": stats["float32_exact_values"],
                "lattice_30khz_values": stats["lattice_30khz_values"],
            })
        for key in ("kept_units", "kept_spikes", "selected_units"):
            if stats_session[key] != session[key]:
                fail(f"session {session['session_id']} {key}={stats_session[key]} != pinned {session[key]}")
        per_session.append(stats_session)
    aggregate = hashlib.sha256("".join(r["sha256"] for r in rows).encode("ascii")).hexdigest()
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "aggregate_sha256": aggregate,
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "equal_adjacent_pairs": sum(s["equal_adjacent_pairs"] for s in per_session),
        "float32_exact_values": sum(s["float32_exact_values"] for s in per_session),
        "lattice_30khz_values": sum(s["lattice_30khz_values"] for s in per_session),
        "sessions": per_session,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "sessions"}, indent=1))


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
