#!/usr/bin/env python3
"""Independent verifier for dandi_001752_macaque_insula_spontaneous_psc_voltage_clamp_current_f64.

Re-derives everything from the downloaded NWB files with code paths separate
from psc.py: its own assets.tsv parse, whole-file SHA-256 against the pinned
DANDI sha2-256, its own path walk (H5File.resolve on the full dataset path),
struct.iter_unpack decoding, and a lattice test that infers each recording's
ADC step from its SMALLEST gap between distinct values (refined over the whole
span; it must equal psc.py's frequent-gap step to 1e-6 relative), with the
same thresholds (>= 99% of values within 1e-3 codes of the lattice anchored at
the recording minimum, <= 50% distinct, <= 1% float32-exact, ...). It
recomputes the exclusion decisions, byte-compares every sample with its source
span, recomputes every index field, and checks the file set and the manifest
counts.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True  # never leave caches in the imported reader's recipe directory

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "datasets" / "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
                       / "scripts"))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001752_macaque_insula_spontaneous_psc_voltage_clamp_current_f64"
SERIES_ID = "voltage_clamp_membrane_current_f64"
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
EDGE = 80_000
MIN_KEPT = 40
ASSET_ROWS = 84


def die(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def walk(payload: bytes) -> tuple[int, int]:
    """Return (data address, N) of /acquisition/VoltageClampSeries/data or raise ValueError."""
    f = H.H5File(payload, len(payload))
    if set(f.group_links(f.resolve("/acquisition"))) != {"VoltageClampSeries"}:
        raise ValueError("acquisition members")
    series = f.resolve("/acquisition/VoltageClampSeries")
    if f.attributes(f.messages(series)).get("neurodata_type") != "VoltageClampSeries":
        raise ValueError("neurodata_type")
    info = f.dataset(f.resolve("/acquisition/VoltageClampSeries/data"))
    dt = bytes(info["datatype"])
    if dt[:20] != F64LE or any(dt[20:]):
        raise ValueError(f"datatype {dt.hex()}")
    if len(info["shape"]) != 1 or info["layout_class"] != 1 or info["filters"]:
        raise ValueError("data not 1-D contiguous unfiltered")
    n = info["shape"][0]
    if n <= 0 or info["contiguous_size"] != 8 * n or info["contiguous_address"] + 8 * n > len(payload):
        raise ValueError("data span")
    a = info["attributes"]
    if (a.get("unit"), a.get("conversion"), a.get("offset", 0.0)) != ("amperes", 1.0, 0.0):
        raise ValueError(f"data attributes {a}")
    st = f.dataset(f.resolve("/acquisition/VoltageClampSeries/starting_time"))
    if st["shape"] != () or bytes(st["datatype"])[:20] != F64LE:
        raise ValueError("starting_time")
    return info["contiguous_address"], n


def policy(raw: bytes) -> tuple[str, dict]:
    values = [t[0] for t in struct.iter_unpack("<d", raw)]
    n = len(values)
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    st: dict = {"value_count": n, "distinct_values": len(counts), "sha256": hashlib.sha256(raw).hexdigest(),
                "head_sha256": hashlib.sha256(raw[:EDGE]).hexdigest(),
                "tail_sha256": hashlib.sha256(raw[-EDGE:]).hexdigest()}
    if n < 60_000:
        return f"short {n}", st
    if any(math.isnan(v) or math.isinf(v) for v in counts):
        return "non-finite", st
    lo, hi = min(counts), max(counts)
    top = max(counts.values())
    f32 = 0
    for v, c in counts.items():
        if struct.unpack("<f", struct.pack("<f", v))[0] == v:
            f32 += c
    st.update({"min": lo, "max": hi, "top_count": top, "float32_exact_values": f32,
               "repeated_consecutive_values": sum(values[i] == values[i - 1] for i in range(1, n))})
    if not (-1e-7 < lo and hi < 1e-7):
        return "range", st
    if len(counts) < 256 or 2 * top > n:
        return "degenerate", st
    if 2 * len(counts) > n:
        return "too many distinct values for an ADC lattice", st
    ordered = sorted(counts)
    gmin = min(b - a for a, b in zip(ordered, ordered[1:]))
    k_span = round((hi - lo) / gmin)
    step = (hi - lo) / k_span
    st.update({"step": step, "code_span": k_span})
    if not 1e-17 <= step <= 1e-12:
        return "implausible step", st
    on = 0
    for v, c in counts.items():
        q = (v - lo) / step
        if abs(q - math.floor(q + 0.5)) < 1e-3:
            on += c
    st["lattice_share"] = on / n
    if 100 * on < 99 * n:
        return "off-lattice", st
    if 100 * f32 > n:
        return "float32-exact", st
    return "", st


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root, recipe = Path(args.data_root), Path(args.recipe_dir)
    with open(recipe / "assets.tsv", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != ASSET_ROWS:
        die(f"assets.tsv has {len(rows)} rows")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_label = {Path(r["sample_path"]).stem: r for r in index}
    if len(by_label) != len(index):
        die("duplicate sample paths in index")
    kept_labels, seen = [], {}
    for row in rows:
        path = root / "downloads" / DATASET_ID / "assets" / f"{row['label']}.nwb"
        payload = path.read_bytes()
        if len(payload) != int(row["size_bytes"]) or hashlib.sha256(payload).hexdigest() != row["sha256"]:
            die(f"{path.name}: size/sha256 differ from assets.tsv")
        try:
            address, n = walk(payload)
        except ValueError as exc:
            die(f"{path.name}: {exc}")
        raw = payload[address: address + 8 * n]
        reason, st = policy(raw)
        if not reason:
            for key in ("sha256", "head_sha256", "tail_sha256"):
                if st[key] in seen:
                    reason = f"duplicate ({key}) of {seen[st[key]]}"
            if not reason:
                for key in ("sha256", "head_sha256", "tail_sha256"):
                    seen[st[key]] = row["label"]
        label = row["label"]
        if reason:
            if label in by_label:
                die(f"{label} should be excluded ({reason}) but is indexed")
            continue
        kept_labels.append(label)
        rec = by_label.get(label)
        if rec is None:
            die(f"{label} passes the policy but is missing from the index")
        sample = root / rec["sample_path"]
        data = sample.read_bytes()
        if data != raw:
            die(f"{label}: sample bytes differ from the source span")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                  "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                  "sample_size_bytes": 8 * n, "value_count": n, "asset_id": row["asset_id"],
                  "source_path": row["path"], "recording": row["recording"],
                  "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{label}.bin",
                  "min": st["min"], "max": st["max"], "distinct_values": st["distinct_values"],
                  "top_count": st["top_count"], "float32_exact_values": st["float32_exact_values"],
                  "repeated_consecutive_values": st["repeated_consecutive_values"], "sha256": st["sha256"],
                  "code_span": st["code_span"]}
        for key, value in expect.items():
            if rec.get(key) != value:
                die(f"{label}: index {key}={rec.get(key)!r} != recomputed {value!r}")
        if abs(rec["lattice_step_a"] / st["step"] - 1) > 1e-6:
            die(f"{label}: lattice step {rec['lattice_step_a']} vs smallest-gap step {st['step']}")
        if abs(rec["lattice_share"] - st["lattice_share"]) > 1e-9:
            die(f"{label}: lattice share {rec['lattice_share']} vs {st['lattice_share']}")
    if set(kept_labels) != set(by_label):
        die(f"index labels differ from re-derived kept set: extra {sorted(set(by_label) - set(kept_labels))}")
    if len(kept_labels) < MIN_KEPT:
        die(f"only {len(kept_labels)} recordings kept")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(f"{x}.bin" for x in kept_labels):
        die("sample directory holds unexpected files")
    total = sum(r["sample_size_bytes"] for r in index)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        die("manifest series missing")
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']}"
            f" != realized {len(index)}/{total}")
    print(f"verify ok: {len(index)} samples, {total} bytes, {len(rows) - len(index)} files excluded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
