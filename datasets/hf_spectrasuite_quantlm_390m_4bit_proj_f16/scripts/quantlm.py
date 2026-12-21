#!/usr/bin/env python3
"""Plan, validate and build the SpectraSuite QuantLM 390M 4-bit Unpacked projection tensors.

Pure standard library. Subcommands:
  plan      parse the pinned safetensors header and print the byte ranges of the
            168 '*_proj.weight' tensors (TSV: name, abs_start, abs_end_incl,
            size, relpath)
  validate  check every fetched tensor file: exact byte count prod(shape)*2,
            finite binary16 only, and the 4-bit group-128 lattice (every run of
            128 consecutive words along the input dimension has <= 16 distinct
            words; >= 99.9% of groups are integer multiples |k| <= 8 of one step)
  build     write each tensor's stored little-endian binary16 words unchanged as
            one sample, plus samples.jsonl and ingest_stats.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_spectrasuite_quantlm_390m_4bit_proj_f16"
SERIES_ID = "quantlm_390m_4bit_g128_proj_weight_f16"
FILE_BYTES = 784_984_216
HEADER_LEN = 24_720
N_TENSORS = 219
N_LAYERS = 24
GROUP = 128
MAX_LEVELS = 16
MAX_CODE = 8
TOL = 0.02
MIN_CONFORMING = 0.999
PROJ = [
    "self_attn.q_proj",
    "self_attn.k_proj",
    "self_attn.v_proj",
    "self_attn.o_proj",
    "mlp.gate_proj",
    "mlp.up_proj",
    "mlp.down_proj",
]
SHAPES = {
    "self_attn.q_proj": [1024, 1024],
    "self_attn.k_proj": [1024, 1024],
    "self_attn.v_proj": [1024, 1024],
    "self_attn.o_proj": [1024, 1024],
    "mlp.gate_proj": [2560, 1024],
    "mlp.up_proj": [2560, 1024],
    "mlp.down_proj": [1024, 2560],
}
EXPECTED_TOTAL_BYTES = 578_813_952
HALF = struct.unpack("<65536e", array("H", range(65536)).tobytes())


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def selected_keys() -> list[tuple[int, str, str]]:
    return [(layer, proj, f"model.layers.{layer}.{proj}.weight") for layer in range(N_LAYERS) for proj in PROJ]


def rel_name(layer: int, proj: str) -> str:
    return f"layer{layer:02d}_{proj.split('.')[-1]}.f16"


def parse_header(path: Path) -> tuple[int, dict]:
    raw = path.read_bytes()
    if len(raw) < 8:
        die("header file too short")
    n = struct.unpack("<Q", raw[:8])[0]
    if n != HEADER_LEN or len(raw) != 8 + n:
        die(f"header length {n} (file {len(raw)} bytes) != pinned {HEADER_LEN}")
    header = json.loads(raw[8:8 + n].decode("utf-8"))
    header.pop("__metadata__", None)
    if len(header) != N_TENSORS:
        die(f"{len(header)} tensors != {N_TENSORS}")
    end = 0
    for name, info in header.items():
        if info.get("dtype") != "F16":
            die(f"{name}: dtype {info.get('dtype')} is not F16")
        end = max(end, info["data_offsets"][1])
    if 8 + n + end != FILE_BYTES:
        die(f"header data end {8 + n + end} != file size {FILE_BYTES}")
    return n, header


def plan(header_path: Path) -> list[dict]:
    n, header = parse_header(header_path)
    rows = []
    for layer, proj, key in selected_keys():
        info = header.get(key)
        if info is None:
            die(f"missing tensor {key}")
        if info["shape"] != SHAPES[proj]:
            die(f"{key}: shape {info['shape']} != {SHAPES[proj]}")
        if info["shape"][1] % GROUP:
            die(f"{key}: in_features {info['shape'][1]} is not a multiple of {GROUP}")
        begin, end = info["data_offsets"]
        size = end - begin
        numel = info["shape"][0] * info["shape"][1]
        if size != numel * 2:
            die(f"{key}: byte count {size} != prod(shape)*2 = {numel * 2}")
        rows.append(
            {
                "name": key,
                "layer": layer,
                "proj": proj,
                "shape": info["shape"],
                "abs_start": 8 + n + begin,
                "abs_end": 8 + n + end - 1,
                "size": size,
                "rel": rel_name(layer, proj),
            }
        )
    total = sum(r["size"] for r in rows)
    if total != EXPECTED_TOTAL_BYTES:
        die(f"planned bytes {total} != {EXPECTED_TOTAL_BYTES}")
    return rows


def group_on_lattice(vals: list[float]) -> bool:
    """True if all values are k*step, |k| <= MAX_CODE, for one step.

    The step is taken as min|v|/m for m = 1..MAX_CODE (the smallest nonzero
    code in a group need not be +-1)."""
    nz = [abs(v) for v in vals if v != 0.0]
    if not nz:
        return True
    dmin = min(nz)
    for m in range(1, MAX_CODE + 1):
        d = dmin / m
        ok = True
        for v in vals:
            r = v / d
            k = round(r)
            if abs(k) > MAX_CODE or abs(r - k) > TOL:
                ok = False
                break
        if ok:
            return True
    return False


def analyze(path: Path, expected_size: int) -> dict:
    """Read one tensor file and check the group-128 4-bit lattice. Fatal on violation."""
    raw = path.read_bytes()
    if len(raw) != expected_size:
        die(f"{path.name}: {len(raw)} bytes != expected {expected_size}")
    arr = array("H")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    hist = Counter(arr)
    bad = [w for w in hist if (w & 0x7C00) == 0x7C00]
    if bad:
        die(f"{path.name}: NaN/Inf words present, e.g. 0x{bad[0]:04x}")
    n = len(arr)
    if n % GROUP:
        die(f"{path.name}: {n} values not a multiple of {GROUP}")
    n_groups = n // GROUP
    level_hist = [0] * (MAX_LEVELS + 1)
    conforming = 0
    with_zero = 0
    for g in range(0, n, GROUP):
        words = set(arr[g:g + GROUP])
        lv = len(words)
        if lv > MAX_LEVELS:
            die(f"{path.name}: group at value {g} has {lv} distinct words (> {MAX_LEVELS})")
        level_hist[lv] += 1
        if 0 in words or 0x8000 in words:
            with_zero += 1
        if group_on_lattice([HALF[w] for w in words]):
            conforming += 1
    if conforming < MIN_CONFORMING * n_groups:
        die(f"{path.name}: only {conforming}/{n_groups} groups are on an integer lattice |k|<={MAX_CODE}")
    if len(hist) <= MAX_LEVELS:
        die(f"{path.name}: only {len(hist)} distinct words in the whole tensor; not group-wise scaled")
    # misalignment control: windows shifted by half a group should exceed 16 levels
    shifted_max = max(len(set(arr[g:g + GROUP])) for g in range(GROUP // 2, min(n - GROUP, 512 * GROUP), GROUP))
    vals = [HALF[w] for w in hist]
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "value_count": n,
        "distinct_words": len(hist),
        "min_value": min(vals),
        "max_value": max(vals),
        "count_pos_zero": hist.get(0, 0),
        "count_neg_zero": hist.get(0x8000, 0),
        "max_single_word_fraction": max(hist.values()) / n,
        "groups": n_groups,
        "groups_lattice_conforming": conforming,
        "groups_with_zero": with_zero,
        "group_levels_hist": level_hist,
        "group_levels_mean": sum(i * c for i, c in enumerate(level_hist)) / n_groups,
        "group_levels_max": max(i for i, c in enumerate(level_hist) if c),
        "shifted_half_group_levels_max": shifted_max,
    }


def cmd_plan(args: argparse.Namespace) -> None:
    for r in plan(Path(args.header)):
        print(f"{r['name']}\t{r['abs_start']}\t{r['abs_end']}\t{r['size']}\t{r['rel']}")


def cmd_validate(args: argparse.Namespace) -> None:
    dl = Path(args.download_dir)
    rows = plan(dl / "safetensors_header.bin")
    total = 0
    for r in rows:
        a = analyze(dl / "tensors" / r["rel"], r["size"])
        total += r["size"]
        print(
            f"ok {r['name']} distinct={a['distinct_words']} levels_mean={a['group_levels_mean']:.2f} "
            f"levels_max={a['group_levels_max']} lattice={a['groups_lattice_conforming']}/{a['groups']} "
            f"zero_frac={(a['count_pos_zero'] + a['count_neg_zero']) / a['value_count']:.4f} "
            f"range=[{a['min_value']:.5g},{a['max_value']:.5g}] shifted_max={a['shifted_half_group_levels_max']}"
        )
    print(f"validated {len(rows)} tensors, {total} bytes")


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    dl = Path(args.download_dir)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    rows = plan(dl / "safetensors_header.bin")
    for p in (samples_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.f16*"):
        old.unlink()
    index_rows = []
    agg_levels = [0] * (MAX_LEVELS + 1)
    agg = {"values": 0, "pos_zero": 0, "neg_zero": 0, "groups": 0, "conforming": 0, "with_zero": 0}
    for r in rows:
        src = dl / "tensors" / r["rel"]
        a = analyze(src, r["size"])
        out = samples_dir / r["rel"]
        tmp = out.with_suffix(".f16.tmp")
        tmp.write_bytes(src.read_bytes())  # stored LE binary16 words, unchanged
        tmp.replace(out)
        for i, c in enumerate(a["group_levels_hist"]):
            agg_levels[i] += c
        agg["values"] += a["value_count"]
        agg["pos_zero"] += a["count_pos_zero"]
        agg["neg_zero"] += a["count_neg_zero"]
        agg["groups"] += a["groups"]
        agg["conforming"] += a["groups_lattice_conforming"]
        agg["with_zero"] += a["groups_with_zero"]
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 16,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": r["size"],
                "value_count": a["value_count"],
                "shape": r["shape"],
                "source_field": r["name"],
                "layer": r["layer"],
                "projection": r["proj"],
                "sha256": a["sha256"],
                "min_value": a["min_value"],
                "max_value": a["max_value"],
                "distinct_words": a["distinct_words"],
                "count_pos_zero": a["count_pos_zero"],
                "count_neg_zero": a["count_neg_zero"],
                "max_single_word_fraction": round(a["max_single_word_fraction"], 6),
                "quant_group_size": GROUP,
                "groups": a["groups"],
                "groups_lattice_conforming": a["groups_lattice_conforming"],
                "groups_with_zero": a["groups_with_zero"],
                "group_levels_mean": round(a["group_levels_mean"], 4),
                "group_levels_max": a["group_levels_max"],
            }
        )
        print(
            f"wrote {out.name} distinct={a['distinct_words']} levels_mean={a['group_levels_mean']:.2f} "
            f"lattice={a['groups_lattice_conforming']}/{a['groups']}"
        )
    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp_index.replace(index_path)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": agg["values"],
        "zero_fraction": round((agg["pos_zero"] + agg["neg_zero"]) / agg["values"], 6),
        "pos_zero": agg["pos_zero"],
        "neg_zero": agg["neg_zero"],
        "groups": agg["groups"],
        "groups_lattice_conforming": agg["conforming"],
        "groups_with_zero": agg["with_zero"],
        "group_levels_hist": {str(i): c for i, c in enumerate(agg_levels) if c},
        "group_levels_mean": round(sum(i * c for i, c in enumerate(agg_levels)) / agg["groups"], 4),
        "distinct_words_per_tensor": {
            "min": min(r["distinct_words"] for r in index_rows),
            "max": max(r["distinct_words"] for r in index_rows),
        },
        "max_single_word_fraction_any_tensor": max(r["max_single_word_fraction"] for r in index_rows),
        "value_range": [min(r["min_value"] for r in index_rows), max(r["max_value"] for r in index_rows)],
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n")
    print(
        f"built {stats['sample_count']} samples, {stats['total_size_bytes']} bytes, "
        f"levels_mean {stats['group_levels_mean']}, zero_fraction {stats['zero_fraction']}, "
        f"lattice {agg['conforming']}/{agg['groups']}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--header", required=True)
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("validate")
    p.add_argument("--download-dir", required=True)
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.set_defaults(func=cmd_build)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
