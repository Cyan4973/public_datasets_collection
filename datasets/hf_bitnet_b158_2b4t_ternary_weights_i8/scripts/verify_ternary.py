#!/usr/bin/env python3
"""Independent verifier for hf_bitnet_b158_2b4t_ternary_weights_i8.

Does not import the build helper. It re-parses the pinned safetensors header,
re-derives the expected tensor selection, and checks every emitted sample by
the inverse operation: re-packing the int8 sample with the transformers
pack_weights rule (packed = sum_i (block_i + 1) << 2i) and comparing the result
byte-for-byte with the packed tensor bytes fetched from the checkpoint.
The re-pack uses big-integer arithmetic: after mapping {-1,0,+1} -> {0,1,2}
each byte of a block is < 4, so shifting the whole block integer left by 2i
(i <= 3) keeps every field inside its own byte and the four shifted blocks
have disjoint bits.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_bitnet_b158_2b4t_ternary_weights_i8"
REVISION = "04c3b9ad9361b824064a1f25ea60a8be9599b127"
HEADER_SHA256 = "d1b503b9c09187b74f230df73cb0b18a5567d0732e9bf1e4b65317f4af0d040a"
LAYERS = [0, 4, 8, 12, 16, 20, 24, 28]
PROJ = {
    "self_attn": {"q_proj": (2560, 2560), "k_proj": (640, 2560), "v_proj": (640, 2560), "o_proj": (2560, 2560)},
    "mlp": {"gate_proj": (6912, 2560), "up_proj": (6912, 2560), "down_proj": (2560, 6912)},
}
SERIES = {"self_attn": "bitnet_attn_proj_ternary_i8", "mlp": "bitnet_mlp_proj_ternary_i8"}
# int8 byte -> (value + 1): 0xFF -> 0, 0x00 -> 1, 0x01 -> 2; anything else -> 0xEE marker.
PLUS1 = bytearray([0xEE] * 256)
PLUS1[0xFF], PLUS1[0x00], PLUS1[0x01] = 0, 1, 2
PLUS1 = bytes(PLUS1)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    data_root = Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))

    header_raw = (download_dir / "safetensors_header.bin").read_bytes()
    if hashlib.sha256(header_raw).hexdigest() != HEADER_SHA256:
        fail("safetensors header sha256 mismatch")
    (hlen,) = struct.unpack("<Q", header_raw[:8])
    header = json.loads(header_raw[8 : 8 + hlen])
    base = 8 + hlen

    expected = {}
    for layer in LAYERS:
        for module, projs in PROJ.items():
            for proj, shape in projs.items():
                name = f"model.layers.{layer}.{module}.{proj}.weight"
                meta = header[name]
                if meta["dtype"] != "U8" or [4 * meta["shape"][0], meta["shape"][1]] != list(shape):
                    fail(f"{name}: header dtype/shape {meta['dtype']} {meta['shape']} unexpected")
                rel = f"samples/{DATASET_ID}/{SERIES[module]}/layer{layer:02d}_{module}_{proj}.bin"
                expected[rel] = (name, layer, module, proj, shape, meta)

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    paths = [r["sample_path"] for r in rows]
    if len(paths) != len(set(paths)) or set(paths) != set(expected):
        fail(f"index sample set differs from expected selection ({len(paths)} rows, {len(expected)} expected)")
    on_disk = {
        p.relative_to(data_root).as_posix()
        for p in (data_root / "samples" / DATASET_ID).rglob("*")
        if p.is_file()
    }
    if on_disk != set(expected):
        fail(f"sample directory has unexpected files: {sorted(on_disk ^ set(expected))[:5]}")

    totals: dict[str, list[int]] = {}
    zero_fracs = []
    for r in rows:
        name, layer, module, proj, shape, meta = expected[r["sample_path"]]
        for key, val in (
            ("dataset_id", DATASET_ID), ("series_id", SERIES[module]), ("numeric_kind", "int"),
            ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
            ("source_tensor", name), ("layer", layer), ("projection", proj), ("shape", list(shape)),
            ("source_revision", REVISION),
        ):
            if r.get(key) != val:
                fail(f"{r['sample_path']}: index {key}={r.get(key)!r} expected {val!r}")
        n = shape[0] * shape[1]
        sample = (data_root / r["sample_path"]).read_bytes()
        if len(sample) != n or r["value_count"] != n or r["sample_size_bytes"] != n:
            fail(f"{r['sample_path']}: size {len(sample)} != {n}")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            fail(f"{r['sample_path']}: sha256 mismatch")
        plus1 = sample.translate(PLUS1)
        if plus1.count(b"\xee"):
            fail(f"{r['sample_path']}: values outside {{-1,0,+1}}")
        counts = [plus1.count(b"\x00"), plus1.count(b"\x01"), plus1.count(b"\x02")]
        if counts != [r["count_neg1"], r["count_zero"], r["count_pos1"]]:
            fail(f"{r['sample_path']}: value counts {counts} disagree with index")
        if min(counts) == 0 or max(counts) == n:
            fail(f"{r['sample_path']}: degenerate ternary sample {counts}")
        zf = counts[1] / n
        if not 0.15 <= zf <= 0.75:
            fail(f"{r['sample_path']}: implausible zero fraction {zf:.4f}")
        zero_fracs.append(zf)
        # Re-pack and compare with the checkpoint bytes.
        packed = (download_dir / "packed" / f"{name}.u8").read_bytes()
        start, end = meta["data_offsets"]
        if len(packed) != end - start or 4 * len(packed) != n:
            fail(f"{name}: packed file size {len(packed)} unexpected")
        q = len(packed)
        acc = 0
        for i in range(4):
            acc |= int.from_bytes(plus1[i * q : (i + 1) * q], "little") << (2 * i)
        if acc.to_bytes(q, "little") != packed:
            fail(f"{r['sample_path']}: re-packed sample does not reproduce checkpoint tensor {name}")
        if hashlib.sha256(packed).hexdigest() != r["packed_sha256"]:
            fail(f"{name}: packed sha256 disagrees with index")
        t = totals.setdefault(r["series_id"], [0, 0])
        t[0] += 1
        t[1] += n
        print(f"ok {r['sample_path']} counts(-1,0,+1)={counts} zero_frac={zf:.4f}")

    if max(zero_fracs) - min(zero_fracs) <= 0:
        fail("all samples share an identical zero fraction (suspicious)")
    for s in manifest["series"]:
        if s.get("role") != "primary":
            continue
        got = totals.get(s["id"], [0, 0])
        if s["sample_count"] != got[0] or s["total_size_bytes"] != got[1]:
            fail(f"series {s['id']}: manifest {s['sample_count']}/{s['total_size_bytes']} != realized {got}")
        if s["numeric_kind"] != "int" or s["bit_width"] != 8:
            fail(f"series {s['id']}: manifest kind/width")
    total = sum(t[1] for t in totals.values())
    if total > 1_000_000_000:
        fail(f"primary bytes {total} exceed cap")
    print(f"verify=ok samples={len(rows)} primary_bytes={total} series={totals}")


if __name__ == "__main__":
    main()
