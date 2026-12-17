#!/usr/bin/env python3
"""RedHatAI bge-large-en-v1.5-sparse: uint8 MatMulInteger weight codes.

Pure standard library. Network I/O is done by download.sh with curl; this script
only parses the local pinned model.onnx.

Subcommands
  selftest  synthetic ONNX-shaped protobuf: packed + unpacked dims, multi-byte
            length varints, zero-point binding, and the fail-loudly paths
  check     walk the downloaded model.onnx and validate the 144-tensor plan
  build     emit one raw uint8 sample per MatMul.weight_quantized initializer
  verify    independently re-derive and check the output

Selection: the 2-D UINT8 (data_type 2) graph initializers whose names end with
'MatMul.weight_quantized'. Each must be input B (index 1) of exactly one
MatMulInteger node whose b_zero_point input (index 3) is a scalar UINT8
initializer holding 128. The bytes are copied unchanged in ONNX dims order
([K, N] = [input_feature, output_feature], row-major); no offset is subtracted.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import onnx_pb as pb  # noqa: E402

DATASET_ID = "hf_redhatai_bge_large_pruned50_quant_onnx_weights_u8"
SERIES_ID = "bge_large_sparse_matmul_weight_codes_u8"
REVISION = "2751ac97d5c272ea9b845a095c194dfd815df7a3"
ONNX_SIZE = 431097315
ONNX_SHA256 = "06ef7df1f83b2a9e0817ae9e9729abbe5e8b1d0cb6028aa49ab05141eb4abb25"
UINT8 = 2
ZERO_POINT = 128
NUM_LAYERS = 24
HIDDEN = 1024
INTER = 4096
# (ONNX name fragment, short sample tag, [K, N])
PROJECTIONS = [
    ("attention/self/query", "attn_query", [HIDDEN, HIDDEN]),
    ("attention/self/key", "attn_key", [HIDDEN, HIDDEN]),
    ("attention/self/value", "attn_value", [HIDDEN, HIDDEN]),
    ("attention/output/dense", "attn_output_dense", [HIDDEN, HIDDEN]),
    ("intermediate/dense", "intermediate_dense", [HIDDEN, INTER]),
    ("output/dense", "output_dense", [INTER, HIDDEN]),
]
EXPECTED_COUNT = NUM_LAYERS * len(PROJECTIONS)
EXPECTED_BYTES = NUM_LAYERS * (4 * HIDDEN * HIDDEN + 2 * HIDDEN * INTER)
SUFFIX = "MatMul.weight_quantized"
NAME_RE = re.compile(r"^/encoder/layer\.(\d+)/(.+)/MatMul\.weight_quantized$")


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def expected_names() -> list[tuple[str, int, str, list[int]]]:
    out = []
    for layer in range(NUM_LAYERS):
        for frag, tag, dims in PROJECTIONS:
            out.append((f"/encoder/layer.{layer}/{frag}/{SUFFIX}", layer, tag, dims))
    return out


def sample_rel(layer: int, tag: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/layer{layer:02d}_{tag}.u8"


# ------------------------------------------------------------------ planning

def plan_from_walk(reader, walk: dict, expected=None) -> list[dict]:
    """Select, bind and validate the weight initializers. Raises on any anomaly."""
    if walk["sparse_initializers"]:
        raise pb.PBError("graph has sparse_initializer entries; refusing")
    inits: dict[str, dict] = {}
    for t in walk["initializers"]:
        if t["name"] in inits:
            raise pb.PBError(f"duplicate initializer name {t['name']}")
        inits[t["name"]] = t
    consumers = collections.defaultdict(list)
    for n in walk["nodes"]:
        for i, x in enumerate(n["inputs"]):
            consumers[x].append((n, i))
    selected = [t for t in walk["initializers"]
                if t["name"].endswith(SUFFIX) and t["data_type"] == UINT8 and len(t["dims"]) == 2]
    # Any initializer that merely *looks* like a weight but fails the type/rank test is fatal.
    lookalikes = [t["name"] for t in walk["initializers"] if t["name"].endswith(SUFFIX) and t not in selected]
    if lookalikes:
        raise pb.PBError(f"{len(lookalikes)} '{SUFFIX}' initializers are not 2-D UINT8: {lookalikes[:3]}")
    exp = expected if expected is not None else expected_names()
    if len(selected) != len(exp):
        raise pb.PBError(f"expected exactly {len(exp)} 2-D UINT8 weight initializers, found {len(selected)}")
    by_name = {t["name"]: t for t in selected}
    plan = []
    for name, layer, tag, dims in exp:
        t = by_name.get(name)
        if t is None:
            raise pb.PBError(f"missing expected weight initializer {name}")
        if t["dims"] != dims:
            raise pb.PBError(f"{name}: dims {t['dims']} != expected {dims}")
        if t["raw_offset"] is None or t["external_data"] or t["data_location"] != 0 or t["typed_fields"]:
            raise pb.PBError(f"{name}: payload is not inline raw_data (external={t['external_data']}, "
                             f"location={t['data_location']}, typed_fields={t['typed_fields']})")
        if t["raw_len"] != dims[0] * dims[1]:
            raise pb.PBError(f"{name}: raw_data length {t['raw_len']} != product(dims) {dims[0] * dims[1]}")
        cons = consumers.get(name, [])
        if len(cons) != 1:
            raise pb.PBError(f"{name}: expected exactly one consumer node, found {len(cons)}")
        node, idx = cons[0]
        if node["op_type"] != "MatMulInteger" or idx != 1 or len(node["inputs"]) != 4:
            raise pb.PBError(f"{name}: consumer is {node['op_type']} input {idx} with {len(node['inputs'])} inputs, "
                             "expected MatMulInteger input B (1) of 4")
        zp_name = node["inputs"][3]
        zp = inits.get(zp_name)
        if zp is None:
            raise pb.PBError(f"{name}: b_zero_point {zp_name} is not an initializer")
        if zp["data_type"] != UINT8 or zp["dims"] != [] or zp["raw_offset"] is None or zp["raw_len"] != 1:
            raise pb.PBError(f"{name}: b_zero_point {zp_name} is not a scalar UINT8 raw_data initializer")
        zp_val = reader.read(zp["raw_offset"], 1)[0]
        if zp_val != ZERO_POINT:
            raise pb.PBError(f"{name}: b_zero_point {zp_name} = {zp_val}, not {ZERO_POINT} (codes off-lattice)")
        plan.append({"name": name, "layer": layer, "tag": tag, "dims": dims,
                     "raw_offset": t["raw_offset"], "raw_len": t["raw_len"],
                     "zero_point_initializer": zp_name, "zero_point": zp_val,
                     "consumer": node["name"], "sample_path": sample_rel(layer, tag)})
    return plan


def code_stats(b: bytes) -> dict:
    hist = [0] * 256
    for v, c in collections.Counter(b).items():
        hist[v] = c
    n = len(b)
    h0 = -sum(c / n * math.log2(c / n) for c in hist if c)
    top = max(range(256), key=lambda v: hist[v])
    return {"values": n, "zero_point_share": hist[ZERO_POINT] / n, "distinct": sum(1 for c in hist if c),
            "min": min(v for v in range(256) if hist[v]), "max": max(v for v in range(256) if hist[v]),
            "top_code": top, "top_share": hist[top] / n, "h0_bits": h0,
            "above_zp_share": sum(hist[ZERO_POINT + 1:]) / n, "below_zp_share": sum(hist[:ZERO_POINT]) / n}


def check_stats(name: str, st: dict) -> list[str]:
    """Degeneracy guards (fatal, never used to drop tensors)."""
    errs = []
    if st["distinct"] < 32:
        errs.append(f"{name}: only {st['distinct']} distinct codes")
    if st["top_share"] > 0.80:
        errs.append(f"{name}: code {st['top_code']} holds {st['top_share']:.3f} of values")
    if st["above_zp_share"] < 0.01 or st["below_zp_share"] < 0.01:
        errs.append(f"{name}: one-sided codes (above {st['above_zp_share']:.3f}, below {st['below_zp_share']:.3f})")
    return errs


def load_plan(onnx_path: Path) -> tuple[pb.FileReader, list[dict], dict]:
    reader = pb.FileReader(onnx_path)
    if reader.size != ONNX_SIZE:
        die(f"{onnx_path} size {reader.size} != pinned {ONNX_SIZE}")
    try:
        walk = pb.walk_model(reader)
        plan = plan_from_walk(reader, walk)
    except pb.PBError as e:
        die(f"ONNX plan failed: {e}")
    census = collections.Counter((t["data_type"], len(t["dims"])) for t in walk["initializers"])
    info = {"graph_offset": walk["graph_offset"], "graph_len": walk["graph_len"],
            "initializers": len(walk["initializers"]), "nodes": len(walk["nodes"]),
            "initializer_census_dtype_rank": {f"{k[0]}:{k[1]}": v for k, v in sorted(census.items())}}
    return reader, plan, info


# ------------------------------------------------------------------ commands

def cmd_check(a) -> None:
    reader, plan, info = load_plan(Path(a.onnx))
    total = sum(p["raw_len"] for p in plan)
    if len(plan) != EXPECTED_COUNT or total != EXPECTED_BYTES:
        die(f"plan has {len(plan)} tensors / {total} bytes, expected {EXPECTED_COUNT} / {EXPECTED_BYTES}")
    errs = []
    for p in plan:
        errs += check_stats(p["name"], code_stats(reader.read(p["raw_offset"], p["raw_len"])))
    if errs:
        die("; ".join(errs[:10]))
    print(f"check ok: {len(plan)} UINT8 MatMul weight tensors, {total} bytes, all b_zero_point == {ZERO_POINT}; "
          f"graph initializers={info['initializers']} nodes={info['nodes']}")


def cmd_build(a) -> None:
    data_root = Path(a.data_root)
    reader, plan, info = load_plan(Path(a.onnx))
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    rows, per_tensor, errs = [], [], []
    for p in plan:
        b = reader.read(p["raw_offset"], p["raw_len"])
        st = code_stats(b)
        errs += check_stats(p["name"], st)
        (data_root / p["sample_path"]).write_bytes(b)
        rows.append({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": p["sample_path"],
                     "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                     "element_size_bytes": 1, "sample_size_bytes": len(b), "value_count": len(b),
                     "shape": p["dims"], "axes": ["input_feature", "output_feature"],
                     "source_tensor": p["name"], "layer": p["layer"], "projection": p["tag"],
                     "zero_point": p["zero_point"], "zero_point_share": round(st["zero_point_share"], 6),
                     "min": st["min"], "max": st["max"], "sha256": hashlib.sha256(b).hexdigest()})
        per_tensor.append({"name": p["name"], "dims": p["dims"], "zero_point_initializer": p["zero_point_initializer"],
                           "raw_offset": p["raw_offset"], **{k: (round(v, 6) if isinstance(v, float) else v)
                                                             for k, v in st.items()}})
        print(f"{p['sample_path']} dims={p['dims']} zp_share={st['zero_point_share']:.4f} "
              f"H0={st['h0_bits']:.2f} range={st['min']}..{st['max']}")
    if errs:
        die("; ".join(errs[:10]))
    idx_dir = data_root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    (idx_dir / "samples.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    shares = sorted(t["zero_point_share"] for t in per_tensor)
    stats = {"dataset_id": DATASET_ID, "revision": REVISION, "onnx_sha256": ONNX_SHA256, **info,
             "sample_count": len(rows), "total_bytes": sum(r["sample_size_bytes"] for r in rows),
             "zero_point_share_min": shares[0], "zero_point_share_median": shares[len(shares) // 2],
             "zero_point_share_max": shares[-1],
             "tensors_below_0p5_zero_point_share": [t["name"] for t in per_tensor if t["zero_point_share"] < 0.5],
             "per_tensor": per_tensor}
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes; zero-point share "
          f"min={shares[0]:.4f} median={stats['zero_point_share_median']:.4f} max={shares[-1]:.4f}; "
          f"below 0.5: {stats['tensors_below_0p5_zero_point_share']}")


def cmd_verify(a) -> None:
    data_root = Path(a.data_root)
    onnx_path = Path(a.onnx)
    h = hashlib.sha256()
    with open(onnx_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    if h.hexdigest() != ONNX_SHA256:
        die("model.onnx sha256 mismatch")
    reader, plan, _ = load_plan(onnx_path)
    raw_file = open(onnx_path, "rb")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_COUNT or len(plan) != EXPECTED_COUNT:
        die(f"index has {len(rows)} rows, plan {len(plan)}, expected {EXPECTED_COUNT}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if on_disk != sorted(Path(p["sample_path"]).name for p in plan):
        die("sample directory content does not match the plan")
    seen = set()
    errs = []
    total = 0
    for p, r in zip(plan, rows):
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("sample_path", p["sample_path"]),
                     ("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                     ("element_size_bytes", 1), ("sample_size_bytes", p["raw_len"]), ("value_count", p["raw_len"]),
                     ("source_tensor", p["name"]), ("shape", p["dims"]), ("zero_point", ZERO_POINT)):
            if r.get(k) != v:
                errs.append(f"{p['sample_path']}: index {k}={r.get(k)!r} expected {v!r}")
        b = (data_root / p["sample_path"]).read_bytes()
        if len(b) != p["dims"][0] * p["dims"][1]:
            errs.append(f"{p['sample_path']}: {len(b)} bytes != product(dims)")
        # Independent framing check on the raw file: the payload must be preceded by the
        # TensorProto.raw_data key (field 9, wire type 2 -> 0x4A) and its length varint.
        lv = pb.enc_varint(len(b))
        raw_file.seek(p["raw_offset"] - 1 - len(lv))
        if raw_file.read(1 + len(lv)) != b"\x4a" + lv:
            errs.append(f"{p['sample_path']}: raw_data framing mismatch at {p['raw_offset']}")
        src = raw_file.read(len(b))
        if src != b:
            errs.append(f"{p['sample_path']}: bytes differ from the source raw_data")
        digest = hashlib.sha256(b).hexdigest()
        if digest != r.get("sha256"):
            errs.append(f"{p['sample_path']}: sha256 differs from index")
        if digest in seen:
            errs.append(f"{p['sample_path']}: duplicate of another sample")
        seen.add(digest)
        st = code_stats(b)
        errs += check_stats(p["name"], st)
        if abs(st["zero_point_share"] - r.get("zero_point_share", -1)) > 1e-6:
            errs.append(f"{p['sample_path']}: zero_point_share mismatch")
        if (st["min"], st["max"]) != (r.get("min"), r.get("max")):
            errs.append(f"{p['sample_path']}: min/max mismatch")
        total += len(b)
    if total != EXPECTED_BYTES:
        errs.append(f"total bytes {total} != {EXPECTED_BYTES}")
    man = tomllib.loads(Path(a.manifest).read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        errs.append("manifest must declare exactly one primary series " + SERIES_ID)
    else:
        if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != total:
            errs.append(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
                        f"!= realized {len(rows)}/{total}")
    if errs:
        die("; ".join(errs[:20]) + (f" (+{len(errs) - 20} more)" if len(errs) > 20 else ""))
    print(f"verify ok: {len(rows)} samples, {total} bytes, byte-identical to source raw_data, all zero points {ZERO_POINT}")


# ------------------------------------------------------------------ self-test

def _tensor(name, dt, dims, raw=None, packed=True, int32=None, external=False):
    body = b""
    if packed:
        body += pb.enc_field(1, pb.WT_LEN, b"".join(pb.enc_varint(d) for d in dims)) if dims else b""
    else:
        body += b"".join(pb.enc_field(1, pb.WT_VARINT, d) for d in dims)
    body += pb.enc_field(2, pb.WT_VARINT, dt)
    body += pb.enc_field(8, pb.WT_LEN, name.encode())
    if int32 is not None:
        body += pb.enc_field(5, pb.WT_LEN, b"".join(pb.enc_varint(v) for v in int32))
    if raw is not None:
        body += pb.enc_field(9, pb.WT_LEN, raw)
    if external:
        body += pb.enc_field(13, pb.WT_LEN, pb.enc_field(1, pb.WT_LEN, b"location") + pb.enc_field(2, pb.WT_LEN, b"x.bin"))
        body += pb.enc_field(14, pb.WT_VARINT, 1)
    return body


def _node(op, inputs, outputs, name):
    body = b"".join(pb.enc_field(1, pb.WT_LEN, x.encode()) for x in inputs)
    body += b"".join(pb.enc_field(2, pb.WT_LEN, x.encode()) for x in outputs)
    body += pb.enc_field(3, pb.WT_LEN, name.encode()) + pb.enc_field(4, pb.WT_LEN, op.encode())
    return body


def _model(inits, nodes):
    graph = b"".join(pb.enc_field(1, pb.WT_LEN, n) for n in nodes)
    graph += pb.enc_field(2, pb.WT_LEN, b"g")
    graph += b"".join(pb.enc_field(5, pb.WT_LEN, t) for t in inits)
    model = pb.enc_field(1, pb.WT_VARINT, 8) + pb.enc_field(2, pb.WT_LEN, b"synthetic")
    model += pb.enc_field(7, pb.WT_LEN, graph)
    model += pb.enc_field(8, pb.WT_LEN, pb.enc_field(2, pb.WT_VARINT, 13))
    return model


def cmd_selftest(a) -> None:
    import random
    rng = random.Random(1234)
    # varint round trips incl. 64-bit negatives
    for v in (0, 1, 127, 128, 300, 16383, 16384, 2 ** 35 + 7, 2 ** 63 - 1, -1, -2):
        e = pb.enc_varint(v)
        d, p = pb.decode_varint(e, 0)
        assert p == len(e) and pb.signed64(d) == v, v
    w1 = bytes(rng.randrange(256) for _ in range(3 * 70))    # 210-byte payload: 2-byte length varint
    w2 = bytes(rng.randrange(256) for _ in range(130 * 140))  # 18,200 bytes: 3-byte length varint
    exp = [("/encoder/layer.0/a/MatMul.weight_quantized", 0, "a", [3, 70]),
           ("/encoder/layer.0/b/MatMul.weight_quantized", 0, "b", [130, 140])]

    def build(zp2=128, w2_init=None, extra_inits=(), dup_consumer=False):
        inits = [_tensor("x.scale", 1, [], raw=b"\x00\x00\x80\x3f"),
                 _tensor(exp[0][0], UINT8, [3, 70], raw=w1, packed=True),
                 _tensor("zpa", UINT8, [], raw=b"\x80"),
                 w2_init if w2_init is not None else _tensor(exp[1][0], UINT8, [130, 140], raw=w2, packed=False),
                 _tensor("zpb", UINT8, [], raw=bytes([zp2])),
                 _tensor("bias", 6, [70], raw=b"\x00" * 280), *extra_inits]
        nodes = [_node("QuantizeLinear", ["in", "x.scale", "zpa"], ["q"], "ql"),
                 _node("MatMulInteger", ["q", exp[0][0], "zpa", "zpa"], ["m1"], "mm1"),
                 _node("MatMulInteger", ["q", exp[1][0], "zpa", "zpb"], ["m2"], "mm2")]
        if dup_consumer:
            nodes.append(_node("Identity", [exp[0][0]], ["dup"], "dup"))
        return _model(inits, nodes)

    good = build()
    r = pb.BytesReader(good)
    walk = pb.walk_model(r)
    plan = plan_from_walk(r, walk, expected=exp)
    assert [p["dims"] for p in plan] == [[3, 70], [130, 140]]
    assert r.read(plan[0]["raw_offset"], plan[0]["raw_len"]) == w1
    assert r.read(plan[1]["raw_offset"], plan[1]["raw_len"]) == w2
    assert good[plan[1]["raw_offset"] - 4] == 0x4A  # key + 3-byte length varint
    assert all(p["zero_point"] == 128 for p in plan)
    # fail-loudly paths
    bad_cases = {
        "zero point 127": build(zp2=127),
        "int32_data payload": build(w2_init=_tensor(exp[1][0], UINT8, [130, 140], int32=list(w2[:50]))),
        "external data": build(w2_init=_tensor(exp[1][0], UINT8, [130, 140], external=True)),
        "length != product(dims)": build(w2_init=_tensor(exp[1][0], UINT8, [130, 140], raw=w2[:-1])),
        "int8 lookalike": build(w2_init=_tensor(exp[1][0], 3, [130, 140], raw=w2)),
        "extra weight": build(extra_inits=[_tensor("/encoder/layer.9/z/MatMul.weight_quantized", UINT8, [2, 2], raw=b"abcd")]),
        "two consumers": build(dup_consumer=True),
    }
    for label, blob in bad_cases.items():
        rr = pb.BytesReader(blob)
        try:
            plan_from_walk(rr, pb.walk_model(rr), expected=exp)
        except pb.PBError as e:
            print(f"selftest: rejected '{label}' as expected: {e}")
            continue
        die(f"selftest: '{label}' was not rejected")
    # truncated file must fail in the walker
    try:
        pb.walk_model(pb.BytesReader(good[:-5]))
        die("selftest: truncated model not rejected")
    except pb.PBError:
        pass
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_bytes(good)
    print("selftest ok: packed/unpacked dims, multi-byte varints, raw_data offsets, zero-point binding, 7 rejection paths")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("selftest"); s.add_argument("--out"); s.set_defaults(fn=cmd_selftest)
    s = sub.add_parser("check"); s.add_argument("--onnx", required=True); s.set_defaults(fn=cmd_check)
    s = sub.add_parser("build"); s.add_argument("--onnx", required=True); s.add_argument("--data-root", required=True)
    s.add_argument("--stats", required=True); s.set_defaults(fn=cmd_build)
    s = sub.add_parser("verify"); s.add_argument("--onnx", required=True); s.add_argument("--data-root", required=True)
    s.add_argument("--manifest", required=True); s.set_defaults(fn=cmd_verify)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
