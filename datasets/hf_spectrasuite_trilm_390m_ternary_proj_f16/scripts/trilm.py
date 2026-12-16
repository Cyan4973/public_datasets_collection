#!/usr/bin/env python3
"""Plan, validate and build the SpectraSuite TriLM 390M Unpacked projection tensors.

Pure standard library. Subcommands:
  plan      parse the pinned safetensors header and print the byte ranges of the
            168 '*_proj.weight' tensors (TSV: name, abs_start, abs_end_incl,
            size, relpath)
  validate  check every fetched tensor file: exact byte count prod(shape)*2 and
            the ternary-unpacked lattice {+s, -s, +0, -0} with the pinned s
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
from pathlib import Path

DATASET_ID = "hf_spectrasuite_trilm_390m_ternary_proj_f16"
SERIES_ID = "trilm_390m_ternary_proj_weight_f16"
FILE_BYTES = 784_984_216
HEADER_LEN = 24_720
N_TENSORS = 219
N_LAYERS = 24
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
CHUNK = 1 << 22  # bytes, even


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


def load_pins(path: Path) -> dict[str, int]:
    pins = {}
    with path.open() as fh:
        next(fh)
        for line in fh:
            name, _shape, word, _value = line.rstrip("\n").split("\t")
            pins[name] = int(word, 16)
    if len(pins) != N_LAYERS * len(PROJ):
        die(f"scale pin table has {len(pins)} rows")
    return pins


def f16(word: int) -> float:
    return struct.unpack("<e", struct.pack("<H", word))[0]


def lattice_counts(path: Path, expected_size: int, scale_word: int) -> dict:
    """Return per-word counts after checking the {+s,-s,+0,-0} lattice."""
    size = path.stat().st_size
    if size != expected_size:
        die(f"{path.name}: {size} bytes != expected {expected_size}")
    if not (0 < scale_word < 0x7C00):
        die(f"{path.name}: pinned scale word 0x{scale_word:04x} is not a positive finite binary16")
    allowed = {0x0000, 0x8000, scale_word, scale_word | 0x8000}
    counts = {w: 0 for w in sorted(allowed)}
    sha = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(CHUNK)
            if not buf:
                break
            sha.update(buf)
            arr = array("H")
            arr.frombytes(buf)
            if sys.byteorder != "little":
                arr.byteswap()
            words = set(arr)
            bad = words - allowed
            if bad:
                sample = ", ".join(f"0x{w:04x}" for w in sorted(bad)[:8])
                die(f"{path.name}: {len(bad)}+ words outside lattice {{±s,±0}} (s=0x{scale_word:04x}): {sample}")
            for w in words:
                counts[w] += arr.count(w)
    present = [w for w, c in counts.items() if c]
    if len(present) < 3:
        die(f"{path.name}: only {len(present)} distinct words; degenerate tensor")
    if counts[scale_word] == 0 or counts[scale_word | 0x8000] == 0:
        die(f"{path.name}: +s and -s must both occur")
    if sum(counts.values()) * 2 != expected_size:
        die(f"{path.name}: count mismatch")
    return {"counts": counts, "sha256": sha.hexdigest()}


def cmd_plan(args: argparse.Namespace) -> None:
    for r in plan(Path(args.header)):
        print(f"{r['name']}\t{r['abs_start']}\t{r['abs_end']}\t{r['size']}\t{r['rel']}")


def cmd_validate(args: argparse.Namespace) -> None:
    dl = Path(args.download_dir)
    rows = plan(dl / "safetensors_header.bin")
    pins = load_pins(Path(args.pins))
    total = 0
    for r in rows:
        res = lattice_counts(dl / "tensors" / r["rel"], r["size"], pins[r["name"]])
        total += r["size"]
        c = res["counts"]
        s = pins[r["name"]]
        print(
            f"ok {r['name']} s=0x{s:04x} ({f16(s):.6g}) +s={c[s]} -s={c[s | 0x8000]} +0={c[0]} -0={c[0x8000]}"
        )
    print(f"validated {len(rows)} tensors, {total} bytes")


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    dl = Path(args.download_dir)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    rows = plan(dl / "safetensors_header.bin")
    pins = load_pins(Path(args.pins))
    for p in (samples_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.f16"):
        old.unlink()
    index_rows = []
    agg = {"+s": 0, "-s": 0, "+0": 0, "-0": 0}
    max_fill = 0.0
    for r in rows:
        src = dl / "tensors" / r["rel"]
        s = pins[r["name"]]
        res = lattice_counts(src, r["size"], s)
        c = res["counts"]
        out = samples_dir / r["rel"]
        tmp = out.with_suffix(".f16.tmp")
        with src.open("rb") as fi, tmp.open("wb") as fo:
            while True:
                buf = fi.read(CHUNK)
                if not buf:
                    break
                fo.write(buf)  # stored LE binary16 words, unchanged
        tmp.replace(out)
        numel = r["size"] // 2
        present = [w for w in (s | 0x8000, 0x8000, 0x0000, s) if c[w]]
        values = [f16(w) for w in present]
        fill = max(c.values()) / numel
        max_fill = max(max_fill, fill)
        agg["+s"] += c[s]
        agg["-s"] += c[s | 0x8000]
        agg["+0"] += c[0]
        agg["-0"] += c[0x8000]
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
                "value_count": numel,
                "shape": r["shape"],
                "source_field": r["name"],
                "layer": r["layer"],
                "projection": r["proj"],
                "sha256": res["sha256"],
                "min_value": min(values),
                "max_value": max(values),
                "distinct_words": len(present),
                "scale_word": f"0x{s:04x}",
                "scale_value": f16(s),
                "count_pos_scale": c[s],
                "count_neg_scale": c[s | 0x8000],
                "count_pos_zero": c[0],
                "count_neg_zero": c[0x8000],
                "max_single_word_fraction": round(fill, 6),
            }
        )
        print(f"wrote {out.name} s=0x{s:04x} fill_max={fill:.3f}")
    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp_index.replace(index_path)
    total_values = sum(agg.values())
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": total_values,
        "word_class_counts": agg,
        "word_class_fractions": {k: round(v / total_values, 6) for k, v in agg.items()},
        "max_single_word_fraction_any_tensor": round(max_fill, 6),
        "distinct_scale_words": len({r["scale_word"] for r in index_rows}),
        "scales": [
            {"tensor": r["source_field"], "scale_word": r["scale_word"], "scale_value": r["scale_value"]}
            for r in index_rows
        ],
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n")
    print(
        f"built {stats['sample_count']} samples, {stats['total_size_bytes']} bytes, "
        f"fractions {stats['word_class_fractions']}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--header", required=True)
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("validate")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--pins", required=True)
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--pins", required=True)
    p.set_defaults(func=cmd_build)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
