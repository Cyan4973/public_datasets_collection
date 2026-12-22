#!/usr/bin/env python3
"""IntelLabs sqft-mistral-7b-v0.3-60-base (Wanda 60%) self_attn.v_proj F16 tensors.

Pure standard library. Network I/O is done by download.sh with curl; this
script only parses what curl fetched.

Subcommands
  check-api  assert the Hub API revision document (sha, license, LFS pointers)
  plan       parse index.json + the three pinned safetensors headers and print
             one TSV line per v_proj tensor: name shard abs_start abs_end len
  check      semantic check of one downloaded tensor file
  validate   check every downloaded tensor and write downloaded_tensors.tsv
  build      emit samples + index + ingest stats
  verify     independently re-derive and check the output
  selftest   exercise header parsing, slicing, f16 decoding and the checks on a
             synthetic safetensors file
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import re
import struct
import sys
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_intellabs_sqft_mistral7b_v03_wanda60_v_proj_f16"
SERIES_ID = "sqft_mistral7b_v03_wanda60_v_proj_weight_f16"
REPO = "IntelLabs/sqft-mistral-7b-v0.3-60-base"
REVISION = "b2d0bf095f669ec5adcfdb4ca06a586bf570a289"
INDEX_SHA256 = "e489ba553b87cde188d921b1a8283c2e0b9d33d635b88147d96ff0fcd6250016"
INDEX_TOTAL_SIZE = 14496047104
INDEX_TENSORS = 291
# shard -> (header_len N, JSON header sha256, full shard size, LFS sha256, expected v_proj count)
SHARDS = {
    "model-00001-of-00003.safetensors": (
        11128, "60b9e95cb74c5a952868a82365ec730ebe3c4f0dde851c7fe9d372802459c456", 4949453696,
        "d4e7f78bff70134c5373a426102a746d88971e3767c7673b8519e65dd1cbe25a", 11),
    "model-00002-of-00003.safetensors": (
        12248, "fdcccac7d52776b53fa534d233427840c2a55b6127d7d2fa600d9064bdc6f4ce", 4999819232,
        "73c04ddfa9526cfb7a950b877bf5bd0f72388e61a4f20f6c53d66370b7c088b9", 12),
    "model-00003-of-00003.safetensors": (
        10136, "e42c7803096eb62c5726f348cf6e513caffd272597b909995ea35778e5f2513f", 4546807712,
        "68971f9dd2c6b47e4b0fc4eb43e0e4f0ff3ee695abc5dfcd2585642a6591b1eb", 9),
}
NUM_LAYERS = 32
ROWS, COLS = 1024, 4096  # [out_features = 8 KV heads x 128, in_features = hidden 4096]
SHAPE = [ROWS, COLS]
NAME_RE = re.compile(r"^model\.layers\.(\d+)\.self_attn\.v_proj\.weight$")
TENSOR_BYTES = ROWS * COLS * 2
EXPECTED_TOTAL_BYTES = NUM_LAYERS * TENSOR_BYTES  # 268,435,456
AXES = ["out_features", "in_features"]

# Wanda prunes int(4096 * 0.6) = 2457 weights per output row (comparison group
# = one row). Probes of layers 0/15/31: every row has exactly 2457 zeros.
# A tiny tolerance above 2457 admits originally-zero survivors; anything else
# means the tensor is not the documented Wanda-60% output.
ROW_ZEROS_MIN = 2457
ROW_ZEROS_MAX = 2465
MIN_DISTINCT = 1000
MAX_PLAUSIBLE_ABS = 4.0


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def tensor_file(download_dir: Path, name: str) -> Path:
    return download_dir / "tensors" / f"{name}.f16"


def sample_rel(layer: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/layer_{layer:02d}_self_attn_v_proj.bin"


# ---------------------------------------------------------------- headers

DTYPE_SIZES = {"U8": 1, "I8": 1, "BF16": 2, "F16": 2, "F32": 4, "I32": 4, "F64": 8, "I64": 8}


def parse_header(raw: bytes, shard_size: int, header_len: int) -> dict:
    """Parse a safetensors JSON header and check the data-section layout."""
    header = json.loads(raw.decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("header is not a JSON object")
    spans = []
    for name, t in header.items():
        if name == "__metadata__":
            continue
        dtype, shape, offs = t["dtype"], t["shape"], t["data_offsets"]
        if dtype not in DTYPE_SIZES:
            raise ValueError(f"{name}: unknown dtype {dtype}")
        n = 1
        for s in shape:
            n *= int(s)
        if offs[1] - offs[0] != n * DTYPE_SIZES[dtype]:
            raise ValueError(f"{name}: data_offsets length {offs[1]-offs[0]} != {n}*{DTYPE_SIZES[dtype]}")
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
    if len(wm) != INDEX_TENSORS:
        die(f"index lists {len(wm)} tensors, expected {INDEX_TENSORS}")
    headers = {}
    for shard, (n, sha, size, _, _) in SHARDS.items():
        raw_len = (download_dir / "headers" / f"{shard}.len").read_bytes()
        if len(raw_len) != 8 or struct.unpack("<Q", raw_len)[0] != n:
            die(f"{shard}: header length prefix mismatch")
        raw = (download_dir / "headers" / f"{shard}.header.json").read_bytes()
        if len(raw) != n or hashlib.sha256(raw).hexdigest() != sha:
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
    plan = []
    per_shard = Counter()
    for name in sorted(wm):
        m = NAME_RE.match(name)
        if not m:
            continue
        layer = int(m.group(1))
        shard = wm[name]
        t = headers[shard][name]
        if t["dtype"] != "F16" or t["shape"] != SHAPE:
            die(f"{name}: dtype/shape {t['dtype']} {t['shape']} != F16 {SHAPE}")
        n = SHARDS[shard][0]
        o0, o1 = t["data_offsets"]
        per_shard[shard] += 1
        plan.append({
            "name": name, "layer": layer, "shard": shard, "shape": t["shape"],
            "start": 8 + n + o0, "end": 8 + n + o1 - 1, "length": o1 - o0,
        })
    if sorted(p["layer"] for p in plan) != list(range(NUM_LAYERS)):
        die("v_proj tensors do not cover layers 0..31 exactly once")
    for shard, spec in SHARDS.items():
        if per_shard[shard] != spec[4]:
            die(f"{shard}: {per_shard[shard]} v_proj tensors, expected {spec[4]}")
    if sum(p["length"] for p in plan) != EXPECTED_TOTAL_BYTES:
        die("planned total bytes mismatch")
    plan.sort(key=lambda p: p["layer"])
    return plan


# ---------------------------------------------------------------- stats (struct '<e' path)

def tensor_stats(data: bytes, shape: list[int]) -> dict:
    rows, cols = shape
    n = rows * cols
    if len(data) != 2 * n:
        raise ValueError(f"length {len(data)} != 2*prod(shape) {2 * n}")
    bits = array.array("H")
    bits.frombytes(data)
    if sys.byteorder != "little":
        bits.byteswap()
    counts = Counter(bits)
    nonfinite = sum(c for b, c in counts.items() if (b & 0x7C00) == 0x7C00)
    pos_zero = counts.get(0x0000, 0)
    neg_zero = counts.get(0x8000, 0)
    zeros = pos_zero + neg_zero
    row_zero_min, row_zero_max = cols + 1, -1
    const_rows = 0
    for r in range(rows):
        row = bits[r * cols:(r + 1) * cols]
        z = row.count(0) + row.count(0x8000)
        row_zero_min = min(row_zero_min, z)
        row_zero_max = max(row_zero_max, z)
        if z == cols or row.count(row[0]) == cols:
            const_rows += 1
    nonzero_codes = {b: c for b, c in counts.items() if b & 0x7FFF and (b & 0x7C00) != 0x7C00}
    nonzero_n = sum(nonzero_codes.values())
    # width diagnostic: nonzero values whose low 3 binary16 mantissa bits are set,
    # i.e. values that a bfloat16 (7 explicit mantissa bits) could not hold exactly
    # in the normal range. Subnormal binary16 values are tested via float32 round trip.
    not_bf16_exact = 0
    subnormal = 0
    for b, c in nonzero_codes.items():
        if (b & 0x7C00) == 0:
            subnormal += c
        f = struct.unpack("<e", struct.pack("<H", b))[0]
        if struct.unpack("<I", struct.pack("<f", f))[0] & 0xFFFF:
            not_bf16_exact += c
    vals = [struct.unpack("<e", struct.pack("<H", b))[0] for b in counts if (b & 0x7C00) != 0x7C00]
    mode_bits, mode_n = counts.most_common(1)[0]
    h0 = -sum(c / n * math.log2(c / n) for c in counts.values())
    return {
        "min": min(vals) if vals else None,
        "max": max(vals) if vals else None,
        "nonfinite": nonfinite,
        "pos_zero": pos_zero, "neg_zero": neg_zero,
        "zero_fraction": round(zeros / n, 6),
        "row_zero_min": row_zero_min, "row_zero_max": row_zero_max,
        "constant_rows": const_rows,
        "distinct": len(counts),
        "mode_bits": mode_bits, "modal_share": round(mode_n / n, 6),
        "h0_bits": round(h0, 4),
        "nonzero": nonzero_n, "subnormal_nonzero": subnormal,
        "nonzero_not_bf16_exact": not_bf16_exact,
    }


def check_stats(name: str, st: dict) -> list[str]:
    errs = []
    if st["nonfinite"]:
        errs.append(f"{name}: {st['nonfinite']} NaN/Inf values")
    if not (ROW_ZEROS_MIN <= st["row_zero_min"] and st["row_zero_max"] <= ROW_ZEROS_MAX):
        errs.append(f"{name}: per-row zero count {st['row_zero_min']}..{st['row_zero_max']} outside "
                    f"{ROW_ZEROS_MIN}..{ROW_ZEROS_MAX} (not Wanda 60% per-row pruning)")
    if st["max"] is not None and max(abs(st["max"]), abs(st["min"])) > MAX_PLAUSIBLE_ABS:
        errs.append(f"{name}: |w| up to {max(abs(st['max']), abs(st['min']))} above plausible {MAX_PLAUSIBLE_ABS}")
    if st["distinct"] < MIN_DISTINCT:
        errs.append(f"{name}: only {st['distinct']} distinct codes")
    if st["constant_rows"]:
        errs.append(f"{name}: {st['constant_rows']} constant rows")
    return errs


# ---------------------------------------------------------------- independent f16 decode (verify)

def f16_bits_to_float(h: int) -> float:
    """Exact IEEE binary16 decode from the bit pattern (no struct '<e')."""
    e = (h >> 10) & 0x1F
    m = h & 0x3FF
    if e == 0x1F:
        mag = math.nan if m else math.inf
    else:
        mag = math.ldexp(m, -24) if e == 0 else math.ldexp(1024 + m, e - 25)
    return -mag if h & 0x8000 else mag


# ---------------------------------------------------------------- commands

def cmd_check_api(a) -> None:
    d = json.loads(Path(a.file).read_text())
    if d.get("sha") != REVISION:
        die(f"API revision {d.get('sha')} != {REVISION}")
    if d.get("gated") not in (False, None) or d.get("private"):
        die("repository is gated or private")
    if (d.get("cardData") or {}).get("license") != "apache-2.0":
        die("cardData.license is not apache-2.0")
    sib = {s["rfilename"]: s for s in d.get("siblings", [])}
    for shard, (_, _, size, lfs_sha, _) in SHARDS.items():
        lfs = (sib.get(shard) or {}).get("lfs") or {}
        if lfs.get("sha256") != lfs_sha or int(lfs.get("size", -1)) != size:
            die(f"{shard}: LFS pointer changed ({lfs})")
    print("hub API ok: revision pinned, apache-2.0, not gated/private, 3 shard LFS sha256/size match")


def cmd_plan(a) -> None:
    for p in load_plan(Path(a.download_dir)):
        print(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}")


def cmd_check(a) -> None:
    plan = {p["name"]: p for p in load_plan(Path(a.download_dir))}
    if a.name not in plan:
        die(f"{a.name} not in plan")
    p = plan[a.name]
    data = Path(a.file).read_bytes()
    try:
        st = tensor_stats(data, p["shape"])
    except ValueError as exc:
        die(f"{a.name}: {exc}")
    errs = check_stats(a.name, st)
    if errs:
        die("; ".join(errs))
    print(f"ok {a.name} len={len(data)} range={st['min']:.4g}..{st['max']:.4g} zero_frac={st['zero_fraction']} "
          f"row_zeros={st['row_zero_min']}..{st['row_zero_max']} neg_zero={st['neg_zero']} distinct={st['distinct']} "
          f"not_bf16_exact={st['nonzero_not_bf16_exact']}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    lines = ["name\tshard\tabs_start\tabs_end\tbytes\tsha256"]
    total = 0
    hashes = set()
    for p in plan:
        f = tensor_file(d, p["name"])
        if not f.is_file() or f.stat().st_size != p["length"]:
            die(f"missing or truncated {f}")
        data = f.read_bytes()
        errs = check_stats(p["name"], tensor_stats(data, p["shape"]))
        if errs:
            die("; ".join(errs))
        sha = hashlib.sha256(data).hexdigest()
        if sha in hashes:
            die(f"{p['name']}: duplicate tensor bytes")
        hashes.add(sha)
        lines.append(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}\t{sha}")
        total += p["length"]
    extra = sorted(set(x.name for x in (d / "tensors").iterdir()) - {tensor_file(d, p["name"]).name for p in plan})
    if extra:
        die(f"unexpected files in tensors/: {extra[:5]}")
    (d / "downloaded_tensors.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} v_proj tensors, {total} bytes, {len(hashes)} distinct sha256")


def cmd_build(a) -> None:
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    plan = load_plan(d)
    tsv = d / "downloaded_tensors.tsv"
    if not tsv.is_file():
        die("downloaded_tensors.tsv missing; run download.sh")
    recorded = {}
    for line in tsv.read_text().splitlines()[1:]:
        f = line.split("\t")
        recorded[f[0]] = f[5]
    sd = data_root / "samples" / DATASET_ID / SERIES_ID
    sd.mkdir(parents=True, exist_ok=True)
    for old in sd.glob("*"):
        if old.is_file():
            old.unlink()
    rows = []
    stats = {"dataset_id": DATASET_ID, "revision": REVISION, "tensors": []}
    for p in plan:
        data = tensor_file(d, p["name"]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if recorded.get(p["name"]) != sha:
            die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
        st = tensor_stats(data, p["shape"])
        errs = check_stats(p["name"], st)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["layer"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        n = len(data) // 2
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 16, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": n,
            "shape": p["shape"], "axes": AXES, "layer": p["layer"],
            "source_field": p["name"], "source_file": p["shard"],
            "source_byte_range": [p["start"], p["end"]], "revision": REVISION, "sha256": sha,
            "minimum": st["min"], "maximum": st["max"], "distinct_values": st["distinct"],
            "zero_fraction": st["zero_fraction"], "negative_zero_count": st["neg_zero"],
            "row_zero_min": st["row_zero_min"], "row_zero_max": st["row_zero_max"],
            "nonzero_not_bf16_exact": st["nonzero_not_bf16_exact"],
        })
        stats["tensors"].append({"name": p["name"], **st})
        print(f"wrote {rel} range={st['min']:.4g}..{st['max']:.4g} zero_frac={st['zero_fraction']} "
              f"row_zeros={st['row_zero_min']}..{st['row_zero_max']} neg_zero={st['neg_zero']} "
              f"distinct={st['distinct']} H0={st['h0_bits']} subnormal={st['subnormal_nonzero']} "
              f"not_bf16_exact={st['nonzero_not_bf16_exact']}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    stats["total_samples"] = len(rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["min"] = min(r["minimum"] for r in rows)
    stats["max"] = max(r["maximum"] for r in rows)
    stats["negative_zero_total"] = sum(r["negative_zero_count"] for r in rows)
    stats["nonzero_not_bf16_exact_total"] = sum(r["nonzero_not_bf16_exact"] for r in rows)
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes, values {stats['min']:.4g}..{stats['max']:.4g}, "
          f"negative zeros {stats['negative_zero_total']}, nonzero values not bf16-exact "
          f"{stats['nonzero_not_bf16_exact_total']}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # independent re-derivation of the tensor set from the index and the raw headers
    if sha256_file(d / "model.safetensors.index.json") != INDEX_SHA256:
        die("index hash mismatch")
    idx = json.loads((d / "model.safetensors.index.json").read_text())["weight_map"]
    hdrs = {}
    for shard, (n, sha, _, _, _) in SHARDS.items():
        raw = (d / "headers" / f"{shard}.header.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            die(f"{shard}: header hash mismatch")
        hdrs[shard] = (n, json.loads(raw))
    expected = {}
    for name, shard in idx.items():
        m = NAME_RE.match(name)
        if not m:
            continue
        n, h = hdrs[shard]
        t = h[name]
        if t["dtype"] != "F16" or t["shape"] != SHAPE:
            die(f"{name}: dtype/shape {t['dtype']} {t['shape']}")
        o0, o1 = t["data_offsets"]
        expected[sample_rel(int(m.group(1)))] = (name, shard, o1 - o0, [8 + n + o0, 8 + n + o1 - 1])
    if len(expected) != NUM_LAYERS:
        die(f"expected {NUM_LAYERS} tensors, derived {len(expected)}")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != NUM_LAYERS or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived tensor set")
    hashes = set()
    count = total = neg_zero_total = 0
    gmin, gmax = math.inf, -math.inf
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            die(f"unexpected sample {rel}")
        name, shard, length, brange = expected[rel]
        if r["series_id"] != SERIES_ID or r["source_field"] != name or r["shape"] != SHAPE \
                or r["source_file"] != shard or r["source_byte_range"] != brange:
            die(f"{rel}: index metadata mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "float"), ("bit_width", 16),
                     ("float_format", "ieee754"), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != v:
                die(f"{rel}: {k}={r.get(k)!r}")
        out = (data_root / rel).read_bytes()
        src = tensor_file(d, name).read_bytes()
        nval = ROWS * COLS
        if out != src or len(out) != length or length != 2 * nval \
                or r["sample_size_bytes"] != length or r["value_count"] != nval:
            die(f"{rel}: sample bytes/length differ from source tensor")
        sha = hashlib.sha256(out).hexdigest()
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        # separate code path: int.from_bytes per element + hand-written decoder
        hist = Counter()
        row_min, row_max = COLS + 1, -1
        for rr in range(ROWS):
            base = 2 * rr * COLS
            z = 0
            first = None
            same = True
            for i in range(base, base + 2 * COLS, 2):
                b = out[i] | (out[i + 1] << 8)
                hist[b] += 1
                if b == 0 or b == 0x8000:
                    z += 1
                if first is None:
                    first = b
                elif b != first:
                    same = False
            if same:
                die(f"{rel}: row {rr} constant")
            row_min, row_max = min(row_min, z), max(row_max, z)
        if row_min < ROW_ZEROS_MIN or row_max > ROW_ZEROS_MAX:
            die(f"{rel}: per-row zeros {row_min}..{row_max} outside {ROW_ZEROS_MIN}..{ROW_ZEROS_MAX}")
        if row_min != r["row_zero_min"] or row_max != r["row_zero_max"]:
            die(f"{rel}: per-row zero counts differ from index")
        zeros = hist.get(0, 0) + hist.get(0x8000, 0)
        if abs(zeros / nval - r["zero_fraction"]) > 1e-6 or hist.get(0x8000, 0) != r["negative_zero_count"]:
            die(f"{rel}: zero fraction / negative-zero count mismatch")
        neg_zero_total += hist.get(0x8000, 0)
        vals = []
        for b in hist:
            if (b & 0x7C00) == 0x7C00:
                die(f"{rel}: inf/NaN pattern 0x{b:04x}")
            vals.append(f16_bits_to_float(b))
        lo, hi = min(vals), max(vals)
        if lo != r["minimum"] or hi != r["maximum"]:
            die(f"{rel}: min/max {lo}/{hi} != index {r['minimum']}/{r['maximum']}")
        if len(hist) != r["distinct_values"] or len(hist) < MIN_DISTINCT:
            die(f"{rel}: distinct codes {len(hist)} (index {r['distinct_values']})")
        if not (lo < 0 < hi) or max(-lo, hi) > MAX_PLAUSIBLE_ABS:
            die(f"{rel}: implausible weight range {lo}..{hi}")
        gmin, gmax = min(gmin, lo), max(gmax, hi)
        count += 1
        total += length
    if total != EXPECTED_TOTAL_BYTES:
        die(f"total bytes {total} != {EXPECTED_TOTAL_BYTES}")
    man = tomllib.loads(Path(a.manifest).read_text())
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != {SERIES_ID}:
        die(f"manifest series set {sorted(mseries)} != [{SERIES_ID}]")
    s = mseries[SERIES_ID]
    if s["sample_count"] != count or s["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {count}/{total}")
    if s.get("float_format") != "ieee754" or s.get("role") != "primary":
        die("manifest float_format must be ieee754 and role primary")
    print(f"verify ok: {count} samples, {total} bytes, {len(hashes)} distinct sha256, values {gmin:.4g}..{gmax:.4g}, "
          f"negative zeros {neg_zero_total}")


def cmd_selftest(a) -> None:
    """Synthetic safetensors with Wanda-like 60% per-row pruned F16 tensors."""
    import random
    rng = random.Random(7)
    rows, cols = 8, 4096
    k = int(cols * 0.6)

    def pruned(seed_shift: float) -> bytes:
        vals = []
        for _ in range(rows):
            w = [rng.gauss(0, 0.01) + seed_shift for _ in range(cols)]
            order = sorted(range(cols), key=lambda i: abs(w[i]))
            for i in order[:k]:
                w[i] = 0.0
            vals.extend(w)
        return struct.pack(f"<{len(vals)}e", *vals)

    tensors = {
        "model.layers.0.self_attn.k_proj.weight": ("F16", [rows, cols], pruned(0.0)),
        "model.layers.0.self_attn.v_proj.weight": ("F16", [rows, cols], pruned(0.0)),
        "model.layers.0.input_layernorm.weight": ("F16", [cols], struct.pack(f"<{cols}e", *[1.0] * cols)),
    }
    hdr, blob, pos = {"__metadata__": {"format": "pt"}}, b"", 0
    for name, (dt, shape, data) in tensors.items():
        hdr[name] = {"dtype": dt, "shape": shape, "data_offsets": [pos, pos + len(data)]}
        blob += data
        pos += len(data)
    hj = json.dumps(hdr).encode()
    hj += b" " * (-len(hj) % 8)
    fileb = struct.pack("<Q", len(hj)) + hj + blob
    n = struct.unpack("<Q", fileb[:8])[0]
    h = parse_header(fileb[8:8 + n], len(fileb), n)
    for name, (dt, shape, data) in tensors.items():
        o0, o1 = h[name]["data_offsets"]
        assert fileb[8 + n + o0:8 + n + o1] == data, name
    o0, o1 = h["model.layers.0.self_attn.v_proj.weight"]["data_offsets"]
    got = fileb[8 + n + o0:8 + n + o1]
    assert NAME_RE.match("model.layers.0.self_attn.v_proj.weight")
    assert not NAME_RE.match("model.layers.0.self_attn.k_proj.weight")
    # f16 decoders agree on every pattern, including subnormals/inf/nan/-0
    for bits in range(65536):
        x = struct.unpack("<e", struct.pack("<H", bits))[0]
        y = f16_bits_to_float(bits)
        assert (math.isnan(x) and math.isnan(y)) or (x == y and math.copysign(1, x) == math.copysign(1, y)), bits
    st = tensor_stats(got, [rows, cols])
    assert st["row_zero_min"] == st["row_zero_max"] == k == ROW_ZEROS_MIN, st
    assert not check_stats("v", st), check_stats("v", st)
    ref = struct.unpack(f"<{rows * cols}e", got)
    assert st["min"] == min(ref) and st["max"] == max(ref)
    # bf16-exactness diagnostic: a bf16-representable value passes, a fine f16 value does not
    bb = bytearray(got)
    nz = next(i for i in range(0, len(bb), 2) if bb[i] | bb[i + 1])
    bb[nz:nz + 2] = struct.pack("<H", 0x2000)  # 2^-7, bf16-exact
    assert tensor_stats(bytes(bb), [rows, cols])["nonzero_not_bf16_exact"] == st["nonzero_not_bf16_exact"] - (
        1 if struct.unpack("<I", struct.pack("<f", ref[nz // 2]))[0] & 0xFFFF else 0)
    # negative zero counted as zero and reported
    zi = next(i for i in range(0, len(got), 2) if got[i] == 0 and got[i + 1] == 0)
    bb = bytearray(got)
    bb[zi:zi + 2] = struct.pack("<H", 0x8000)
    st2 = tensor_stats(bytes(bb), [rows, cols])
    assert st2["neg_zero"] == 1 and st2["row_zero_min"] == k and not check_stats("v", st2)
    # NaN / Inf / wrong sparsity / constant row are rejected
    for bad_bits in (0x7E00, 0x7C00, 0xFC00):
        bb = bytearray(got)
        bb[nz:nz + 2] = struct.pack("<H", bad_bits)
        assert check_stats("bad", tensor_stats(bytes(bb), [rows, cols])), hex(bad_bits)
    bb = bytearray(got)
    bb[zi:zi + 2] = struct.pack("<H", 0x2000)  # one fewer zero in a row
    assert check_stats("bad", tensor_stats(bytes(bb), [rows, cols]))
    bb = bytearray(got)
    bb[0:2 * cols] = b"\x00\x00" * cols
    assert check_stats("bad", tensor_stats(bytes(bb), [rows, cols]))
    bad = dict(hdr)
    bad["model.layers.0.input_layernorm.weight"] = {"dtype": "F16", "shape": [cols], "data_offsets": [0, 20]}
    try:
        parse_header(json.dumps(bad).encode(), 0, 0)
        raise AssertionError("bad length not caught")
    except ValueError:
        pass
    out = Path(a.out)
    out.write_bytes(fileb)
    print(f"selftest ok; synthetic file {out} ({len(fileb)} bytes); zeros/row {st['row_zero_min']}, "
          f"range {st['min']:.4g}..{st['max']:.4g}; expected corpus {NUM_LAYERS} tensors / {EXPECTED_TOTAL_BYTES} bytes")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-api")
    p.add_argument("--file", required=True)
    for c in ("plan", "check", "validate", "build", "verify"):
        p = sub.add_parser(c)
        p.add_argument("--download-dir", required=True)
        if c == "check":
            p.add_argument("--name", required=True)
            p.add_argument("--file", required=True)
        if c in ("build", "verify"):
            p.add_argument("--data-root", required=True)
        if c == "build":
            p.add_argument("--stats", required=True)
        if c == "verify":
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--out", required=True)
    a = ap.parse_args()
    {"check-api": cmd_check_api, "plan": cmd_plan, "check": cmd_check, "validate": cmd_validate,
     "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
