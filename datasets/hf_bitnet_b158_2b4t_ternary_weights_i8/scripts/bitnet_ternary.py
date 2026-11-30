#!/usr/bin/env python3
"""BitNet b1.58 2B4T ternary weight recipe helper (pure standard library).

Subcommands:
  plan      parse the pinned safetensors header and write the tensor plan TSV
  validate  semantically validate downloaded packed tensors, write inventory
  selftest  check the unpacker against synthetic packed arrays
  build     unpack every planned tensor to signed int8 samples plus index

Unpacking follows transformers.integrations.bitnet.unpack_weights exactly:
for a packed uint8 tensor of shape [R, C] the unpacked int8 tensor has shape
[4R, C]; row block i (rows i*R .. (i+1)*R-1) equals ((packed >> 2i) & 3) - 1.
Because both arrays are C-order, row block i is simply the R*C packed bytes
mapped through a 256-entry table, and the output is the four blocks in order.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import statistics
import struct
import sys
from pathlib import Path

DATASET_ID = "hf_bitnet_b158_2b4t_ternary_weights_i8"
REVISION = "04c3b9ad9361b824064a1f25ea60a8be9599b127"
HEADER_LEN = 61000
NUM_LAYERS = 30
LAYER_STRIDE = 4
SELECTED_LAYERS = list(range(0, NUM_LAYERS, LAYER_STRIDE))  # 0,4,...,28
ATTN = ("q_proj", "k_proj", "v_proj", "o_proj")
MLP = ("gate_proj", "up_proj", "down_proj")
SERIES = {
    "self_attn": "bitnet_attn_proj_ternary_i8",
    "mlp": "bitnet_mlp_proj_ternary_i8",
}
# Expected packed shapes [R, C] from config.json (hidden 2560, intermediate
# 6912, 20 heads, 5 KV heads, head_dim 128).
EXPECTED_PACKED = {
    "q_proj": (640, 2560),
    "k_proj": (160, 2560),
    "v_proj": (160, 2560),
    "o_proj": (640, 2560),
    "gate_proj": (1728, 2560),
    "up_proj": (1728, 2560),
    "down_proj": (640, 6912),
}
MAX_PRIMARY_BYTES = 1_000_000_000

# Unpack tables: byte -> int8 value (two's complement byte) of 2-bit field i.
UNPACK_TABLES = [
    bytes(((((b >> (2 * i)) & 3) - 1) & 0xFF) for b in range(256)) for i in range(4)
]
# Bytes whose four 2-bit fields are all in {0,1,2}: 3**4 = 81 values.
VALID_PACKED = bytes(
    b for b in range(256) if all(((b >> (2 * i)) & 3) != 3 for i in range(4))
)
assert len(VALID_PACKED) == 81


def module_tensors() -> list[tuple[int, str, str]]:
    out = []
    for layer in SELECTED_LAYERS:
        for proj in ATTN:
            out.append((layer, "self_attn", proj))
        for proj in MLP:
            out.append((layer, "mlp", proj))
    return out


def tensor_name(layer: int, module: str, proj: str) -> str:
    return f"model.layers.{layer}.{module}.{proj}.weight"


def read_header(path: Path) -> tuple[int, dict]:
    raw = path.read_bytes()
    if len(raw) != 8 + HEADER_LEN:
        raise SystemExit(f"header file has {len(raw)} bytes, expected {8 + HEADER_LEN}")
    (n,) = struct.unpack("<Q", raw[:8])
    if n != HEADER_LEN:
        raise SystemExit(f"safetensors header length {n} != pinned {HEADER_LEN}")
    header = json.loads(raw[8 : 8 + n])
    return 8 + n, header


def make_plan(header_path: Path) -> list[dict]:
    payload_start, header = read_header(header_path)
    u8 = [k for k, v in header.items() if k != "__metadata__" and v.get("dtype") == "U8"]
    if len(u8) != 7 * NUM_LAYERS:
        raise SystemExit(f"expected {7 * NUM_LAYERS} U8 tensors, found {len(u8)}")
    plan = []
    for layer, module, proj in module_tensors():
        name = tensor_name(layer, module, proj)
        meta = header.get(name)
        if meta is None:
            raise SystemExit(f"missing tensor {name}")
        if meta.get("dtype") != "U8":
            raise SystemExit(f"{name}: dtype {meta.get('dtype')} != U8")
        shape = [int(x) for x in meta["shape"]]
        if tuple(shape) != EXPECTED_PACKED[proj]:
            raise SystemExit(f"{name}: packed shape {shape} != {EXPECTED_PACKED[proj]}")
        start, end = (int(x) for x in meta["data_offsets"])
        if end - start != shape[0] * shape[1]:
            raise SystemExit(f"{name}: byte span {end - start} != {shape[0] * shape[1]}")
        scale = header.get(name + "_scale")
        if not scale or scale.get("dtype") != "BF16" or scale.get("shape") != [1]:
            raise SystemExit(f"{name}: missing BF16 weight_scale companion")
        plan.append(
            {
                "tensor_name": name,
                "layer": layer,
                "module": module,
                "projection": proj,
                "packed_rows": shape[0],
                "packed_cols": shape[1],
                "abs_start": payload_start + start,
                "abs_end": payload_start + end,  # exclusive
                "size": end - start,
            }
        )
    return plan


def cmd_plan(args: argparse.Namespace) -> None:
    plan = make_plan(Path(args.header))
    with open(args.out, "w", encoding="utf-8") as fh:
        for p in plan:
            fh.write(f"{p['tensor_name']}\t{p['abs_start']}\t{p['abs_end'] - 1}\t{p['size']}\n")
    total = sum(p["size"] for p in plan)
    print(f"plan_tensors={len(plan)} packed_bytes={total} layers={SELECTED_LAYERS}")


def code_counts(packed: bytes) -> list[int]:
    """Counts of 2-bit codes 0,1,2 (ternary -1,0,+1) over all four fields."""
    counts = [0, 0, 0, 0]
    byte_hist = _byte_histogram(packed)
    for b, n in enumerate(byte_hist):
        if n:
            for i in range(4):
                counts[(b >> (2 * i)) & 3] += n
    return counts


def _byte_histogram(data: bytes) -> list[int]:
    return [data.count(b) for b in (bytes([v]) for v in range(256))]


def check_packed(name: str, packed: bytes, size: int) -> list[int]:
    if len(packed) != size:
        raise SystemExit(f"{name}: packed size {len(packed)} != {size}")
    bad = packed.translate(None, VALID_PACKED)
    if bad:
        raise SystemExit(f"{name}: {len(bad)} packed bytes contain the invalid 2-bit code 3")
    counts = code_counts(packed)
    total = 4 * size
    if counts[3] or sum(counts) != total:
        raise SystemExit(f"{name}: invalid code accounting {counts}")
    if min(counts[:3]) == 0:
        raise SystemExit(f"{name}: degenerate ternary content {counts}")
    zero_frac = counts[1] / total
    if not 0.15 <= zero_frac <= 0.75:
        raise SystemExit(f"{name}: implausible zero fraction {zero_frac:.4f}")
    return counts[:3]


def packed_path(download_dir: Path, name: str) -> Path:
    return download_dir / "packed" / f"{name}.u8"


def cmd_validate(args: argparse.Namespace) -> None:
    download_dir = Path(args.download_dir)
    plan = make_plan(download_dir / "safetensors_header.bin")
    pinned = {}
    pin_file = Path(args.pins) if args.pins else None
    if pin_file and pin_file.is_file():
        for line in pin_file.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                name, digest = line.split("\t")
                pinned[name] = digest
    records = []
    for p in plan:
        path = packed_path(download_dir, p["tensor_name"])
        packed = path.read_bytes()
        counts = check_packed(p["tensor_name"], packed, p["size"])
        digest = hashlib.sha256(packed).hexdigest()
        if pinned and pinned.get(p["tensor_name"]) != digest:
            raise SystemExit(f"{p['tensor_name']}: sha256 {digest} != pinned {pinned.get(p['tensor_name'])}")
        records.append({**p, "sha256": digest, "ternary_counts_neg_zero_pos": counts})
        print(f"ok {p['tensor_name']} bytes={p['size']} counts(-1,0,+1)={counts}")
    inventory = {
        "dataset_id": DATASET_ID,
        "revision": REVISION,
        "pinned_sha256_checked": bool(pinned),
        "tensor_count": len(records),
        "packed_bytes": sum(r["size"] for r in records),
        "records": records,
    }
    (download_dir / "download_inventory.json").write_text(
        json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"semantic_validation=ok tensors={len(records)} packed_bytes={inventory['packed_bytes']} pinned={bool(pinned)}")


def unpack(packed: bytes) -> bytes:
    """[R,C] packed uint8 (C-order) -> [4R,C] int8 (C-order) bytes."""
    return b"".join(packed.translate(t) for t in UNPACK_TABLES)


def reference_pack(w: list[list[int]]) -> list[list[int]]:
    """Literal port of transformers pack_weights for a [4R, C] ternary matrix."""
    rows = len(w)
    cols = len(w[0])
    row_dim = (rows + 3) // 4
    packed = [[0] * cols for _ in range(row_dim)]
    it = min(4, rows // row_dim + 1)
    for i in range(it):
        start = i * row_dim
        end = min(start + row_dim, rows)
        for r in range(end - start):
            for c in range(cols):
                packed[r][c] |= (w[start + r][c] + 1) << (2 * i)
    return packed


def reference_unpack(packed: list[list[int]]) -> list[list[int]]:
    """Literal port of transformers unpack_weights for a 2-D packed matrix."""
    r_dim = len(packed)
    cols = len(packed[0])
    out = [[0] * cols for _ in range(4 * r_dim)]
    for i in range(4):
        start = i * r_dim
        for r in range(r_dim):
            for c in range(cols):
                out[start + r][c] = ((packed[r][c] & (3 << (2 * i))) >> (2 * i)) - 1
    return out


def to_int8(raw: bytes) -> list[int]:
    return [v - 256 if v > 127 else v for v in raw]


def cmd_selftest(_args: argparse.Namespace | None = None) -> None:
    # 1. Docstring example of transformers unpack_weights.
    packed = [[0b10100001, 0b00011000], [0b10010000, 0b00001010]]
    expected = [[0, -1], [-1, 1], [-1, 1], [-1, 1], [1, 0], [0, -1], [1, -1], [1, -1]]
    assert reference_unpack(packed) == expected, "reference unpack disagrees with docstring"
    got = to_int8(unpack(bytes(v for row in packed for v in row)))
    assert got == [v for row in expected for v in row], f"fast unpack mismatch {got}"
    # 2. Random round trips through the literal pack port, several shapes.
    rng = random.Random(1234)
    for rows4, cols in ((4, 1), (8, 3), (40, 17), (64, 64)):
        w = [[rng.choice((-1, 0, 1)) for _ in range(cols)] for _ in range(rows4)]
        p = reference_pack(w)
        flat = bytes(v for row in p for v in row)
        assert flat.translate(None, VALID_PACKED) == b"", "pack produced code 3"
        out = to_int8(unpack(flat))
        assert out == [v for row in w for v in row], f"round trip failed for {rows4}x{cols}"
        assert reference_unpack(p) == w
        assert set(out) <= {-1, 0, 1}
    # 3. Code-3 detection and counting.
    assert bytes([0b00000011]).translate(None, VALID_PACKED) == b"\x03"
    assert code_counts(bytes([0b10010100])) == [1, 2, 1, 0]
    print("selftest=ok")


def cmd_build(args: argparse.Namespace) -> None:
    cmd_selftest()
    data_root = Path(args.data_root)
    download_dir = Path(args.download_dir)
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    plan = make_plan(download_dir / "safetensors_header.bin")
    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    inv_sha = {r["tensor_name"]: r["sha256"] for r in inventory["records"]}

    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    for sid in SERIES.values():
        (samples_dir / sid).mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    agg = hashlib.sha256()
    series_counts = {sid: [0, 0, 0] for sid in SERIES.values()}
    for p in plan:
        name = p["tensor_name"]
        packed = packed_path(download_dir, name).read_bytes()
        if hashlib.sha256(packed).hexdigest() != inv_sha.get(name):
            raise SystemExit(f"{name}: packed bytes changed since download validation")
        counts = check_packed(name, packed, p["size"])
        out = unpack(packed)
        n_neg, n_zero, n_pos = out.count(b"\xff"), out.count(b"\x00"), out.count(b"\x01")
        if n_neg + n_zero + n_pos != len(out) or [n_neg, n_zero, n_pos] != counts:
            raise SystemExit(f"{name}: unpacked counts {n_neg, n_zero, n_pos} disagree with codes {counts}")
        sid = SERIES[p["module"]]
        rel = Path("samples") / DATASET_ID / sid / f"layer{p['layer']:02d}_{p['module']}_{p['projection']}.bin"
        dest = data_root / rel
        dest.write_bytes(out)
        digest = hashlib.sha256(out).hexdigest()
        agg.update(digest.encode())
        for k, v in enumerate((n_neg, n_zero, n_pos)):
            series_counts[sid][k] += v
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel.as_posix(),
                "numeric_kind": "int",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(out),
                "value_count": len(out),
                "source_tensor": name,
                "source_revision": REVISION,
                "layer": p["layer"],
                "module": p["module"],
                "projection": p["projection"],
                "shape": [4 * p["packed_rows"], p["packed_cols"]],
                "packed_shape": [p["packed_rows"], p["packed_cols"]],
                "min": -1,
                "max": 1,
                "count_neg1": n_neg,
                "count_zero": n_zero,
                "count_pos1": n_pos,
                "zero_fraction": round(n_zero / len(out), 6),
                "packed_sha256": inv_sha[name],
                "sha256": digest,
            }
        )
        print(f"wrote {rel} shape={[4 * p['packed_rows'], p['packed_cols']]} counts(-1,0,+1)={[n_neg, n_zero, n_pos]}")

    total = sum(r["sample_size_bytes"] for r in rows)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "revision": REVISION,
        "layers": SELECTED_LAYERS,
        "sample_count": len(rows),
        "total_size_bytes": total,
        "median_sample_values": statistics.median(r["value_count"] for r in rows),
        "series": {
            sid: {
                "sample_count": sum(1 for r in rows if r["series_id"] == sid),
                "total_size_bytes": sum(r["sample_size_bytes"] for r in rows if r["series_id"] == sid),
                "counts_neg_zero_pos": series_counts[sid],
            }
            for sid in SERIES.values()
        },
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan")
    a.add_argument("--header", required=True)
    a.add_argument("--out", required=True)
    a = sub.add_parser("validate")
    a.add_argument("--download-dir", required=True)
    a.add_argument("--pins", default="")
    sub.add_parser("selftest")
    a = sub.add_parser("build")
    a.add_argument("--data-root", required=True)
    a.add_argument("--download-dir", required=True)
    a.add_argument("--samples-dir", required=True)
    a.add_argument("--index", required=True)
    a.add_argument("--stats", required=True)
    args = ap.parse_args()
    {"plan": cmd_plan, "validate": cmd_validate, "selftest": cmd_selftest, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
