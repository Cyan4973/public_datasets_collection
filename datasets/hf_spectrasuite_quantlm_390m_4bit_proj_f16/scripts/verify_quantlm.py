#!/usr/bin/env python3
"""Independent verification of hf_spectrasuite_quantlm_390m_4bit_proj_f16.

Re-parses the downloaded safetensors header with its own code, re-derives the
expected 168 projection tensors, and for every sample checks: byte identity
with the downloaded tensor range, sha256 against the index, NaN/Inf absence,
the 4-bit group-128 structure (<= 16 distinct words per 128-word run along the
input dimension; >= 99.9% of groups on an integer lattice, recomputed with a
different step estimator than the builder: max|v| / c for c = 1..8), index
fields (min/max and zero counts recomputed from the stored binary16 words),
non-degeneracy, and manifest totals.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_spectrasuite_quantlm_390m_4bit_proj_f16"
SERIES_ID = "quantlm_390m_4bit_g128_proj_weight_f16"
FILE_BYTES = 784_984_216
G = 128

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"FAIL: {msg}", file=sys.stderr)


def to_float(word: int) -> float:
    return struct.unpack("<e", word.to_bytes(2, "little"))[0]


def on_grid(vals: list[float]) -> bool:
    if not all(math.isfinite(v) for v in vals):
        return False
    top = max(abs(v) for v in vals)
    if top == 0.0:
        return True
    for c in range(1, 9):
        step = top / c
        if all(abs(v / step - round(v / step)) <= 0.02 for v in vals):
            return True
    return False


def expected_tensors(header_file: Path) -> dict[str, dict]:
    raw = header_file.read_bytes()
    hlen = int.from_bytes(raw[:8], "little")
    if 8 + hlen != len(raw):
        raise SystemExit("FATAL: header file length mismatch")
    meta = json.loads(raw[8:])
    meta.pop("__metadata__", None)
    out = {}
    for name, info in meta.items():
        parts = name.split(".")
        # model.layers.<L>.<self_attn|mlp>.<x>_proj.weight
        if len(parts) == 6 and parts[0] == "model" and parts[1] == "layers" and parts[4].endswith("_proj") and parts[5] == "weight":
            layer = int(parts[2])
            b, e = info["data_offsets"]
            rows, cols = info["shape"]
            if info["dtype"] != "F16" or e - b != rows * cols * 2 or cols % G:
                raise SystemExit(f"FATAL: {name} dtype/size/shape inconsistent")
            out[f"layer{layer:02d}_{parts[4]}.f16"] = {"name": name, "shape": [rows, cols], "size": e - b}
    if 8 + hlen + max(i["data_offsets"][1] for i in meta.values()) != FILE_BYTES:
        raise SystemExit("FATAL: header does not span the pinned file size")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    samples = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    expected = expected_tensors(dl / "safetensors_header.bin")
    if len(expected) != 168:
        fail(f"expected 168 projection tensors in header, found {len(expected)}")

    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_file = {Path(r["sample_path"]).name: r for r in rows}
    on_disk = sorted(p.name for p in samples.iterdir())
    if sorted(expected) != on_disk:
        fail(f"sample files {len(on_disk)} do not match the 168 expected tensors")
    if sorted(by_file) != sorted(expected) or len(rows) != len(by_file):
        fail("index rows do not match the expected tensors one-to-one")

    total_bytes = 0
    total_values = 0
    total_groups = 0
    total_on_grid = 0
    hashes = set()
    n_hashed = 0
    for fname in sorted(expected):
        exp = expected[fname]
        row = by_file.get(fname)
        path = samples / fname
        src = dl / "tensors" / fname
        if row is None or not path.exists():
            continue
        data = path.read_bytes()
        numel = exp["size"] // 2
        checks = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "float",
            "bit_width": 16,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": exp["size"],
            "value_count": numel,
            "source_field": exp["name"],
            "shape": exp["shape"],
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{fname}: index {k}={row.get(k)!r} expected {v!r}")
        if len(data) != exp["size"]:
            fail(f"{fname}: size {len(data)} != {exp['size']}")
            continue
        if data != src.read_bytes():
            fail(f"{fname}: sample bytes differ from the downloaded tensor range")
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest != row.get("sha256"):
            fail(f"{fname}: sha256 differs from index")
        hashes.add(digest)
        n_hashed += 1
        words = memoryview(data).cast("H") if sys.byteorder == "little" else None
        if words is None:
            raise SystemExit("FATAL: big-endian host not supported by verifier")
        counts: dict[int, int] = {}
        too_many = 0
        grid_ok = 0
        cache: dict[int, float] = {}
        for g in range(0, numel, G):
            grp = set(words[g:g + G])
            if len(grp) > 16:
                too_many += 1
            vals = []
            for w in grp:
                f = cache.get(w)
                if f is None:
                    f = cache[w] = to_float(w)
                vals.append(f)
            if on_grid(vals):
                grid_ok += 1
        # word histogram (independent of the group loop)
        for w in words:
            counts[w] = counts.get(w, 0) + 1
        n_groups = numel // G
        if too_many:
            fail(f"{fname}: {too_many} groups of {G} have more than 16 distinct words")
        if grid_ok < 0.999 * n_groups:
            fail(f"{fname}: only {grid_ok}/{n_groups} groups on an integer grid")
        vals_all = [to_float(w) for w in counts]
        if any(math.isnan(v) or math.isinf(v) for v in vals_all):
            fail(f"{fname}: NaN/Inf present")
        if len(counts) <= 16:
            fail(f"{fname}: degenerate tensor with {len(counts)} distinct words")
        if sum(counts.values()) != numel:
            fail(f"{fname}: value count mismatch")
        if row.get("min_value") != min(vals_all) or row.get("max_value") != max(vals_all):
            fail(f"{fname}: index min/max {row.get('min_value')}/{row.get('max_value')} != stored {min(vals_all)}/{max(vals_all)}")
        if row.get("count_pos_zero") != counts.get(0, 0) or row.get("count_neg_zero") != counts.get(0x8000, 0):
            fail(f"{fname}: index zero counts differ from recount")
        if row.get("distinct_words") != len(counts):
            fail(f"{fname}: index distinct_words differs from recount")
        if max(counts.values()) / numel >= 0.8:
            fail(f"{fname}: one word fills >= 80% of the tensor")
        total_groups += n_groups
        total_on_grid += grid_ok
        total_bytes += len(data)
        total_values += numel

    if len(hashes) != n_hashed:
        fail("duplicate sample contents detected")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    else:
        if prim[0]["sample_count"] != len(rows):
            fail(f"manifest sample_count {prim[0]['sample_count']} != {len(rows)}")
        if prim[0]["total_size_bytes"] != total_bytes:
            fail(f"manifest total_size_bytes {prim[0]['total_size_bytes']} != {total_bytes}")
        if prim[0].get("float_format") != "ieee754":
            fail("manifest float_format must be ieee754")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")

    print(
        f"samples={len(rows)} bytes={total_bytes} values={total_values} groups={total_groups} "
        f"on_integer_grid={total_on_grid}"
    )
    if failures:
        raise SystemExit(f"verify failed with {len(failures)} problem(s)")
    print("verify ok")


if __name__ == "__main__":
    main()
