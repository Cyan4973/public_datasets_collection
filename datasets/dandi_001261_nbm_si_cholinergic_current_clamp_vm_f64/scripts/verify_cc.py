#!/usr/bin/env python3
"""Independent verifier for dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64.

Re-derives everything from the downloaded NWB files with code paths separate from cc.py:
its own cells.tsv parse, whole-file SHA-256 against the pinned DANDI sha2-256, its own walk
(H5File.resolve on full dataset paths), struct.iter_unpack decoding, its own level-gap /
lattice computation and array('f') float32-exactness test. It recomputes the per-sweep value
policy, the whole-file exclusions and the identical-sweep copies, then byte-compares every
sample with its source span, recomputes every index field, rejects constant or degenerate
samples, and checks the sample file set and the manifest counts.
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

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "datasets" / "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
                       / "scripts"))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64"
SERIES_ID = "current_clamp_vm_f64"
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
RATE = 10000.0
STEP_WINDOW = (3.2200e-6, 3.2207e-6)
N_MIN, DISTINCT_MIN = 10_000, 64
EXPECTED_FILES = 76


def die(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def walk(payload: bytes) -> list[tuple[str, int, int, float, str]]:
    """Return [(sweep, data address, N, rate, starting_time unit)] for every CurrentClampSeries."""
    f = H.H5File(payload, len(payload))
    out = []
    for name in sorted(f.group_links(f.resolve("/acquisition"))):
        base = f"/acquisition/{name}"
        header = f.resolve(base)
        if not f.is_group(header) or f.attributes(f.messages(header)).get("neurodata_type") != "CurrentClampSeries":
            continue
        info = f.dataset(f.resolve(base + "/data"))
        dt = bytes(info["datatype"])
        if dt[:20] != F64LE or any(dt[20:]):
            raise ValueError(f"{name}: datatype {dt.hex()}")
        if len(info["shape"]) != 1 or info["layout_class"] != 1 or info["filters"]:
            raise ValueError(f"{name}: data not 1-D contiguous unfiltered")
        n = info["shape"][0]
        if n <= 0 or info["contiguous_size"] != 8 * n or info["contiguous_address"] + 8 * n > len(payload):
            raise ValueError(f"{name}: data span")
        a = info["attributes"]
        if (a.get("unit"), a.get("conversion"), a.get("resolution"), a.get("offset", 0.0)) != \
                ("volts", 1.0, -1.0, 0.0):
            raise ValueError(f"{name}: data attributes {a}")
        st = f.dataset(f.resolve(base + "/starting_time"))
        if st["shape"] != () or bytes(st["datatype"])[:20] != F64LE:
            raise ValueError(f"{name}: starting_time")
        out.append((name, info["contiguous_address"], n, st["attributes"].get("rate"),
                    st["attributes"].get("unit")))
    if not out:
        raise ValueError("no CurrentClampSeries")
    return out


def policy(raw: bytes, rate, unit) -> tuple[str, dict]:
    values = [t[0] for t in struct.iter_unpack("<d", raw)]
    n = len(values)
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    st = {"value_count": n, "distinct_values": len(counts)}
    if rate != RATE or unit != "seconds":
        return "rate", st
    if n < N_MIN:
        return "short", st
    if any(not math.isfinite(v) for v in counts):
        return "non-finite", st
    if len(counts) < DISTINCT_MIN:
        return "degenerate distinct", st
    levels = sorted(counts.keys())
    st["min"], st["max"] = levels[0], levels[-1]
    if not (-0.5 < levels[0] and levels[-1] < 0.5):
        return "range", st
    top = max(counts.values())
    st["top_count"] = top
    if 2 * top > n:
        return "degenerate top", st
    if 2 * len(counts) > n:
        return "not quantized", st
    narrow = array.array("f", levels)  # float32 rounding of every distinct level
    st["float32_exact_values"] = sum(counts[v] for v, w in zip(levels, narrow) if w == v)
    if 100 * st["float32_exact_values"] > n:
        return "float32-exact", st
    gaps = [levels[i + 1] - levels[i] for i in range(len(levels) - 1)]
    g0 = min(gaps)
    unit_gaps = sorted(g for g in gaps if g < 1.5 * g0)
    k = len(unit_gaps)
    mu = unit_gaps[k // 2] if k % 2 else (unit_gaps[k // 2 - 1] + unit_gaps[k // 2]) / 2
    st["nearest_gap"], st["median_unit_gap"] = g0, mu
    lo, hi = STEP_WINDOW
    if not (lo <= g0 <= hi and lo <= mu <= hi):
        return "level spacing", st
    for g in gaps:
        r = g / mu
        if r <= 64.5 and abs(r - round(r)) > 0.01:
            return "off-lattice", st
    return "", st


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root, recipe = Path(args.data_root), Path(args.recipe_dir)
    dl = root / "downloads" / DATASET_ID / "cells"
    with open(recipe / "cells.tsv", newline="") as fh:
        cells = list(csv.DictReader(fh, delimiter="\t"))
    if len(cells) != EXPECTED_FILES:
        die(f"cells.tsv has {len(cells)} rows")

    expected: dict[str, dict] = {}
    excluded_files, copies = [], 0
    seen: set[str] = set()
    for c in cells:
        payload = (dl / f"{c['label']}.nwb").read_bytes()
        if len(payload) != int(c["size_bytes"]) or hashlib.sha256(payload).hexdigest() != c["sha256"]:
            die(f"{c['label']}: size/sha256 differs from cells.tsv")
        try:
            sweeps = walk(payload)
        except ValueError as exc:
            excluded_files.append(c["label"])
            print(f"{c['label']}: excluded (layout: {exc})")
            continue
        results = []
        for name, addr, n, rate, unit in sweeps:
            raw = payload[addr: addr + 8 * n]
            reason, st = policy(raw, rate, unit)
            results.append((name, addr, n, rate, raw, reason, st))
        failing = [r for r in results if r[5]]
        if failing:
            excluded_files.append(c["label"])
            print(f"{c['label']}: excluded ({len(failing)}/{len(results)} sweeps fail, first: {failing[0][5]})")
            continue
        for name, addr, n, rate, raw, reason, st in results:
            digest = hashlib.sha256(raw).hexdigest()
            if digest in seen:
                copies += 1
                continue
            seen.add(digest)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{c['label']}__{name}.bin"
            expected[rel] = {"cell": c, "sweep": name, "raw": raw, "n": n, "rate": rate, "st": st,
                             "sha256": digest}

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if [r["sample_path"] for r in rows] != list(expected):
        die(f"index lists {len(rows)} samples, expected {len(expected)} (or a different order/set)")
    on_disk = sorted(str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(expected):
        die("sample directory content differs from the expected set")
    total_bytes = 0
    species = {"mouse": 0, "macaque": 0}
    for r in rows:
        e = expected[r["sample_path"]]
        data = (root / r["sample_path"]).read_bytes()
        if data != e["raw"]:
            die(f"{r['sample_path']}: bytes differ from the source span")
        st, c = e["st"], e["cell"]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": 8 * e["n"], "value_count": e["n"], "species": c["species"],
                "subject": c["subject"], "asset_id": c["asset_id"], "source_path": c["path"], "sweep": e["sweep"],
                "rate_hz": e["rate"], "min": st["min"], "max": st["max"], "distinct_values": st["distinct_values"],
                "top_count": st["top_count"], "nearest_gap": st["nearest_gap"],
                "median_unit_gap": st["median_unit_gap"], "float32_exact_values": st["float32_exact_values"],
                "sha256": e["sha256"]}
        for key, value in want.items():
            if r.get(key) != value:
                die(f"{r['sample_path']}: index {key}={r.get(key)!r} != {value!r}")
        if st["min"] == st["max"] or st["distinct_values"] < DISTINCT_MIN:
            die(f"{r['sample_path']}: degenerate sample")
        total_bytes += len(data)
        species[c["species"]] += 1
    if not rows or min(species.values()) == 0:
        die(f"species coverage {species}")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        die(f"manifest counts {[(s['sample_count'], s['total_size_bytes']) for s in series]} != "
            f"realized ({len(rows)}, {total_bytes})")
    values = sorted(r["value_count"] for r in rows)
    print(f"verify ok: {len(rows)} samples ({species}), {sum(values)} values, {total_bytes} bytes, "
          f"median {values[len(values) // 2]} values; files excluded {len(excluded_files)} "
          f"({', '.join(excluded_files)}), copy sweeps {copies}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
