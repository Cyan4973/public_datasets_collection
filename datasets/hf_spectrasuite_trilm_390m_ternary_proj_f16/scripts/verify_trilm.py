#!/usr/bin/env python3
"""Independent verification of hf_spectrasuite_trilm_390m_ternary_proj_f16.

Re-parses the downloaded safetensors header with its own code, re-derives the
expected 168 projection tensors, and for every sample checks: byte identity
with the downloaded tensor range, sha256 against the index, the
{+s, -s, +0, -0} lattice with the pinned per-tensor scale, NaN/Inf absence,
index fields (min/max from the stored binary16 words), and manifest totals.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "hf_spectrasuite_trilm_390m_ternary_proj_f16"
SERIES_ID = "trilm_390m_ternary_proj_weight_f16"
FILE_BYTES = 784_984_216
CHUNK = 1 << 22

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"FAIL: {msg}", file=sys.stderr)


def half(word: int) -> float:
    return struct.unpack("<e", word.to_bytes(2, "little"))[0]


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
            if info["dtype"] != "F16" or e - b != rows * cols * 2:
                raise SystemExit(f"FATAL: {name} dtype/size inconsistent")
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

    pins = {}
    with (recipe / "scripts" / "scale_pins.tsv").open() as fh:
        next(fh)
        for line in fh:
            name, shape, word, value = line.rstrip("\n").split("\t")
            w = int(word, 16)
            if half(w) != float(value):
                fail(f"pin table value mismatch for {name}")
            pins[name] = w

    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_file = {Path(r["sample_path"]).name: r for r in rows}
    on_disk = sorted(p.name for p in samples.iterdir())
    if sorted(expected) != on_disk:
        fail(f"sample files {len(on_disk)} do not match the 168 expected tensors")
    if sorted(by_file) != sorted(expected) or len(rows) != len(by_file):
        fail("index rows do not match the expected tensors one-to-one")

    total_bytes = 0
    total_values = 0
    scale_words = set()
    zero_neg = zero_pos = 0
    max_fill = 0.0
    for fname in sorted(expected):
        exp = expected[fname]
        row = by_file.get(fname)
        path = samples / fname
        src = dl / "tensors" / fname
        if row is None or not path.exists():
            continue
        s = pins[exp["name"]]
        size = path.stat().st_size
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
        if size != exp["size"]:
            fail(f"{fname}: size {size} != {exp['size']}")
            continue
        h_out = hashlib.sha256()
        h_src = hashlib.sha256()
        hist: dict[int, int] = {}
        mismatch = False
        with path.open("rb") as fo, src.open("rb") as fs:
            while True:
                a = fo.read(CHUNK)
                b = fs.read(CHUNK)
                if a != b:
                    fail(f"{fname}: sample bytes differ from the downloaded tensor range")
                    mismatch = True
                    break
                if not a:
                    break
                h_out.update(a)
                h_src.update(b)
                words = array("H", a)
                if sys.byteorder != "little":
                    words.byteswap()
                for w in set(words):
                    hist[w] = hist.get(w, 0) + words.count(w)
        if mismatch:
            continue
        if h_out.hexdigest() != row.get("sha256"):
            fail(f"{fname}: sha256 differs from index")
        lattice = {0x0000, 0x8000, s, s ^ 0x8000}
        extra = set(hist) - lattice
        if extra:
            fail(f"{fname}: {len(extra)} words outside {{±s,±0}}, e.g. 0x{min(extra):04x}")
            continue
        vals = [half(w) for w in hist]
        if any(math.isnan(v) or math.isinf(v) for v in vals):
            fail(f"{fname}: NaN/Inf present")
        if len(hist) < 3 or s not in hist or (s ^ 0x8000) not in hist:
            fail(f"{fname}: degenerate lattice {sorted(hist)}")
        if sum(hist.values()) != numel:
            fail(f"{fname}: value count mismatch")
        if row.get("min_value") != min(vals) or row.get("max_value") != max(vals):
            fail(f"{fname}: index min/max {row.get('min_value')}/{row.get('max_value')} != stored {min(vals)}/{max(vals)}")
        if row.get("scale_word") != f"0x{s:04x}" or row.get("count_neg_zero") != hist.get(0x8000, 0) or row.get("count_pos_zero") != hist.get(0, 0):
            fail(f"{fname}: index scale/zero counts differ from recount")
        fill = max(hist.values()) / numel
        max_fill = max(max_fill, fill)
        scale_words.add(s)
        zero_neg += hist.get(0x8000, 0)
        zero_pos += hist.get(0, 0)
        total_bytes += size
        total_values += numel

    if len(scale_words) < 2:
        fail("all tensors share one scale; recipe output is degenerate")
    if zero_neg == 0 or zero_pos == 0:
        fail("signed-zero class missing from the whole output; -0.0 was likely canonicalised")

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

    if max_fill >= 0.8:
        print(f"WARNING: one word fills {max_fill:.3f} of some tensor", file=sys.stderr)
    print(
        f"samples={len(rows)} bytes={total_bytes} values={total_values} distinct_scales={len(scale_words)} "
        f"neg_zero={zero_neg} pos_zero={zero_pos} max_single_word_fraction={max_fill:.4f}"
    )
    if failures:
        raise SystemExit(f"verify failed with {len(failures)} problem(s)")
    print("verify ok")


if __name__ == "__main__":
    main()
