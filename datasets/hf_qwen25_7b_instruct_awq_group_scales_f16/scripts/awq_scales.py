#!/usr/bin/env python3
"""Qwen2.5-7B-Instruct-AWQ per-group F16 scale tensors: plan, check, build, verify.

Pure standard library. Network I/O is done by download.sh with curl; this
script only parses what curl fetched.

Subcommands
  plan      parse index.json + the two pinned safetensors headers and print
            one TSV line per '.scales' tensor: name shard abs_start abs_end len
  check     semantic check of one downloaded tensor file
  validate  check every downloaded tensor and write downloaded_tensors.tsv
  build     emit samples + index + ingest stats
  verify    independently re-derive and check the output
  selftest  exercise header parsing, slicing, f16 decoding and the checks on a
            synthetic safetensors file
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
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_qwen25_7b_instruct_awq_group_scales_f16"
SERIES_ID = "qwen25_7b_instruct_awq_group_scales_f16"
REVISION = "b25037543e9394b818fdfca67ab2a00ecc7dd641"
INDEX_SHA256 = "559b6859f37625080bf49eea80806ecc2f859a13b316b7fae2ff4432b6308e36"
INDEX_TOTAL_SIZE = 5570747392
# shard -> (header_len N, JSON header sha256, full shard size, expected '.scales' count)
SHARDS = {
    "model-00001-of-00002.safetensors": (70456, "83ed28bb429afb564603e6828c4571fc717065083ea4616d85dec56b62ebe454", 3996422976, 168),
    "model-00002-of-00002.safetensors": (11896, "eb930a52ce30562efa5b49c7e3fb7a897f45727738452116df0d44d4a9c5daea", 1574406784, 28),
}
NUM_LAYERS = 28
GROUP = 128
HIDDEN = 3584
INTER = 18944
KV = 512  # 4 KV heads x 128
# module -> (in_features, out_features); AWQ GEMM scales shape = [in/128, out]
MODULES = {
    "mlp.down_proj": (INTER, HIDDEN),
    "mlp.gate_proj": (HIDDEN, INTER),
    "mlp.up_proj": (HIDDEN, INTER),
    "self_attn.k_proj": (HIDDEN, KV),
    "self_attn.o_proj": (HIDDEN, HIDDEN),
    "self_attn.q_proj": (HIDDEN, HIDDEN),
    "self_attn.v_proj": (HIDDEN, KV),
}
NAME_RE = re.compile(r"^model\.layers\.(\d+)\.(mlp\.(?:down|gate|up)_proj|self_attn\.[qkvo]_proj)\.scales$")
EXPECTED_TENSORS = NUM_LAYERS * len(MODULES)  # 196
EXPECTED_TOTAL_BYTES = NUM_LAYERS * sum((i // GROUP) * o * 2 for i, o in MODULES.values())  # 101,957,632
AXES = ["input_group_of_128", "output_channel"]

# Plausibility for trained AWQ scales: strictly positive finite binary16.
# Probe of layer 0 (all 7 modules): 1.3e-4 .. 0.152, 1,375..7,006 distinct values,
# modal share ~0.002.
MIN_DISTINCT = 256
MAX_MODAL_SHARE = 0.10
MAX_PLAUSIBLE = 64.0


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


def module_slug(module: str) -> str:
    return module.replace(".", "_")


def sample_rel(layer: int, module: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/layer_{layer:02d}_{module_slug(module)}.bin"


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
    headers = {}
    for shard, (n, sha, size, _) in SHARDS.items():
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
        if not name.endswith(".scales"):
            continue
        m = NAME_RE.match(name)
        if not m:
            die(f"unexpected scales tensor {name}")
        layer, module = int(m.group(1)), m.group(2)
        shard = wm[name]
        t = headers[shard][name]
        fin, fout = MODULES[module]
        if t["dtype"] != "F16" or t["shape"] != [fin // GROUP, fout]:
            die(f"{name}: dtype/shape {t['dtype']} {t['shape']} != F16 [{fin // GROUP},{fout}]")
        base = name[: -len(".scales")]
        # companions confirm the AWQ GEMM layout: qweight [in, out/8] I32, qzeros [in/128, out/8] I32
        for comp, shape in (("qweight", [fin, fout // 8]), ("qzeros", [fin // GROUP, fout // 8])):
            cn = f"{base}.{comp}"
            if cn not in wm:
                die(f"{cn} missing")
            tc = headers[wm[cn]][cn]
            if tc["dtype"] != "I32" or tc["shape"] != shape:
                die(f"{cn}: {tc['dtype']} {tc['shape']} != I32 {shape}")
        n = SHARDS[shard][0]
        o0, o1 = t["data_offsets"]
        per_shard[shard] += 1
        plan.append({
            "name": name, "layer": layer, "module": module, "shard": shard, "shape": t["shape"],
            "start": 8 + n + o0, "end": 8 + n + o1 - 1, "length": o1 - o0,
        })
    if len(plan) != EXPECTED_TENSORS:
        die(f"found {len(plan)} scales tensors, expected {EXPECTED_TENSORS}")
    for shard, (_, _, _, cnt) in SHARDS.items():
        if per_shard[shard] != cnt:
            die(f"{shard}: {per_shard[shard]} scales tensors, expected {cnt}")
    if sorted((p["layer"], p["module"]) for p in plan) != sorted((l, mo) for l in range(NUM_LAYERS) for mo in MODULES):
        die("scales tensors do not cover every layer x module exactly once")
    if sum(p["length"] for p in plan) != EXPECTED_TOTAL_BYTES:
        die("planned total bytes mismatch")
    plan.sort(key=lambda p: (p["layer"], p["module"]))
    return plan


# ---------------------------------------------------------------- stats (struct '<e' path)

def tensor_stats(data: bytes, shape: list[int]) -> dict:
    rows, cols = shape
    n = rows * cols
    if len(data) != 2 * n:
        raise ValueError(f"length {len(data)} != 2*prod(shape) {2 * n}")
    vals = struct.unpack(f"<{n}e", data)
    bad = sum(1 for v in vals if not (v > 0.0) or math.isinf(v))  # catches 0, -x, NaN, inf
    neg_sign = sum(1 for b in data[1::2] if b & 0x80)
    finite_pos = [v for v in vals if v > 0.0 and not math.isinf(v)]
    counts = Counter(struct.unpack(f"<{n}H", data))
    mode_bits, mode_n = counts.most_common(1)[0]
    total = n
    h0 = -sum(c / total * math.log2(c / total) for c in counts.values())
    const_rows = 0
    for r in range(rows):
        row = data[2 * r * cols: 2 * (r + 1) * cols]
        if row == row[:2] * cols:
            const_rows += 1
    lmean = (sum(math.log(v) for v in finite_pos) / len(finite_pos)) if finite_pos else float("nan")
    subnormal = sum(1 for bits in counts if (bits & 0x7C00) == 0 and (bits & 0x3FF))
    return {
        "min": min(finite_pos) if finite_pos else None,
        "max": max(finite_pos) if finite_pos else None,
        "nonpositive_or_nonfinite": bad, "sign_bit_set": neg_sign,
        "distinct": len(counts), "mode_bits": mode_bits,
        "modal_share": round(mode_n / total, 6), "h0_bits": round(h0, 4),
        "constant_rows": const_rows, "geomean": round(math.exp(lmean), 8) if finite_pos else None,
        "subnormal_distinct": subnormal,
    }


def check_stats(name: str, st: dict) -> list[str]:
    errs = []
    if st["nonpositive_or_nonfinite"] or st["sign_bit_set"]:
        errs.append(f"{name}: {st['nonpositive_or_nonfinite']} non-positive/non-finite values, "
                    f"{st['sign_bit_set']} with sign bit set")
    if st["max"] is not None and st["max"] > MAX_PLAUSIBLE:
        errs.append(f"{name}: max {st['max']} above plausible {MAX_PLAUSIBLE}")
    if st["distinct"] < MIN_DISTINCT:
        errs.append(f"{name}: only {st['distinct']} distinct values")
    if st["modal_share"] > MAX_MODAL_SHARE:
        errs.append(f"{name}: modal value covers {st['modal_share']:.3f} of the tensor")
    if st["constant_rows"]:
        errs.append(f"{name}: {st['constant_rows']} constant input-group rows")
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
    print(f"ok {a.name} len={len(data)} min={st['min']:.4g} max={st['max']:.4g} distinct={st['distinct']} "
          f"modal_share={st['modal_share']} H0={st['h0_bits']}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    lines = ["name\tshard\tabs_start\tabs_end\tbytes\tsha256"]
    total = 0
    for p in plan:
        f = tensor_file(d, p["name"])
        if not f.is_file() or f.stat().st_size != p["length"]:
            die(f"missing or truncated {f}")
        data = f.read_bytes()
        errs = check_stats(p["name"], tensor_stats(data, p["shape"]))
        if errs:
            die("; ".join(errs))
        lines.append(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}\t{hashlib.sha256(data).hexdigest()}")
        total += p["length"]
    extra = sorted(set(x.name for x in (d / "tensors").iterdir()) - {tensor_file(d, p["name"]).name for p in plan})
    if extra:
        die(f"unexpected files in tensors/: {extra[:5]}")
    (d / "downloaded_tensors.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} scales tensors, {total} bytes")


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
    for old in sd.glob("*.bin"):
        old.unlink()
    rows = []
    stats = {"dataset_id": DATASET_ID, "revision": REVISION, "tensors": [], "dropped": []}
    for p in plan:
        data = tensor_file(d, p["name"]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if recorded.get(p["name"]) != sha:
            die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
        st = tensor_stats(data, p["shape"])
        errs = check_stats(p["name"], st)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["layer"], p["module"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        n = len(data) // 2
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 16, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": n,
            "shape": p["shape"], "axes": AXES, "layer": p["layer"], "module": p["module"],
            "source_field": p["name"], "source_file": p["shard"],
            "source_byte_range": [p["start"], p["end"]], "revision": REVISION, "sha256": sha,
            "minimum": st["min"], "maximum": st["max"], "distinct_values": st["distinct"],
            "modal_share": st["modal_share"],
        })
        stats["tensors"].append({"name": p["name"], **st})
        print(f"wrote {rel} {p['shape']} min={st['min']:.4g} max={st['max']:.4g} geomean={st['geomean']:.4g} "
              f"distinct={st['distinct']} modal_share={st['modal_share']} H0={st['h0_bits']}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    by_mod = {}
    for r in rows:
        m = by_mod.setdefault(r["module"], {"samples": 0, "bytes": 0, "min": math.inf, "max": 0.0})
        m["samples"] += 1
        m["bytes"] += r["sample_size_bytes"]
        m["min"] = min(m["min"], r["minimum"])
        m["max"] = max(m["max"], r["maximum"])
    stats["by_module"] = by_mod
    stats["total_samples"] = len(rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["min"] = min(r["minimum"] for r in rows)
    stats["max"] = max(r["maximum"] for r in rows)
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes, values {stats['min']:.4g}..{stats['max']:.4g}")
    for mod, m in sorted(by_mod.items()):
        print(f"  {mod}: {m['samples']} samples {m['bytes']} B range {m['min']:.4g}..{m['max']:.4g}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # independent re-derivation of the tensor set from the index and the raw headers
    idx = json.loads((d / "model.safetensors.index.json").read_text())["weight_map"]
    hdrs = {}
    for shard, (n, sha, size, _) in SHARDS.items():
        raw = (d / "headers" / f"{shard}.header.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            die(f"{shard}: header hash mismatch")
        hdrs[shard] = json.loads(raw)
    expected = {}
    for name, shard in idx.items():
        if not name.endswith(".scales"):
            continue
        m = NAME_RE.match(name)
        if not m:
            die(f"unexpected scales tensor {name}")
        t = hdrs[shard][name]
        if t["dtype"] != "F16":
            die(f"{name}: dtype {t['dtype']}")
        expected[sample_rel(int(m.group(1)), m.group(2))] = (name, t["shape"], t["data_offsets"][1] - t["data_offsets"][0])
    if len(expected) != EXPECTED_TENSORS:
        die(f"expected {EXPECTED_TENSORS} tensors, derived {len(expected)}")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_TENSORS or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived tensor set")
    hashes = set()
    count = total = 0
    gmin, gmax = math.inf, 0.0
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            die(f"unexpected sample {rel}")
        name, shape, length = expected[rel]
        if r["series_id"] != SERIES_ID or r["source_field"] != name or r["shape"] != shape:
            die(f"{rel}: index metadata mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "float"), ("bit_width", 16),
                     ("float_format", "ieee754"), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != v:
                die(f"{rel}: {k}={r.get(k)!r}")
        out = (data_root / rel).read_bytes()
        src = tensor_file(d, name).read_bytes()
        nval = shape[0] * shape[1]
        if out != src or len(out) != length or length != 2 * nval \
                or r["sample_size_bytes"] != length or r["value_count"] != nval:
            die(f"{rel}: sample bytes/length differ from source tensor")
        sha = hashlib.sha256(out).hexdigest()
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        # separate code path: decode bit patterns by hand (int.from_bytes + ldexp)
        hist = Counter(int.from_bytes(out[i:i + 2], "little") for i in range(0, len(out), 2))
        for bits in hist:
            if bits & 0x8000:
                die(f"{rel}: sign bit set (pattern 0x{bits:04x})")
            if (bits & 0x7C00) == 0x7C00:
                die(f"{rel}: inf/NaN pattern 0x{bits:04x}")
            if bits == 0:
                die(f"{rel}: zero value")
        # for non-negative binary16, value order == bit-pattern order
        lo, hi = f16_bits_to_float(min(hist)), f16_bits_to_float(max(hist))
        if lo != r["minimum"] or hi != r["maximum"]:
            die(f"{rel}: min/max {lo}/{hi} != index {r['minimum']}/{r['maximum']}")
        mode_n = max(hist.values())
        share = mode_n / nval
        if len(hist) != r["distinct_values"] or abs(share - r["modal_share"]) > 1e-5:
            die(f"{rel}: distinct/modal share mismatch")
        if len(hist) < MIN_DISTINCT or share > MAX_MODAL_SHARE or hi > MAX_PLAUSIBLE:
            die(f"{rel}: degenerate ({len(hist)} values, modal share {share:.4f}, max {hi})")
        rws, cols = shape
        for rr in range(rws):
            row = out[2 * rr * cols: 2 * (rr + 1) * cols]
            if len(set(memoryview(row).cast("H"))) == 1:
                die(f"{rel}: input-group row {rr} constant")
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
    if s.get("float_format") != "ieee754":
        die("manifest float_format must be ieee754")
    print(f"verify ok: {count} samples, {total} bytes, values {gmin:.4g}..{gmax:.4g}")


def cmd_selftest(a) -> None:
    """Synthetic safetensors with AWQ-like tensors: parse, slice, decode, checks."""
    import random
    rng = random.Random(11)
    fin, fout = 1024, 256
    scales = [math.exp(rng.gauss(math.log(0.004), 0.5)) for _ in range((fin // GROUP) * fout)]
    sb = struct.pack(f"<{len(scales)}e", *scales)
    tensors = {
        "m.qweight": ("I32", [fin, fout // 8], bytes(rng.randrange(256) for _ in range(fin * fout // 8 * 4))),
        "m.qzeros": ("I32", [fin // GROUP, fout // 8], bytes(rng.randrange(256) for _ in range(fin // GROUP * fout // 8 * 4))),
        "m.scales": ("F16", [fin // GROUP, fout], sb),
        "m.bias": ("F16", [fout], struct.pack(f"<{fout}e", *[rng.gauss(0, 1) for _ in range(fout)])),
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
    o0, o1 = h["m.scales"]["data_offsets"]
    got = fileb[8 + n + o0:8 + n + o1]
    # f16 decoders agree on every pattern, including subnormals/inf/nan
    for bits in range(65536):
        x = struct.unpack("<e", struct.pack("<H", bits))[0]
        y = f16_bits_to_float(bits)
        assert (math.isnan(x) and math.isnan(y)) or x == y, bits
    # positive patterns: order of bits == order of values
    assert all(f16_bits_to_float(b) < f16_bits_to_float(b + 1) for b in range(0, 0x7BFF))
    st = tensor_stats(got, [fin // GROUP, fout])
    assert not check_stats("m.scales", st), check_stats("m.scales", st)
    assert st["min"] == min(struct.unpack(f"<{len(scales)}e", sb))
    # negative / zero / NaN / constant row are rejected
    for bad_bits in (0xBC00, 0x0000, 0x7E00, 0x7C00):
        bb = bytearray(got)
        bb[10:12] = struct.pack("<H", bad_bits)
        assert check_stats("bad", tensor_stats(bytes(bb), [fin // GROUP, fout])), hex(bad_bits)
    bb = bytearray(got)
    bb[0:2 * fout] = struct.pack("<H", 0x1C00) * fout
    assert check_stats("bad", tensor_stats(bytes(bb), [fin // GROUP, fout]))
    bad = dict(hdr)
    bad["m.bias"] = {"dtype": "F16", "shape": [fout], "data_offsets": [0, 20]}
    try:
        parse_header(json.dumps(bad).encode(), 0, 0)
        raise AssertionError("bad length not caught")
    except ValueError:
        pass
    out = Path(a.out)
    out.write_bytes(fileb)
    print(f"selftest ok; synthetic file {out} ({len(fileb)} bytes); scales {st['min']:.4g}..{st['max']:.4g}, "
          f"{st['distinct']} distinct; expected corpus {EXPECTED_TENSORS} tensors / {EXPECTED_TOTAL_BYTES} bytes")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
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
    {"plan": cmd_plan, "check": cmd_check, "validate": cmd_validate, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
