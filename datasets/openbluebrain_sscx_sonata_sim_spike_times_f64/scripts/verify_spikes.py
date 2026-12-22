#!/usr/bin/env python3
"""Independent verification of the built samples against the local downloads.

Re-derives the expected sample set from files.tsv and the local files with its
own policy code (it shares only the HDF5 structure walk, sonata_h5), then
requires the index, the sample files, ingest_stats.json and the manifest to
agree exactly: same samples in the same order, byte-identical payloads, the
same per-sample statistics, no extra files, no duplicate or constant sample,
manifest sample_count/total_size_bytes equal to the realized output, and the
repository floors (>= 10,000 values or 100 KB; median sample >= 1,000 values).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sonata_h5 as S  # noqa: E402

DATASET_ID = "openbluebrain_sscx_sonata_sim_spike_times_f64"
SERIES_ID = "sscx_hex0_sim_spike_times_ms_f64"
DT = 0.025
TSTOP = 6500.0


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def expected_stats(data: bytes, sim_id: str) -> dict[str, object]:
    v = array("d")
    v.frombytes(data)
    if sys.byteorder != "little":
        v.byteswap()
    lst = v.tolist()
    if not all(math.isfinite(t) for t in lst):
        fail(f"{sim_id}: non-finite value")
    if lst != sorted(lst):
        fail(f"{sim_id}: not non-decreasing")
    if lst[0] < 0.0 or lst[-1] > TSTOP:
        fail(f"{sim_id}: values outside [0, {TSTOP}]")
    distinct = 1 + sum(1 for a, b in zip(lst, lst[1:]) if b != a)
    dev = max(abs(math.remainder(t / DT, 1.0)) for t in lst)
    if dev > 1e-3:
        fail(f"{sim_id}: off the 0.025 ms lattice ({dev} steps)")
    f32 = array("f", lst)
    f32_exact = sum(1 for a, b in zip(lst, f32) if a == b)
    return {"value_count": len(lst), "min": lst[0], "max": lst[-1], "distinct_values": distinct,
            "equal_adjacent_pairs": len(lst) - distinct, "float32_exact": f32_exact,
            "max_lattice_dev_steps": dev}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    root, recipe = args.data_root, args.recipe_dir
    downloads = root / "downloads" / DATASET_ID

    lines = (recipe / "files.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    pins = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]
    if len(pins) != 330 or len({p["sim_id"] for p in pins}) != 330:
        fail("files.tsv must pin 330 distinct simulations")

    expected: list[tuple[str, bytes, dict[str, object]]] = []
    hashes: set[str] = set()
    rejected = 0
    near = 0
    for pin in pins:
        sim_id = pin["sim_id"]
        path = downloads / "spikes" / sim_id / "spikes.h5"
        raw = path.read_bytes()
        if len(raw) != int(pin["spikes_size"]) or hashlib.md5(raw).hexdigest() != pin["spikes_md5"]:
            fail(f"{path} differs from its pin")
        cfg_path = downloads / "configs" / sim_id / "simulation_config.json"
        cfg_raw = cfg_path.read_bytes()
        if len(cfg_raw) != int(pin["config_size"]) or hashlib.md5(cfg_raw).hexdigest() != pin["config_md5"]:
            fail(f"{cfg_path} differs from its pin")
        cfg = json.loads(cfg_raw)
        if (cfg["run"]["dt"], float(cfg["run"]["tstop"]), cfg["target_simulator"], cfg["node_set"]) != (DT, TSTOP, "CORENEURON", "hex0"):
            fail(f"{sim_id}: config outside protocol")
        try:
            report = S.read_spike_report(raw)
        except S.SpikeReportError:
            rejected += 1
            continue
        data = bytes(report["timestamps"])
        if not data:
            continue
        stats = expected_stats(data, sim_id)
        if stats["min"] == stats["max"]:
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest in hashes:
            continue
        hashes.add(digest)
        n_head = int(0.25 * stats["value_count"]) + 1
        if any(len(prev) >= 8 * n_head and prev[: 8 * n_head] == data[: 8 * n_head]
               for _, prev, _ in expected):
            near += 1
            continue
        stats["sha256"] = digest
        expected.append((sim_id, data, stats))
    if rejected > 0.05 * len(pins):
        fail(f"{rejected} reports rejected")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, expected {len(expected)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    want_names = sorted(sim_id.replace("/", "_") + ".bin" for sim_id, _, _ in expected)
    if on_disk != want_names:
        fail("sample directory content differs from the expected sample set")
    for row, (sim_id, data, stats) in zip(rows, expected):
        name = sim_id.replace("/", "_") + ".bin"
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID,
                 "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}", "numeric_kind": "float",
                 "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                 "element_size_bytes": 8, "sample_size_bytes": len(data), "sim_id": sim_id}
        for key, value in {**fixed, **stats}.items():
            got = row.get(key)
            if isinstance(value, float) and key == "max_lattice_dev_steps":
                if got is None or abs(float(got) - value) > 1e-12:
                    fail(f"{sim_id}: index {key}={got} expected {value}")
            elif got != value:
                fail(f"{sim_id}: index {key}={got!r} expected {value!r}")
        if (sample_dir / name).read_bytes() != data:
            fail(f"{sim_id}: sample bytes differ from the source timestamps")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    primary = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primary) != 1 or primary[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    total_bytes = sum(len(d) for _, d, _ in expected)
    if primary[0]["sample_count"] != len(expected) or primary[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest scope {primary[0]['sample_count']}/{primary[0]['total_size_bytes']} != realized {len(expected)}/{total_bytes}")
    counts = sorted(int(s["value_count"]) for _, _, s in expected)
    if sum(counts) < 10000 and total_bytes < 100000:
        fail("below the primary volume floor")
    if counts[len(counts) // 2] < 1000:
        fail("median sample below 1,000 values")
    if total_bytes > 1_000_000_000:
        fail("primary output above the 1 GB cap")
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    ingest = json.loads(stats_path.read_text(encoding="utf-8"))
    if ingest["kept_samples"] != len(expected) or ingest["kept_values"] != sum(counts):
        fail("ingest_stats.json disagrees with the realized output")
    if len(ingest["dropped_near_duplicates"]) != near:
        fail(f"ingest_stats.json near-duplicate count {len(ingest['dropped_near_duplicates'])} != {near}")
    worst = 0.0
    for _, data, stats in expected:
        n = int(stats["value_count"])
        for _, other, _ in expected:
            if other is data:
                continue
            cap = min(len(data), len(other)) // 8
            lo, step = 0, 1  # galloping search: cost grows with the shared prefix, not the length
            while lo < cap:
                hi = min(cap, lo + step)
                if data[8 * lo: 8 * hi] == other[8 * lo: 8 * hi]:
                    lo, step = hi, step * 2
                elif step == 1:
                    break
                else:
                    step = 1
            worst = max(worst, lo / n)
    if worst > 0.25:
        fail(f"a kept sample shares {worst:.3f} of its values as a prefix with another kept sample")
    print(f"VERIFY OK: {len(expected)} samples, {sum(counts)} values, {total_bytes} bytes, "
          f"median {counts[len(counts) // 2]} values/sample, {rejected} rejected reports, "
          f"{len(ingest['dropped_exact_duplicates'])} exact duplicates and {near} near-duplicates dropped, "
          f"max shared-prefix fraction {worst:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
