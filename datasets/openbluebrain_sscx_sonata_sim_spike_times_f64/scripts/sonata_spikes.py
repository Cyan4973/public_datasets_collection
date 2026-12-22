#!/usr/bin/env python3
"""Build one float64 sample per SONATA spike report of SSCx campaign ae0e75e96c (local files only).

build --data-root D --recipe-dir R
  For every simulation pinned in files.tsv (pinned order):
    * re-check the local spikes.h5 and simulation_config.json against the pinned size and MD5;
    * require the config to declare dt 0.025 ms, tstop 6500 ms, CORENEURON, node_set hex0,
      spikes_file spikes.h5;
    * decode /spikes/S1nonbarrel_neurons/timestamps with sonata_h5.read_spike_report, which fails
      closed (counted, file skipped) on chunked/compact layouts, any filter pipeline, sorting other
      than by_time, a population other than exactly S1nonbarrel_neurons, units other than ms,
      non-F64LE/U64LE datatypes or len(timestamps) != len(node_ids);
    * skip (counted) zero-spike reports and constant arrays;
    * value policy (fatal): every value finite, 0 <= t <= tstop, non-decreasing, and on the
      dt = 0.025 ms integration lattice within 1e-3 step;
    * drop exact duplicate arrays (SHA-256 of the stored bytes; first in pinned order kept);
    * drop near-duplicate arrays: a report whose first floor(0.25 n) + 1 values equal the start of
      an already-kept report (same random_seed, so runs diverge only where parameters bite; a few
      parameter points stay identical for most of the run). First in pinned order kept.
  Emits the stored bytes unchanged to samples/<id>/<series>/<uuid>_<i>.bin plus index rows and
  filtered/<id>/ingest_stats.json. Build fails if more than 5% of the pinned files are rejected.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sonata_h5 as S  # noqa: E402

DATASET_ID = "openbluebrain_sscx_sonata_sim_spike_times_f64"
SERIES_ID = "sscx_hex0_sim_spike_times_ms_f64"
DT_MS = 0.025
TSTOP_MS = 6500.0
LATTICE_TOL_STEPS = 1e-3
MAX_REJECT_FRACTION = 0.05
PREFIX_N = 1000
NEAR_DUP_PREFIX_FRACTION = 0.25


def read_pins(recipe_dir: Path) -> list[dict[str, str]]:
    lines = (recipe_dir / "files.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]


def local_paths(download_dir: Path, sim_id: str) -> tuple[Path, Path]:
    return (download_dir / "spikes" / sim_id / "spikes.h5",
            download_dir / "configs" / sim_id / "simulation_config.json")


def check_pinned(path: Path, size: str, md5: str) -> bytes:
    if not path.is_file():
        raise SystemExit(f"ERROR: missing local file {path}; run download.sh")
    data = path.read_bytes()
    if len(data) != int(size) or hashlib.md5(data).hexdigest() != md5:
        raise SystemExit(f"ERROR: {path} does not match pinned size/MD5")
    return data


def check_config(raw: bytes, sim_id: str) -> dict[str, object]:
    cfg = json.loads(raw.decode("utf-8"))
    run = cfg.get("run", {})
    problems = []
    if run.get("dt") != DT_MS:
        problems.append(f"dt={run.get('dt')}")
    if float(run.get("tstop", -1)) != TSTOP_MS:
        problems.append(f"tstop={run.get('tstop')}")
    if cfg.get("target_simulator") != "CORENEURON":
        problems.append(f"simulator={cfg.get('target_simulator')}")
    if cfg.get("node_set") != "hex0":
        problems.append(f"node_set={cfg.get('node_set')}")
    if cfg.get("output", {}).get("spikes_file") != "spikes.h5":
        problems.append("spikes_file")
    if problems:
        raise SystemExit(f"ERROR: {sim_id}: simulation_config.json outside the pinned protocol: {problems}")
    return {"network": str(cfg.get("network", "")).rstrip("/").split("/")[-2],
            "random_seed": run.get("random_seed"),
            "connected_proportion": cfg.get("desired_connected_proportion_of_invivo_frs")}


def value_stats(data: bytes, sim_id: str) -> dict[str, object]:
    values = array("d")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    n = len(values)
    equal_adjacent = 0
    max_dev = 0.0
    f32_exact = 0
    previous = -math.inf
    for t in values:
        if not math.isfinite(t):
            raise SystemExit(f"ERROR: {sim_id}: non-finite spike time")
        if t < 0.0 or t > TSTOP_MS:
            raise SystemExit(f"ERROR: {sim_id}: spike time {t!r} outside [0, {TSTOP_MS}] ms")
        if t < previous:
            raise SystemExit(f"ERROR: {sim_id}: timestamps decrease although sorting == by_time")
        if t == previous:
            equal_adjacent += 1
        previous = t
        steps = t / DT_MS
        dev = abs(steps - round(steps))
        if dev > max_dev:
            max_dev = dev
        if struct.unpack("<f", struct.pack("<f", t))[0] == t:
            f32_exact += 1
    if max_dev > LATTICE_TOL_STEPS:
        raise SystemExit(f"ERROR: {sim_id}: spike time off the dt lattice by {max_dev} steps")
    return {"value_count": n, "min": values[0], "max": values[-1], "equal_adjacent_pairs": equal_adjacent,
            "distinct_values": n - equal_adjacent, "float32_exact": f32_exact,
            "max_lattice_dev_steps": max_dev}


def prefix_report(arrays: dict[str, bytes]) -> tuple[dict[str, int], dict[str, object]]:
    """Longest common prefix (in values) of each array with any other kept array."""
    order = sorted(arrays, key=lambda k: arrays[k])
    lcp_values = {k: 0 for k in arrays}

    def lcp(a: bytes, b: bytes) -> int:
        lo, hi = 0, min(len(a), len(b)) // 8
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if a[: 8 * mid] == b[: 8 * mid]:
                lo = mid
            else:
                hi = mid - 1
        return lo

    for left, right in zip(order, order[1:]):
        common = lcp(arrays[left], arrays[right])
        lcp_values[left] = max(lcp_values[left], common)
        lcp_values[right] = max(lcp_values[right], common)
    shares = sum(1 for k in arrays if lcp_values[k] >= PREFIX_N)
    sorted_lcp = sorted(lcp_values.values())
    summary = {
        "prefix_n": PREFIX_N,
        "files_sharing_first_n_values_with_another_file": shares,
        "max_common_prefix_values_min": sorted_lcp[0] if sorted_lcp else 0,
        "max_common_prefix_values_median": sorted_lcp[len(sorted_lcp) // 2] if sorted_lcp else 0,
        "max_common_prefix_values_max": sorted_lcp[-1] if sorted_lcp else 0,
        "max_common_prefix_fraction_max": max((lcp_values[k] / (len(arrays[k]) // 8) for k in arrays), default=0.0),
    }
    return lcp_values, summary


def build(data_root: Path, recipe_dir: Path) -> int:
    download_dir = data_root / "downloads" / DATASET_ID
    pins = read_pins(recipe_dir)
    rejects: dict[str, list[str]] = {}
    skipped_empty: list[str] = []
    skipped_constant: list[str] = []
    duplicates: list[dict[str, str]] = []
    near_duplicates: list[dict[str, object]] = []
    seen_hash: dict[str, str] = {}
    kept: list[dict[str, object]] = []
    arrays: dict[str, bytes] = {}
    networks: dict[str, int] = {}
    seeds: set[object] = set()
    for pin in pins:
        sim_id = pin["sim_id"]
        h5_path, cfg_path = local_paths(download_dir, sim_id)
        raw = check_pinned(h5_path, pin["spikes_size"], pin["spikes_md5"])
        cfg = check_config(check_pinned(cfg_path, pin["config_size"], pin["config_md5"]), sim_id)
        networks[cfg["network"]] = networks.get(cfg["network"], 0) + 1
        seeds.add(cfg["random_seed"])
        try:
            report = S.read_spike_report(raw)
        except S.SpikeReportError as exc:
            rejects.setdefault(exc.kind, []).append(sim_id)
            print(f"reject {sim_id}: {exc}")
            continue
        data = bytes(report["timestamps"])
        if report["count"] == 0:
            skipped_empty.append(sim_id)
            continue
        stats = value_stats(data, sim_id)
        if stats["min"] == stats["max"]:
            skipped_constant.append(sim_id)
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen_hash:
            duplicates.append({"sim_id": sim_id, "duplicate_of": seen_hash[digest]})
            continue
        seen_hash[digest] = sim_id
        head = data[: 8 * (int(NEAR_DUP_PREFIX_FRACTION * stats["value_count"]) + 1)]
        near_of = next((k for k, v in arrays.items() if v.startswith(head)), None)
        if near_of is not None:
            near_duplicates.append({"sim_id": sim_id, "shares_prefix_with": near_of,
                                    "value_count": stats["value_count"]})
            continue
        arrays[sim_id] = data
        kept.append({"sim_id": sim_id, "source_key": pin["spikes_key"], "source_md5": pin["spikes_md5"],
                     "sha256": digest, "network": cfg["network"],
                     "connected_proportion": cfg["connected_proportion"], **stats})
    rejected = sum(len(v) for v in rejects.values())
    if rejected > MAX_REJECT_FRACTION * len(pins):
        raise SystemExit(f"ERROR: {rejected} of {len(pins)} reports rejected ({ {k: len(v) for k, v in rejects.items()} })")
    if not kept:
        raise SystemExit("ERROR: no sample kept")
    lcp_values, prefix_summary = prefix_report(arrays)

    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    shutil.rmtree(data_root / "samples" / DATASET_ID, ignore_errors=True)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for item in kept:
        sim_id = str(item["sim_id"])
        name = sim_id.replace("/", "_") + ".bin"
        data = arrays[sim_id]
        (out_dir / name).write_bytes(data)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": item["value_count"],
            "sim_id": sim_id, "source_key": item["source_key"], "source_md5": item["source_md5"],
            "sha256": item["sha256"], "network": item["network"],
            "connected_proportion": item["connected_proportion"],
            "min": item["min"], "max": item["max"],
            "equal_adjacent_pairs": item["equal_adjacent_pairs"], "distinct_values": item["distinct_values"],
            "float32_exact": item["float32_exact"], "max_lattice_dev_steps": item["max_lattice_dev_steps"],
            "max_common_prefix_values": lcp_values[sim_id],
        })
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(int(r["value_count"]) for r in rows)
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "pinned_reports": len(pins),
        "rejected_by_kind": {k: sorted(v) for k, v in sorted(rejects.items())},
        "rejected_chunked_or_filtered": len(rejects.get("layout", [])) + len(rejects.get("filtered", [])),
        "skipped_zero_spike": skipped_empty, "skipped_constant": skipped_constant,
        "dropped_exact_duplicates": duplicates,
        "near_duplicate_prefix_fraction": NEAR_DUP_PREFIX_FRACTION,
        "dropped_near_duplicates": near_duplicates,
        "kept_samples": len(rows), "kept_values": sum(counts), "kept_bytes": 8 * sum(counts),
        "values_per_sample_min": counts[0], "values_per_sample_median": counts[len(counts) // 2],
        "values_per_sample_max": counts[-1],
        "equal_adjacent_pairs_total": sum(int(r["equal_adjacent_pairs"]) for r in rows),
        "float32_exact_total": sum(int(r["float32_exact"]) for r in rows),
        "max_lattice_dev_steps": max(float(r["max_lattice_dev_steps"]) for r in rows),
        "networks_over_pinned_configs": networks, "random_seeds": sorted(seeds, key=str),
        "common_prefix": prefix_summary,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("rejected_by_kind",)}, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", type=Path, required=True)
    b.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.cmd == "build":
        return build(args.data_root, args.recipe_dir)
    return 2


if __name__ == "__main__":
    sys.exit(main())
