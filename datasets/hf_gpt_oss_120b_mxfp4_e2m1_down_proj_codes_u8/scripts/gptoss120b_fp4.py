#!/usr/bin/env python3
"""gpt-oss-120b MXFP4 E2M1 down_proj element codes: plan, check, validate, build, verify.

Pure standard library. Network I/O is done by download.sh with curl; this script
only parses what curl fetched.

Subcommands
  plan      parse index.json + the 15 pinned safetensors headers and print one TSV
            line per selected expert slice: key shard abs_start abs_end len
  check     semantic check of one downloaded packed expert slice
  validate  check every downloaded slice and write downloaded_slices.tsv
  build     unpack slices into uint8 code samples + index + ingest stats
  verify    independently re-derive and check the output
  selftest  synthetic safetensors file + nibble-order reference check

Nibble order (element 2j = low nibble, element 2j+1 = high nibble of byte j) follows
the reference MXFP4 dequantizers:
  openai/gpt-oss @277020131d524f06bed5f66b694a92ed7f6e5224 gpt_oss/torch/weights.py
    L107-112: idx_lo = blk & 0x0F; idx_hi = blk >> 4;
              sub[:, 0::2] = lut[idx_lo]; sub[:, 1::2] = lut[idx_hi]
  huggingface/transformers @059605b4f0cd63075dc74f1af32c2744a5685e0e
    src/transformers/integrations/mxfp4.py L274-280 (same rule).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8"
SERIES_ID = "gpt_oss_120b_down_proj_fp4_e2m1_codes_u8"
REVISION = "b5c939de8f754692c1647ca79fbf85e8c1e70f8a"
INDEX_SHA256 = "ede2655fdc05008561983b6e0829c600727c28d591e071077377059f03a6c00e"
INDEX_TOTAL_SIZE = 65248815744
# shard -> (header_len N, header sha256, full shard size in bytes from the Hub API)
SHARDS = {
    "model-00000-of-00014.safetensors": (4640, "3d28c5e7b80898733f8c85f7369b1461b3c867499691e2107f65b23631e17997", 4625017896),
    "model-00001-of-00014.safetensors": (6056, "e21e41a68e1aa5174fa39e93e041689d893f80183a1956d58f4a6954910750bf", 4115586736),
    "model-00002-of-00014.safetensors": (4632, "18d7ef25bb674a078451d0ed933fa6eb56c12e6e9c9d75e5d30c87183d674220", 4625017888),
    "model-00003-of-00014.safetensors": (6072, "672f80a7548da0feab0b7523118ef98c78b877eb93ad36000e1647171b2eccfb", 4115586752),
    "model-00004-of-00014.safetensors": (4640, "b3f7fcfd33951877da50ae4f6db41f37422ca8dadd3de188b8dc0aac3a69a996", 4625017896),
    "model-00005-of-00014.safetensors": (6016, "c12e5ca231f69ddcd193bcdf812c065a4b78e4809b80b26d64d751194cfeb988", 4115586696),
    "model-00006-of-00014.safetensors": (4600, "e2d021940c9c94044218a4b70f44cb3ac7cf6060057692fa5161f590a9d6d7de", 4625017856),
    "model-00007-of-00014.safetensors": (4640, "5b3df4e224ee33f2cd0cac50536f67941ab98e705a8492da541eb5209e604939", 4060267176),
    "model-00008-of-00014.safetensors": (4640, "0787debde25a56dadcd097980c15a2bc97a1686fd276901b7e0119bf8731cc9d", 4625017896),
    "model-00009-of-00014.safetensors": (7480, "28bf062dfe06d89cf1e84833a0c490201e8e01fbb34b11c22ab5f6525f6585cb", 4170906304),
    "model-00010-of-00014.safetensors": (4640, "4a32826cd09a0f36706f3d55a5e944b8070924c0ecf16c016d7e477ba991c5a4", 4625017896),
    "model-00011-of-00014.safetensors": (6072, "4764bc73ae148c8eb6ff4f1d5cc3614dc24d0b6b9cbb562095353aedc9557568", 4115586752),
    "model-00012-of-00014.safetensors": (2496, "6787161e4d22055b2187e8c9c02685631df9d88051d3cae5d9115872217b406e", 4064660808),
    "model-00013-of-00014.safetensors": (4640, "49f25b2ab15af04e47699ca69b5a2d8ae113f847909db720771650a16bc66f73", 4625017896),
    "model-00014-of-00014.safetensors": (6056, "0a6f5f17902c8945a3cc8675d66bcea7be7e6ad333e8f74ff9273e1a87e6a508", 4115586736),
}
NUM_LAYERS = 36
NUM_EXPERTS = 128
ROWS = 2880          # down_proj output rows (hidden size)
BLOCKS = 90          # 2880 input (intermediate) features / 32 per MXFP4 block
BLOCK_BYTES = 16     # 32 FP4 codes, two per byte
COLS = BLOCKS * BLOCK_BYTES * 2  # 2880 unpacked codes per row
# Fixed selection rule: the first expert of each half of the 128-expert index range,
# identical in every layer (expert indices carry no ordering meaning; router-learned).
EXPERTS = (0, 64)
SLICE_BYTES = ROWS * BLOCKS * BLOCK_BYTES   # 4,147,200 packed bytes per expert
SLICE_CODES = 2 * SLICE_BYTES               # 8,294,400 codes per expert
EXPECTED_SAMPLES = NUM_LAYERS * len(EXPERTS)
NAME_RE = re.compile(r"^model\.layers\.(\d+)\.mlp\.experts\.down_proj_blocks$")

# Degeneracy / plausibility thresholds (probe of two 1M-code windows: every code 0..15
# present, max share 0.101, positive share 0.499/0.500, max +/- pair deviation 0.013,
# no constant rows).
MAX_CODE_SHARE = 0.25
POS_SHARE_RANGE = (0.45, 0.55)
MAX_PAIR_REL_DIFF = 0.15
MAX_CONST_ROW_FRACTION = 0.01

LO_TABLE = bytes(i & 0x0F for i in range(256))
HI_TABLE = bytes(i >> 4 for i in range(256))
FP4_VALUES = [+0.0, +0.5, +1.0, +1.5, +2.0, +3.0, +4.0, +6.0,
              -0.0, -0.5, -1.0, -1.5, -2.0, -3.0, -4.0, -6.0]


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def slice_key(layer: int, expert: int) -> str:
    return f"layer_{layer:02d}_expert_{expert:03d}"


def slice_file(download_dir: Path, key: str) -> Path:
    return download_dir / "slices" / f"{key}.u8"


def sample_rel(key: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{key}.bin"


# ---------------------------------------------------------------- unpack

def unpack(packed: bytes) -> bytes:
    """MXFP4 2-per-byte -> one code per byte; element 2j = low nibble, 2j+1 = high."""
    out = bytearray(2 * len(packed))
    out[0::2] = packed.translate(LO_TABLE)
    out[1::2] = packed.translate(HI_TABLE)
    return bytes(out)


# ---------------------------------------------------------------- headers

def parse_header(raw: bytes, shard_size: int, header_len: int) -> dict:
    """Parse a safetensors JSON header and check the data-section layout."""
    header = json.loads(raw.decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("header is not a JSON object")
    sizes = {"U8": 1, "I8": 1, "BF16": 2, "F16": 2, "F32": 4, "I32": 4, "F64": 8, "I64": 8}
    spans = []
    for name, t in header.items():
        if name == "__metadata__":
            continue
        dtype, shape, offs = t["dtype"], t["shape"], t["data_offsets"]
        if dtype not in sizes:
            raise ValueError(f"{name}: unknown dtype {dtype}")
        n = 1
        for s in shape:
            n *= int(s)
        if offs[1] - offs[0] != n * sizes[dtype]:
            raise ValueError(f"{name}: data_offsets length {offs[1]-offs[0]} != {n}*{sizes[dtype]}")
        spans.append((offs[0], offs[1], name))
    spans.sort()
    pos = 0
    for a, b, name in spans:
        if a != pos:
            raise ValueError(f"{name}: non-contiguous data section at {a} (expected {pos})")
        pos = b
    if shard_size and 8 + header_len + pos != shard_size:
        raise ValueError(f"data section ends at {8 + header_len + pos}, shard size {shard_size}")
    return header


def load_plan(download_dir: Path) -> list[dict]:
    idx_path = download_dir / "model.safetensors.index.json"
    if sha256_file(idx_path) != INDEX_SHA256:
        die("model.safetensors.index.json hash mismatch")
    idx = json.loads(idx_path.read_text())
    if idx.get("metadata", {}).get("total_size") != INDEX_TOTAL_SIZE:
        die("index total_size mismatch")
    wm = idx["weight_map"]
    headers = {}
    for shard, (n, sha, size) in SHARDS.items():
        raw_len = (download_dir / "headers" / f"{shard}.len").read_bytes()
        if len(raw_len) != 8 or struct.unpack("<Q", raw_len)[0] != n:
            die(f"{shard}: header length prefix mismatch")
        raw = (download_dir / "headers" / f"{shard}.header.json").read_bytes()
        if len(raw) != n or sha256_bytes(raw) != sha:
            die(f"{shard}: header bytes mismatch")
        try:
            headers[shard] = parse_header(raw, size, n)
        except (ValueError, KeyError) as exc:
            die(f"{shard}: {exc}")
    for name, shard in wm.items():
        if shard not in headers or name not in headers[shard]:
            die(f"index maps {name} to {shard} but the header lacks it")
    for shard, h in headers.items():
        for name in h:
            if name != "__metadata__" and wm.get(name) != shard:
                die(f"{name} in {shard} header but index maps it to {wm.get(name)}")
    tensors = {}
    for name in wm:
        m = NAME_RE.match(name)
        if m:
            tensors[int(m.group(1))] = name
    if sorted(tensors) != list(range(NUM_LAYERS)):
        die(f"down_proj_blocks layers {sorted(tensors)} != 0..{NUM_LAYERS-1}")
    plan = []
    for layer in range(NUM_LAYERS):
        name = tensors[layer]
        shard = wm[name]
        t = headers[shard][name]
        if t["dtype"] != "U8" or t["shape"] != [NUM_EXPERTS, ROWS, BLOCKS, BLOCK_BYTES]:
            die(f"{name}: dtype/shape {t['dtype']} {t['shape']} != U8 [{NUM_EXPERTS},{ROWS},{BLOCKS},{BLOCK_BYTES}]")
        sname = name[: -len("_blocks")] + "_scales"
        ts = headers[wm[sname]][sname]
        if ts["dtype"] != "U8" or ts["shape"] != [NUM_EXPERTS, ROWS, BLOCKS]:
            die(f"{sname}: unexpected companion scales {ts['dtype']} {ts['shape']}")
        n = SHARDS[shard][0]
        o0, o1 = t["data_offsets"]
        if o1 - o0 != NUM_EXPERTS * SLICE_BYTES:
            die(f"{name}: tensor length {o1-o0}")
        for e in EXPERTS:
            start = 8 + n + o0 + e * SLICE_BYTES
            plan.append({
                "key": slice_key(layer, e), "layer": layer, "expert": e, "tensor": name,
                "shard": shard, "start": start, "end": start + SLICE_BYTES - 1,
                "length": SLICE_BYTES,
            })
    if len(plan) != EXPECTED_SAMPLES:
        die(f"planned {len(plan)} slices, expected {EXPECTED_SAMPLES}")
    return plan


# ---------------------------------------------------------------- stats

def code_stats(codes: bytes) -> dict:
    if len(codes) != SLICE_CODES:
        raise ValueError(f"code count {len(codes)} != {SLICE_CODES}")
    counts = [codes.count(bytes([k])) for k in range(16)]
    if sum(counts) != len(codes):
        raise ValueError("codes outside 0..15")
    total = len(codes)
    pos, neg = sum(counts[1:8]), sum(counts[9:16])
    pair = [abs(counts[m] - counts[m + 8]) / max(1, counts[m] + counts[m + 8]) for m in range(8)]
    const_rows = 0
    for i in range(ROWS):
        row = codes[i * COLS:(i + 1) * COLS]
        if row.count(row[:1]) == COLS:
            const_rows += 1
    h0 = -sum(c / total * math.log2(c / total) for c in counts if c)
    mode = max(range(16), key=lambda k: (counts[k], -k))
    return {
        "min": min(k for k in range(16) if counts[k]), "max": max(k for k in range(16) if counts[k]),
        "distinct": sum(1 for c in counts if c), "mode": mode,
        "modal_share": round(counts[mode] / total, 6),
        "positive_share": round(pos / max(1, pos + neg), 6),
        "max_pair_rel_diff": round(max(pair), 6),
        "constant_rows": const_rows, "h0_bits": round(h0, 4),
        "histogram": counts,
    }


def check_stats(key: str, st: dict) -> list[str]:
    errs = []
    if st["distinct"] != 16:
        errs.append(f"{key}: only {st['distinct']} distinct FP4 codes")
    if st["modal_share"] > MAX_CODE_SHARE:
        errs.append(f"{key}: code {st['mode']} covers {st['modal_share']:.3f}")
    if not (POS_SHARE_RANGE[0] <= st["positive_share"] <= POS_SHARE_RANGE[1]):
        errs.append(f"{key}: positive share {st['positive_share']:.3f} not mirrored")
    if st["max_pair_rel_diff"] > MAX_PAIR_REL_DIFF:
        errs.append(f"{key}: +/- magnitude pair deviation {st['max_pair_rel_diff']:.3f}")
    if st["constant_rows"] > MAX_CONST_ROW_FRACTION * ROWS:
        errs.append(f"{key}: {st['constant_rows']} constant rows")
    return errs


# ---------------------------------------------------------------- commands

def cmd_plan(a) -> None:
    for p in load_plan(Path(a.download_dir)):
        print(f"{p['key']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}")


def cmd_check(a) -> None:
    data = Path(a.file).read_bytes()
    if len(data) != SLICE_BYTES:
        die(f"{a.key}: packed length {len(data)} != {SLICE_BYTES}")
    try:
        st = code_stats(unpack(data))
    except ValueError as exc:
        die(f"{a.key}: {exc}")
    errs = check_stats(a.key, st)
    if errs:
        die("; ".join(errs))
    print(f"ok {a.key} mode={st['mode']}({st['modal_share']:.3f}) pos={st['positive_share']:.4f} "
          f"pairdev={st['max_pair_rel_diff']:.4f} H0={st['h0_bits']}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    lines = ["key\ttensor\tshard\tabs_start\tabs_end\tbytes\tsha256"]
    for p in plan:
        f = slice_file(d, p["key"])
        if not f.is_file() or f.stat().st_size != p["length"]:
            die(f"missing or truncated {f}")
        data = f.read_bytes()
        errs = check_stats(p["key"], code_stats(unpack(data)))
        if errs:
            die("; ".join(errs))
        lines.append(f"{p['key']}\t{p['tensor']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}\t{sha256_bytes(data)}")
    extra = sorted(set(x.name for x in (d / "slices").iterdir()) - {f"{p['key']}.u8" for p in plan})
    if extra:
        die(f"unexpected files in slices/: {extra[:5]}")
    (d / "downloaded_slices.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} expert slices, {sum(p['length'] for p in plan)} packed bytes")


def cmd_build(a) -> None:
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    plan = load_plan(d)
    tsv = d / "downloaded_slices.tsv"
    if not tsv.is_file():
        die("downloaded_slices.tsv missing; run download.sh")
    recorded = {ln.split("\t")[0]: ln.split("\t")[6] for ln in tsv.read_text().splitlines()[1:]}
    sd = data_root / "samples" / DATASET_ID / SERIES_ID
    sd.mkdir(parents=True, exist_ok=True)
    for old in sd.glob("*"):
        old.unlink()
    rows, stats = [], {"dataset_id": DATASET_ID, "revision": REVISION, "experts": list(EXPERTS), "samples": []}
    pooled = [0] * 16
    for p in plan:
        packed = slice_file(d, p["key"]).read_bytes()
        psha = sha256_bytes(packed)
        if recorded.get(p["key"]) != psha:
            die(f"{p['key']}: packed bytes differ from downloaded_slices.tsv")
        codes = unpack(packed)
        st = code_stats(codes)
        errs = check_stats(p["key"], st)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["key"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(codes)
        os.replace(tmp, out)
        for k in range(16):
            pooled[k] += st["histogram"][k]
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
            "shape": [ROWS, COLS], "axes": ["output_row", "input_feature"],
            "layer": p["layer"], "expert": p["expert"],
            "source_field": f"{p['tensor']}[{p['expert']}] (FP4 E2M1 codes, low nibble first)",
            "source_file": p["shard"], "source_byte_range": [p["start"], p["end"]],
            "revision": REVISION, "packed_sha256": psha, "sha256": sha256_bytes(codes),
            "minimum": st["min"], "maximum": st["max"], "distinct_codes": st["distinct"],
            "modal_code": st["mode"], "modal_share": st["modal_share"],
            "positive_share": st["positive_share"], "h0_bits": st["h0_bits"],
        })
        stats["samples"].append({"key": p["key"], **st})
        print(f"wrote {rel} mode={st['mode']}({st['modal_share']:.4f}) pos={st['positive_share']:.4f} "
              f"pairdev={st['max_pair_rel_diff']:.4f} constrows={st['constant_rows']} H0={st['h0_bits']}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    tot = sum(pooled)
    stats["pooled"] = {
        "samples": len(rows), "bytes": tot,
        "shares": [round(c / tot, 6) for c in pooled],
        "h0_bits": round(-sum(c / tot * math.log2(c / tot) for c in pooled if c), 4),
        "modal_share_range": [min(r["modal_share"] for r in rows), max(r["modal_share"] for r in rows)],
        "positive_share_range": [min(r["positive_share"] for r in rows), max(r["positive_share"] for r in rows)],
    }
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {tot} bytes; pooled shares {stats['pooled']['shares']} H0 {stats['pooled']['h0_bits']}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # Independent re-derivation of the slice set from index + headers.
    wm = json.loads((d / "model.safetensors.index.json").read_text())["weight_map"]
    hdrs = {}
    for shard, (n, sha, _size) in SHARDS.items():
        raw = (d / "headers" / f"{shard}.header.json").read_bytes()
        if sha256_bytes(raw) != sha:
            die(f"{shard}: header hash mismatch")
        hdrs[shard] = json.loads(raw)
    expected = {}
    for name, shard in wm.items():
        m = NAME_RE.match(name)
        if not m:
            continue
        layer = int(m.group(1))
        t = hdrs[shard][name]
        if t["dtype"] != "U8" or t["shape"] != [NUM_EXPERTS, ROWS, BLOCKS, BLOCK_BYTES]:
            die(f"{name}: dtype/shape changed")
        base = 8 + SHARDS[shard][0] + t["data_offsets"][0]
        for e in EXPERTS:
            key = slice_key(layer, e)
            expected[sample_rel(key)] = (key, layer, e, shard, base + e * SLICE_BYTES)
    if len(expected) != EXPECTED_SAMPLES:
        die(f"derived {len(expected)} samples, expected {EXPECTED_SAMPLES}")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_SAMPLES or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived slice set")
    hashes, total = set(), 0
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            die(f"unexpected sample {rel}")
        key, layer, e, shard, start = expected[rel]
        if (r["layer"], r["expert"], r["source_file"], r["source_byte_range"][0]) != (layer, e, shard, start):
            die(f"{rel}: index provenance mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", SLICE_CODES), ("value_count", SLICE_CODES)):
            if r[k] != v:
                die(f"{rel}: {k}={r[k]!r}")
        out = (data_root / rel).read_bytes()
        packed = slice_file(d, key).read_bytes()
        if len(out) != SLICE_CODES or len(packed) != SLICE_BYTES:
            die(f"{rel}: length mismatch")
        # Different code path: re-pack via big-integer arithmetic. Each output byte
        # must be < 16; then lo + 16*hi has no carries, so the little-endian integers
        # satisfy int(packed) == int(out[0::2]) + (int(out[1::2]) << 4).
        lo, hi = out[0::2], out[1::2]
        if max(out) > 15:
            die(f"{rel}: code above 15")
        if int.from_bytes(lo, "little") + (int.from_bytes(hi, "little") << 4) != int.from_bytes(packed, "little"):
            die(f"{rel}: codes do not re-pack to the source slice")
        # Scalar spot check of the first and last 64 bytes against the reference rule.
        for j in list(range(64)) + list(range(SLICE_BYTES - 64, SLICE_BYTES)):
            if out[2 * j] != packed[j] & 0x0F or out[2 * j + 1] != packed[j] >> 4:
                die(f"{rel}: nibble order mismatch at byte {j}")
        sha = sha256_bytes(out)
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        st = code_stats(out)
        if (st["min"], st["max"], st["distinct"]) != (r["minimum"], r["maximum"], r["distinct_codes"]):
            die(f"{rel}: min/max/distinct mismatch")
        if abs(st["modal_share"] - r["modal_share"]) > 1e-5:
            die(f"{rel}: modal share mismatch")
        errs = check_stats(rel, st)
        if errs:
            die("; ".join(errs))
        total += len(out)
    man = tomllib.loads(Path(a.manifest).read_text())
    ms = {s["id"]: s for s in man["series"]}
    if set(ms) != {SERIES_ID}:
        die(f"manifest series {sorted(ms)} != [{SERIES_ID}]")
    if ms[SERIES_ID]["sample_count"] != len(rows) or ms[SERIES_ID]["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {ms[SERIES_ID]['sample_count']}/{ms[SERIES_ID]['total_size_bytes']} != {len(rows)}/{total}")
    print(f"verify ok: {len(rows)} samples, {total} bytes")


def cmd_selftest(a) -> None:
    """Synthetic safetensors: header parse, contiguity, slicing, nibble order, stats."""
    import random
    rng = random.Random(11)
    # 1. nibble order on hand-made bytes: 0x2F -> [15, 2]; 0x80 -> [0, 8]
    assert unpack(bytes([0x2F, 0x80, 0x00, 0xFF])) == bytes([15, 2, 0, 8, 0, 0, 15, 15])
    # 2. reference dequantizer transcription (gpt_oss/torch/weights.py L107-112) on random
    #    bytes: dequantized[2j] = lut[b & 0x0F], dequantized[2j+1] = lut[b >> 4]
    pk = bytes(rng.randrange(256) for _ in range(4096))
    ref = []
    for b in pk:
        ref.append(FP4_VALUES[b & 0x0F])
        ref.append(FP4_VALUES[b >> 4])
    got = [FP4_VALUES[c] for c in unpack(pk)]
    assert all(math.copysign(1, x) == math.copysign(1, y) and x == y for x, y in zip(ref, got))
    # 3. synthetic safetensors with a tiny [E=3, R=2, G=2, 16] blocks tensor
    E, R, G = 3, 2, 2
    tensors = {
        "a.weight": ("BF16", [3, 4], bytes(rng.randrange(256) for _ in range(24))),
        "x.down_proj_blocks": ("U8", [E, R, G, 16], bytes(rng.randrange(256) for _ in range(E * R * G * 16))),
        "x.down_proj_scales": ("U8", [E, R, G], bytes(rng.choice([120, 121, 122]) for _ in range(E * R * G))),
    }
    hdr, blob, pos = {}, b"", 0
    for name, (dt, shape, data) in tensors.items():
        hdr[name] = {"dtype": dt, "shape": shape, "data_offsets": [pos, pos + len(data)]}
        blob += data
        pos += len(data)
    hj = json.dumps(hdr).encode()
    hj += b" " * (-len(hj) % 8)
    fileb = struct.pack("<Q", len(hj)) + hj + blob
    n = struct.unpack("<Q", fileb[:8])[0]
    h = parse_header(fileb[8:8 + n], len(fileb), n)
    o0 = h["x.down_proj_blocks"]["data_offsets"][0]
    sl = R * G * 16
    full = tensors["x.down_proj_blocks"][2]
    for e in range(E):
        st = 8 + n + o0 + e * sl
        assert fileb[st:st + sl] == full[e * sl:(e + 1) * sl], e
    bad = dict(hdr)
    bad["a.weight"] = {"dtype": "BF16", "shape": [3, 4], "data_offsets": [0, 20]}
    try:
        parse_header(json.dumps(bad).encode(), 0, 0)
        raise AssertionError("bad length not caught")
    except ValueError:
        pass
    # 4. stats on a full-size synthetic slice drawn from a mirrored comb distribution
    w = [59, 80, 100, 56, 84, 61, 43, 15]
    pop = list(range(16))
    weights = w + w
    synth_codes = bytes(rng.choices(pop, weights=weights, k=SLICE_CODES))
    lo, hi = synth_codes[0::2], synth_codes[1::2]
    synth_packed = bytes(x | (y << 4) for x, y in zip(lo, hi))
    assert unpack(synth_packed) == synth_codes
    stt = code_stats(synth_codes)
    assert not check_stats("synth", stt), check_stats("synth", stt)
    # degenerate inputs must fail
    assert check_stats("z", code_stats(bytes(SLICE_CODES)))
    skew = bytes(rng.choices(pop, weights=w + [x // 3 for x in w], k=SLICE_CODES))
    assert check_stats("skew", code_stats(skew))
    Path(a.out).write_bytes(fileb)
    print(f"selftest ok: nibble order, reference LUT, header/slicing, stats "
          f"(synthetic mode {stt['mode']} share {stt['modal_share']}, pos {stt['positive_share']})")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("plan", "validate", "build", "verify"):
        p = sub.add_parser(c)
        p.add_argument("--download-dir", required=True)
        if c in ("build", "verify"):
            p.add_argument("--data-root", required=True)
        if c == "build":
            p.add_argument("--stats", required=True)
        if c == "verify":
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("check")
    p.add_argument("--key", required=True)
    p.add_argument("--file", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--out", required=True)
    a = ap.parse_args()
    {"plan": cmd_plan, "check": cmd_check, "validate": cmd_validate, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
