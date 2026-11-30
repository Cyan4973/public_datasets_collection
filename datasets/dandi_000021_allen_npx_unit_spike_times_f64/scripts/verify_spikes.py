#!/usr/bin/env python3
"""Independent verification of the Allen spike-time samples.

Re-derives everything from the cached download without allen_spikes.py:
  * reads each session's spike_times_index straight from the cached metadata
    blocks at the pinned address (no HDF5 walk) and checks it against the pins;
  * re-reads the unit -> probe assignment through the low-level HDF5 reader;
  * recomputes the whole-unit block selection with its own implementation and
    requires it to equal the fetched plan and data_ranges.tsv;
  * re-slices every kept unit from the fetched ranges, byte-compares it with its
    sample file, re-checks the missing-value policy (finite, inside the time
    window, non-decreasing, not constant) and every index field;
  * checks range SHA-256s, the sample-file set, ingest_stats.json and the
    manifest's sample_count / total_size_bytes.
"""

from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_000021_allen_npx_unit_spike_times_f64"
SERIES_ID = "allen_npx_unit_spike_times_s_f64"
K_BLOCKS = 3
BUDGET = 1 << 20
MIN_SPIKES = 1000
T_LO, T_HI = 0.0, 14_400.0
BLOCK = 65536


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def independent_blocks(index: list[int], probe_runs: list[list[int]], k: int = K_BLOCKS,
                       budget: int = BUDGET) -> list[tuple[int, int, int, int, int]]:
    """(probe_id, first_row, last_row, spike_start, spike_end) per block."""
    offsets = [0] + list(index)  # offsets[r] = first spike of row r
    out = []
    for probe_id, first, count in probe_runs:
        anchors = []
        for j in range(k):
            row = first + (count * (2 * j + 1)) // (2 * k)
            if row not in anchors:
                anchors.append(row)
        anchors.sort()
        stops = anchors[1:] + [first + count]
        for anchor, stop in zip(anchors, stops):
            # Largest end row e in [anchor, stop) with bytes(anchor..e) <= budget, at least anchor.
            end = anchor
            for row in range(anchor + 1, stop):
                if 8 * (offsets[row + 1] - offsets[anchor]) > budget:
                    break
                end = row
            if offsets[end + 1] > offsets[anchor]:
                out.append((probe_id, anchor, end, offsets[anchor], offsets[end + 1]))
    return out


def read_blocks(meta_dir: Path, size: int, start: int, length: int) -> bytes:
    out = bytearray()
    pos = start
    while pos < start + length:
        number = pos // BLOCK
        path = meta_dir / f"blk_{number:06d}.bin"
        if not path.is_file():
            die(f"metadata block {path} missing")
        data = path.read_bytes()
        if len(data) != min(BLOCK, size - number * BLOCK):
            die(f"metadata block {path} has wrong size")
        take = min(start + length - pos, BLOCK - (pos - number * BLOCK))
        out += data[pos - number * BLOCK : pos - number * BLOCK + take]
        pos += take
    return bytes(out)


def int_column(f: H.H5File, address: int) -> list[int]:
    info = f.dataset(address)
    if info["layout_class"] != 1 or info["filters"]:
        die("integer column not contiguous")
    dtype = bytes(info["datatype"])
    size = struct.unpack_from("<I", dtype, 4)[0]
    if dtype[0] & 0x0F != 0 or size != 8 or dtype[1] & 1:
        die(f"integer column datatype {dtype.hex()}")
    n = tuple(info["shape"])[0]
    raw = f.read(int(info["contiguous_address"]), 8 * n)
    return list(struct.unpack(f"<{n}{'q' if dtype[1] & 8 else 'Q'}", raw))


def probe_runs_of(f: H.H5File) -> list[list[int]]:
    units = f.group_links(f.resolve("/units"))
    electrodes = f.group_links(f.resolve("/general/extracellular_ephys/electrodes"))
    probe_of = dict(zip(int_column(f, electrodes["id"]), int_column(f, electrodes["probe_id"])))
    runs: list[list[int]] = []
    for row, channel in enumerate(int_column(f, units["peak_channel_id"])):
        if channel not in probe_of:
            die(f"peak channel {channel} unknown")
        probe = probe_of[channel]
        if runs and runs[-1][0] == probe:
            runs[-1][2] += 1
        else:
            if any(r[0] == probe for r in runs):
                die("probe rows not contiguous")
            runs.append([probe, row, 1])
    return runs


def unit_ids_of(f: H.H5File) -> list[int]:
    return int_column(f, f.group_links(f.resolve("/units"))["id"])


def check_values(raw: bytes) -> dict[str, object]:
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    equal = lattice = 0
    last = None
    for v in values:
        if v != v or v in (math.inf, -math.inf):
            die("non-finite spike time")
        if not T_LO <= v <= T_HI:
            die(f"spike time {v} outside window")
        if last is not None:
            if v < last:
                die("decreasing spike times")
            if v == last:
                equal += 1
        last = v
        frac = v * 30000.0
        if abs(frac - round(frac)) < 1e-6:
            lattice += 1
    if len(values) - equal < 2:
        die("constant unit")
    as_f32 = array.array("f", values)
    return {"min": min(values), "max": max(values), "equal_adjacent_pairs": equal,
            "float32_exact_values": sum(a == b for a, b in zip(values, as_f32)),
            "lattice_30khz_values": lattice}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    root, recipe = args.data_root, args.recipe_dir
    dl = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_rows = [json.loads(line) for line in
                  (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines()]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        die("duplicate sample_path in index")
    range_sha = {}
    with (dl / "range_sha256.tsv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            range_sha[(row["asset_id"], int(row["range_id"]))] = row["sha256"]
    fetched = {}
    with (dl / "data_ranges.tsv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            fetched[(row["asset_id"], int(row["range_id"]))] = row
    with (recipe / "sessions.tsv").open(encoding="utf-8") as handle:
        sessions = list(csv.DictReader(handle, delimiter="\t"))

    expected_paths = set()
    hashes = []
    total_values = 0
    stat_totals = {"equal_adjacent_pairs": 0, "float32_exact_values": 0, "lattice_30khz_values": 0}
    n_ranges = 0
    for s in sessions:
        aid, size = s["asset_id"], int(s["size_bytes"])
        meta_dir = dl / "sessions" / aid / "meta"
        n_units, n_spikes = int(s["units"]), int(s["spikes"])
        st_addr = int(s["spike_times_address"])
        index = list(struct.unpack(f"<{n_units}q", read_blocks(meta_dir, size, int(s["index_address"]), 8 * n_units)))
        if index[-1] != n_spikes or any(b < a for a, b in zip([0] + index, index)):
            die(f"session {s['session_id']}: index inconsistent with pins")
        f = H.H5File(H.BlockStore(meta_dir, size), size)
        runs = probe_runs_of(f)
        ids = unit_ids_of(f)
        if len(runs) != int(s["probes"]) or len(ids) != n_units:
            die(f"session {s['session_id']}: probe/unit count mismatch")
        blocks = independent_blocks(index, runs)
        plan = json.loads((dl / "plan" / f"{aid}.json").read_text(encoding="utf-8"))
        planned = [(b["probe_id"], b["first_row"], b["last_row"], b["spike_start"], b["spike_end"]) for b in plan["blocks"]]
        if planned != blocks or len(blocks) != int(s["ranges"]):
            die(f"session {s['session_id']}: plan differs from the independent selection")
        offsets = [0] + index
        kept_units = kept_spikes = selected = 0
        for number, (probe, first, last, lo, hi) in enumerate(blocks):
            row = fetched.get((aid, number))
            if row is None or int(row["start"]) != st_addr + 8 * lo or int(row["end"]) != st_addr + 8 * hi - 1:
                die(f"session {s['session_id']} range {number}: data_ranges.tsv mismatch")
            data = (dl / row["local_path"]).read_bytes()
            if len(data) != 8 * (hi - lo) or hashlib.sha256(data).hexdigest() != range_sha.get((aid, number)):
                die(f"session {s['session_id']} range {number}: size or SHA-256 mismatch")
            n_ranges += 1
            for unit_row in range(first, last + 1):
                selected += 1
                count = offsets[unit_row + 1] - offsets[unit_row]
                if count < MIN_SPIKES:
                    continue
                raw = data[8 * (offsets[unit_row] - lo) : 8 * (offsets[unit_row + 1] - lo)]
                name = f"ses-{s['session_id']}_probe-{probe}_unit-{ids[unit_row]}.bin"
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
                expected_paths.add(name)
                if (sample_dir / name).read_bytes() != raw:
                    die(f"{name}: bytes differ from the source range")
                stats = check_values(raw)
                digest = hashlib.sha256(raw).hexdigest()
                want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                        "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                        "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(raw),
                        "value_count": count, "sha256": digest, "session_id": s["session_id"],
                        "subject_id": s["subject_id"], "asset_id": aid, "probe_id": probe,
                        "unit_row": unit_row, "unit_id": ids[unit_row], "range_id": number, **stats}
                got = by_path.get(rel)
                if got != want:
                    die(f"{name}: index row differs: {got} vs {want}")
                hashes.append(digest)
                kept_units += 1
                kept_spikes += count
                total_values += count
                for key in stat_totals:
                    stat_totals[key] += int(stats[key])
        if (selected, kept_units, kept_spikes) != (int(s["selected_units"]), int(s["kept_units"]), int(s["kept_spikes"])):
            die(f"session {s['session_id']}: selected/kept counts differ from pins")

    on_disk = {p.name for p in sample_dir.iterdir()}
    if on_disk != expected_paths or len(index_rows) != len(expected_paths):
        die(f"sample set mismatch: {len(on_disk)} files, {len(expected_paths)} expected, {len(index_rows)} index rows")
    if len(set(hashes)) != len(hashes):
        die("duplicate samples")
    if [r["sha256"] for r in index_rows] != hashes:
        die("index order differs from session/range/unit order")
    aggregate = hashlib.sha256("".join(hashes).encode("ascii")).hexdigest()
    total_bytes = 8 * total_values
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    for key, value in (("samples", len(hashes)), ("values", total_values), ("bytes", total_bytes),
                       ("aggregate_sha256", aggregate), *stat_totals.items()):
        if stats.get(key) != value:
            die(f"ingest_stats {key}={stats.get(key)} != {value}")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(hashes) or series[0]["total_size_bytes"] != total_bytes:
        die(f"manifest totals differ: realized {len(hashes)} samples / {total_bytes} bytes")
    pinned = manifest.get("processing", {}).get("expected_aggregate_sha256", "")
    if pinned and pinned != aggregate:
        die(f"aggregate SHA-256 {aggregate} != pinned {pinned}")
    print(json.dumps({"verified_samples": len(hashes), "values": total_values, "bytes": total_bytes,
                      "ranges": n_ranges, "aggregate_sha256": aggregate, **stat_totals}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
