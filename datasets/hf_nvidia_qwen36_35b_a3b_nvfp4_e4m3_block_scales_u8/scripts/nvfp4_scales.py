#!/usr/bin/env python3
"""NVIDIA Qwen3.6-35B-A3B-NVFP4: FP8 E4M3 block-scale codes of the routed-expert
down_proj matrices. Plan, validate, build, verify.

Pure standard library. Network I/O is done by download.sh with curl; this
script only parses what curl fetched.

Subcommands
  plan      validate index.json + the three pinned safetensors headers and print
            one TSV line per selected tensor: name shard abs_start abs_end len
  validate  check every downloaded tensor (length, E4M3 code plausibility, pinned
            sha256 from scripts/pinned_tensor_sha256.tsv, required) and write
            downloaded_tensors.tsv; deletes and fails on any bad tensor
  build     emit samples + index + ingest stats
  verify    independently re-derive and check the output
  selftest  exercise header parsing, slicing, stats and E4M3 decode on a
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

DATASET_ID = "hf_nvidia_qwen36_35b_a3b_nvfp4_e4m3_block_scales_u8"
SERIES_ID = "qwen36_35b_a3b_expert_down_proj_nvfp4_e4m3_scales_u8"
REVISION = "1355db6a052410cfd62085d94b58866fd0f2c3c5"
INDEX_SHA256 = "d67403a4e9793c0ba8a136baf14b3b76ec7b32c822267978084895e07ebd8a3e"
INDEX_TOTAL_SIZE = 23407580856
# shard -> (header_len N, sha256 of the N JSON header bytes, full shard size from the Hub API)
SHARDS = {
    "model-00001-of-00003.safetensors": (6937600, "0489a7e3ccdbfd6fc395a83982c74f7ce0b4ce582b71bf73487114412843963f", 10006877608),
    "model-00002-of-00003.safetensors": (8566488, "2c71ba7e6d99c3624cf5f11feb5f89befce3870d3810e13e9abad41f0d5acaa7", 10003595752),
    "model-00003-of-00003.safetensors": (1253352, "62fa87171c102f8a9e36750b91d3204fc31bda19fcd890fff0f17d194aea2332", 3413864960),
}
NUM_LAYERS = 40
NUM_EXPERTS = 256
EXPERT_STRIDE = 8                      # experts 0, 8, ..., 248 (numeric order)
SELECTED_EXPERTS = list(range(0, NUM_EXPERTS, EXPERT_STRIDE))
ROWS, BLOCKS = 2048, 32                # hidden 2048 output rows x (512 inputs / 16)
TENSOR_BYTES = ROWS * BLOCKS
EXPECTED_TENSORS = NUM_LAYERS * len(SELECTED_EXPERTS)
NAME_FMT = "model.language_model.layers.{l}.mlp.experts.{e}.down_proj.weight_scale"
NAME_RE = re.compile(r"^model\.language_model\.layers\.(\d+)\.mlp\.experts\.(\d+)\.down_proj\.weight_scale$")
PINNED_SHA_FILE = Path(__file__).resolve().parent / "pinned_tensor_sha256.tsv"
DTYPE_SIZES = {"U8": 1, "I8": 1, "F8_E4M3": 1, "F8_E5M2": 1, "BF16": 2, "F16": 2,
               "F32": 4, "I32": 4, "F64": 8, "I64": 8}

# Plausibility of NVFP4 block-scale codes (FP8 E4M3, OCP "fn" variant):
#  - scales are magnitudes: sign bit must be 0 (codes 0x80..0xFF are fatal)
#  - 0x7F is the E4M3 NaN encoding (0xFF too, already excluded by the sign rule)
#  - ModelOpt sets weight_scale_2 = amax/(6*448), so the largest block of each
#    tensor lands at or near 448.0 = code 126; probes: every tensor max was 126
#  - degenerate tensors: too few distinct codes or one dominant code
CODE_NAN = 0x7F
MIN_TENSOR_MAX = 112
MIN_DISTINCT = 8
MAX_MODAL_SHARE = 0.60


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
    return download_dir / "tensors" / f"{name}.e4m3"


def e4m3_value(code: int) -> float:
    """OCP FP8 E4M3 (fn): 1 sign, 4 exponent (bias 7), 3 mantissa; no inf; 0x7F/0xFF NaN."""
    s = -1.0 if code & 0x80 else 1.0
    e = (code >> 3) & 0xF
    m = code & 0x7
    if e == 0xF and m == 0x7:
        return float("nan")
    if e == 0:
        return s * (m / 8.0) * 2.0 ** -6
    return s * (1.0 + m / 8.0) * 2.0 ** (e - 7)


# ---------------------------------------------------------------- headers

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


def load_headers(download_dir: Path) -> dict:
    headers = {}
    for shard, (n, sha, size) in SHARDS.items():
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
    return headers


def load_plan(download_dir: Path) -> list[dict]:
    idx_path = download_dir / "model.safetensors.index.json"
    if sha256_file(idx_path) != INDEX_SHA256:
        die("model.safetensors.index.json hash mismatch")
    idx = json.loads(idx_path.read_text())
    if idx.get("metadata", {}).get("total_size") != INDEX_TOTAL_SIZE:
        die("index total_size mismatch")
    wm = idx["weight_map"]
    headers = load_headers(download_dir)
    for name, shard in wm.items():
        if shard not in headers or name not in headers[shard]:
            die(f"index maps {name} to {shard} but the header lacks it")
    for shard, h in headers.items():
        for name in h:
            if name != "__metadata__" and wm.get(name) != shard:
                die(f"{name} in {shard} header but index maps it to {wm.get(name)}")
    # population check: every layer x expert has exactly one down_proj scale tensor
    population = sorted((int(m.group(1)), int(m.group(2))) for m in map(NAME_RE.match, wm) if m)
    if population != [(l, e) for l in range(NUM_LAYERS) for e in range(NUM_EXPERTS)]:
        die(f"down_proj.weight_scale population is not {NUM_LAYERS} layers x {NUM_EXPERTS} experts")
    plan = []
    # numeric order on (layer, expert); never by lexical key order
    for layer in range(NUM_LAYERS):
        for expert in SELECTED_EXPERTS:
            name = NAME_FMT.format(l=layer, e=expert)
            shard = wm[name]
            t = headers[shard][name]
            if t["dtype"] != "F8_E4M3" or t["shape"] != [ROWS, BLOCKS]:
                die(f"{name}: dtype/shape {t['dtype']} {t['shape']} != F8_E4M3 [{ROWS},{BLOCKS}]")
            base = name[: -len(".weight_scale")]
            w = headers[wm[base + ".weight"]][base + ".weight"]
            if w["dtype"] != "U8" or w["shape"] != [ROWS, BLOCKS * 16 // 2]:
                die(f"{base}.weight: companion packed-FP4 tensor {w['dtype']} {w['shape']} unexpected")
            s2 = headers[wm[base + ".weight_scale_2"]][base + ".weight_scale_2"]
            if s2["dtype"] != "F32" or s2["shape"] not in ([], [1]):
                die(f"{base}.weight_scale_2: unexpected {s2['dtype']} {s2['shape']}")
            n = SHARDS[shard][0]
            o0, o1 = t["data_offsets"]
            plan.append({
                "name": name, "layer": layer, "expert": expert, "shard": shard,
                "shape": t["shape"], "start": 8 + n + o0, "end": 8 + n + o1 - 1, "length": o1 - o0,
            })
    if len(plan) != EXPECTED_TENSORS or any(p["length"] != TENSOR_BYTES for p in plan):
        die("plan size mismatch")
    return plan


def load_pinned() -> dict:
    # Mandatory since the first realized download (2026-12-16): 1,280 hashes.
    if not PINNED_SHA_FILE.is_file():
        die(f"missing pinned sha256 table {PINNED_SHA_FILE}")
    out = {}
    for line in PINNED_SHA_FILE.read_text().splitlines():
        if line and not line.startswith("#") and not line.startswith("name\t"):
            name, sha = line.split("\t")[:2]
            out[name] = sha
    if len(out) != len(SELECTED_EXPERTS) * NUM_LAYERS:
        die(f"pinned sha256 table has {len(out)} entries, expected {len(SELECTED_EXPERTS) * NUM_LAYERS}")
    return out


# ---------------------------------------------------------------- stats

def tensor_stats(data: bytes) -> dict:
    if len(data) != TENSOR_BYTES:
        raise ValueError(f"length {len(data)} != {TENSOR_BYTES}")
    counts = Counter(data)
    total = len(data)
    mode, mode_n = counts.most_common(1)[0]
    h0 = -sum(c / total * math.log2(c / total) for c in counts.values())
    return {
        "min": min(counts), "max": max(counts), "distinct": len(counts),
        "mode": mode, "modal_share": round(mode_n / total, 6), "h0_bits": round(h0, 4),
        "sign_bit_codes": sum(c for k, c in counts.items() if k & 0x80),
        "nan_codes": counts.get(CODE_NAN, 0) + counts.get(0xFF, 0),
        "zero_codes": counts.get(0, 0),
        "histogram": {str(k): counts[k] for k in sorted(counts)},
    }


def check_stats(name: str, st: dict) -> list[str]:
    errs = []
    if st["sign_bit_codes"]:
        errs.append(f"{name}: {st['sign_bit_codes']} codes with the sign bit set")
    if st["nan_codes"]:
        errs.append(f"{name}: {st['nan_codes']} E4M3 NaN codes")
    if st["max"] < MIN_TENSOR_MAX:
        errs.append(f"{name}: max code {st['max']} < {MIN_TENSOR_MAX} (per-tensor scale convention violated)")
    if st["distinct"] < MIN_DISTINCT:
        errs.append(f"{name}: only {st['distinct']} distinct codes")
    if st["modal_share"] > MAX_MODAL_SHARE:
        errs.append(f"{name}: modal code {st['mode']} covers {st['modal_share']:.3f} of the tensor")
    return errs


# ---------------------------------------------------------------- commands

def cmd_plan(a) -> None:
    for p in load_plan(Path(a.download_dir)):
        print(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    pinned = load_pinned()
    if pinned and set(pinned) != {p["name"] for p in plan}:
        die("pinned_tensor_sha256.tsv does not cover exactly the planned tensors")
    lines = ["name\tshard\tabs_start\tabs_end\tbytes\tsha256"]
    total, bad = 0, []
    for p in plan:
        f = tensor_file(d, p["name"])
        if not f.is_file() or f.stat().st_size != p["length"]:
            bad.append(f"missing or truncated {f.name}")
            continue
        data = f.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        errs = check_stats(p["name"], tensor_stats(data))
        if pinned and pinned[p["name"]] != sha:
            errs.append(f"{p['name']}: sha256 {sha} != pinned {pinned[p['name']]}")
        if errs:
            bad.extend(errs)
            f.unlink()
            continue
        lines.append(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}\t{sha}")
        total += p["length"]
    extra = sorted(set(x.name for x in (d / "tensors").iterdir()) - {tensor_file(d, p["name"]).name for p in plan})
    if extra:
        bad.append(f"unexpected files in tensors/: {extra[:5]}")
    if bad:
        die(f"{len(bad)} problems; first: " + "; ".join(bad[:5]))
    (d / "downloaded_tensors.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} down_proj scale tensors, {total} bytes; "
          f"{'sha256 matched pinned table' if pinned else 'no pinned sha256 table yet (recorded in downloaded_tensors.tsv)'}")


def sample_rel(layer: int, expert: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/layer_{layer:02d}_expert_{expert:03d}.bin"


def cmd_build(a) -> None:
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    plan = load_plan(d)
    tsv = d / "downloaded_tensors.tsv"
    if not tsv.is_file():
        die("downloaded_tensors.tsv missing; run download.sh")
    recorded = {f[0]: f[5] for f in (l.split("\t") for l in tsv.read_text().splitlines()[1:])}
    pinned = load_pinned()
    sd = data_root / "samples" / DATASET_ID / SERIES_ID
    sd.mkdir(parents=True, exist_ok=True)
    for old in sd.glob("*"):
        old.unlink()
    rows, per = [], []
    hist = Counter()
    for p in plan:
        data = tensor_file(d, p["name"]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if recorded.get(p["name"]) != sha:
            die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
        if pinned and pinned.get(p["name"]) != sha:
            die(f"{p['name']}: bytes differ from pinned sha256")
        st = tensor_stats(data)
        errs = check_stats(p["name"], st)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["layer"], p["expert"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
            "shape": p["shape"], "axes": ["output_row", "input_block_of_16"],
            "layer": p["layer"], "expert": p["expert"], "source_field": p["name"],
            "source_dtype": "F8_E4M3", "source_file": p["shard"],
            "source_byte_range": [p["start"], p["end"]], "revision": REVISION, "sha256": sha,
            "minimum": st["min"], "maximum": st["max"], "distinct_codes": st["distinct"],
            "modal_code": st["mode"], "modal_share": st["modal_share"], "zero_codes": st["zero_codes"],
            "decoded_min": e4m3_value(st["min"]), "decoded_max": e4m3_value(st["max"]),
        })
        hist.update({int(k): v for k, v in st["histogram"].items()})
        per.append({"name": p["name"], "min": st["min"], "max": st["max"], "distinct": st["distinct"],
                    "mode": st["mode"], "modal_share": st["modal_share"], "h0_bits": st["h0_bits"],
                    "zero_codes": st["zero_codes"]})
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    tot = sum(hist.values())
    stats = {
        "dataset_id": DATASET_ID, "revision": REVISION, "series_id": SERIES_ID,
        "samples": len(rows), "bytes": tot, "min": min(hist), "max": max(hist), "distinct": len(hist),
        "modal_code": hist.most_common(1)[0][0], "modal_share": round(hist.most_common(1)[0][1] / tot, 6),
        "h0_bits": round(-sum(c / tot * math.log2(c / tot) for c in hist.values()), 4),
        "per_tensor_distinct_range": [min(x["distinct"] for x in per), max(x["distinct"] for x in per)],
        "per_tensor_h0_range": [min(x["h0_bits"] for x in per), max(x["h0_bits"] for x in per)],
        "per_tensor_min_code_range": [min(x["min"] for x in per), max(x["min"] for x in per)],
        "tensors_with_zero_codes": sum(1 for x in per if x["zero_codes"]),
        "histogram": {str(k): hist[k] for k in sorted(hist)},
        "tensors": per,
    }
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {tot} bytes; codes {stats['min']}..{stats['max']} distinct {stats['distinct']} "
          f"mode {stats['modal_code']} ({stats['modal_share']}) H0 {stats['h0_bits']}; per-tensor distinct "
          f"{stats['per_tensor_distinct_range']} H0 {stats['per_tensor_h0_range']} min-code "
          f"{stats['per_tensor_min_code_range']}; tensors with zero codes {stats['tensors_with_zero_codes']}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # independent re-derivation from the raw headers only (no index, no plan helper)
    hdrs = {}
    for shard, (n, sha, size) in SHARDS.items():
        raw = (d / "headers" / f"{shard}.header.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            die(f"{shard}: header hash mismatch")
        hdrs[shard] = (n, json.loads(raw))
    expected = {}
    for shard, (n, h) in hdrs.items():
        for name, t in h.items():
            m = NAME_RE.match(name)
            if not m:
                continue
            layer, expert = int(m.group(1)), int(m.group(2))
            if expert % EXPERT_STRIDE:
                continue
            if t["dtype"] != "F8_E4M3" or t["shape"] != [ROWS, BLOCKS]:
                die(f"{name}: header dtype/shape changed")
            expected[sample_rel(layer, expert)] = (name, shard, t["data_offsets"][1] - t["data_offsets"][0],
                                                   8 + n + t["data_offsets"][0])
    if len(expected) != EXPECTED_TENSORS:
        die(f"expected {EXPECTED_TENSORS} tensors, derived {len(expected)}")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_TENSORS or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    order = [(r["layer"], r["expert"]) for r in rows]
    if order != sorted(order):
        die("index rows are not in numeric (layer, expert) order")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived tensor set")
    pinned = load_pinned()
    hashes, total = set(), 0
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            die(f"unexpected sample {rel}")
        name, shard, length, abs_start = expected[rel]
        if (r["series_id"] != SERIES_ID or r["source_field"] != name or r["source_file"] != shard
                or r["source_byte_range"] != [abs_start, abs_start + length - 1]):
            die(f"{rel}: index metadata mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                     ("endianness", "little"), ("element_size_bytes", 1)):
            if r[k] != v:
                die(f"{rel}: {k}={r[k]!r}")
        out = (data_root / rel).read_bytes()
        src = tensor_file(d, name).read_bytes()
        if out != src or len(out) != length or r["sample_size_bytes"] != length or r["value_count"] != length:
            die(f"{rel}: sample bytes/length differ from source tensor")
        sha = hashlib.sha256(out).hexdigest()
        if sha != r["sha256"] or sha in hashes or (pinned and pinned.get(name) != sha):
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        # re-derive stats with a different code path (bytes.count over all 256 codes)
        hist = {c: out.count(bytes([c])) for c in range(256)}
        hist = {c: k for c, k in hist.items() if k}
        lo, hi = min(hist), max(hist)
        mode = max(hist, key=lambda c: (hist[c], -c))
        share = hist[mode] / len(out)
        if (lo, hi, len(hist)) != (r["minimum"], r["maximum"], r["distinct_codes"]):
            die(f"{rel}: min/max/distinct mismatch")
        if abs(share - r["modal_share"]) > 1e-5:
            die(f"{rel}: modal share mismatch")
        if hi >= 0x7F:
            die(f"{rel}: sign-bit or NaN codes present (max code {hi})")
        if hi < MIN_TENSOR_MAX or len(hist) < MIN_DISTINCT or share > MAX_MODAL_SHARE:
            die(f"{rel}: degenerate ({len(hist)} codes, max {hi}, modal share {share:.3f})")
        # row structure: a tensor whose 2048 rows are all identical is degenerate
        if len({out[i * BLOCKS:(i + 1) * BLOCKS] for i in range(ROWS)}) < 2:
            die(f"{rel}: all rows identical")
        total += length
    man = tomllib.loads(Path(a.manifest).read_text())
    ms = [s for s in man["series"] if s.get("role") == "primary"]
    if [s["id"] for s in man["series"]] != [SERIES_ID] or len(ms) != 1:
        die("manifest must declare exactly the one primary series")
    s = ms[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {len(rows)}/{total}")
    if s["numeric_kind"] != "uint" or s["bit_width"] != 8:
        die("manifest numeric_kind/bit_width mismatch")
    print(f"verify ok: {len(rows)} samples, {total} bytes, series {SERIES_ID}"
          f"{', sha256 matched pinned table' if pinned else ''}")


def cmd_pin(a) -> None:
    """Write the per-tensor sha256 table from a validated download (author tooling)."""
    d = Path(a.download_dir)
    lines = ["name\tsha256"]
    for l in (d / "downloaded_tensors.tsv").read_text().splitlines()[1:]:
        f = l.split("\t")
        lines.append(f"{f[0]}\t{f[5]}")
    Path(a.out).write_text("\n".join(lines) + "\n")
    print(f"wrote {len(lines) - 1} pinned hashes to {a.out}")


def cmd_selftest(a) -> None:
    """Synthetic safetensors: header parse, contiguity, byte-range slicing, stats, E4M3 decode."""
    import random
    rng = random.Random(11)
    # E4M3 decode reference points
    assert e4m3_value(0x7E) == 448.0
    assert e4m3_value(0x38) == 1.0
    assert e4m3_value(0x01) == 2.0 ** -9
    assert e4m3_value(0x08) == 2.0 ** -6
    assert e4m3_value(0x07) == 7 / 8 * 2.0 ** -6
    assert e4m3_value(0xB8) == -1.0
    assert math.isnan(e4m3_value(0x7F)) and math.isnan(e4m3_value(0xFF))
    good = bytes([126]) + bytes(rng.choice(range(90, 126)) for _ in range(TENSOR_BYTES - 1))
    pre = "model.language_model.layers.0.mlp.experts.0.down_proj"
    tensors = {
        "z.other": ("BF16", [3, 4], bytes(rng.randrange(256) for _ in range(24))),
        pre + ".weight": ("U8", [ROWS, 256], bytes(rng.randrange(256) for _ in range(ROWS * 256))),
        pre + ".weight_scale": ("F8_E4M3", [ROWS, BLOCKS], good),
        pre + ".weight_scale_2": ("F32", [], struct.pack("<f", 1.5e-5)),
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
    assert NAME_RE.match(pre + ".weight_scale")
    st = tensor_stats(good)
    assert not check_stats("good", st), check_stats("good", st)
    assert check_stats("neg", tensor_stats(good[:-1] + bytes([0xB0])))
    assert check_stats("nan", tensor_stats(good[:-1] + bytes([0x7F])))
    assert check_stats("const", tensor_stats(bytes([110]) * TENSOR_BYTES))
    assert check_stats("lowmax", tensor_stats(bytes(rng.choice(range(60, 100)) for _ in range(TENSOR_BYTES))))
    try:
        tensor_stats(good[:-1])
        raise AssertionError("short tensor not caught")
    except ValueError:
        pass
    bad = dict(hdr)
    bad["z.other"] = {"dtype": "BF16", "shape": [3, 4], "data_offsets": [0, 20]}
    try:
        parse_header(json.dumps(bad).encode(), 0, 0)
        raise AssertionError("bad length not caught")
    except ValueError:
        pass
    # numeric (not lexical) expert ordering
    assert SELECTED_EXPERTS[:4] == [0, 8, 16, 24] and SELECTED_EXPERTS[-1] == 248 and len(SELECTED_EXPERTS) == 32
    out = Path(a.out)
    out.write_bytes(fileb)
    print(f"selftest ok; synthetic file {out} ({len(fileb)} bytes)")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("plan", "validate", "build", "verify", "pin"):
        p = sub.add_parser(c)
        p.add_argument("--download-dir", required=True)
        if c in ("build", "verify"):
            p.add_argument("--data-root", required=True)
        if c == "build":
            p.add_argument("--stats", required=True)
        if c == "verify":
            p.add_argument("--manifest", required=True)
        if c == "pin":
            p.add_argument("--out", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--out", required=True)
    a = ap.parse_args()
    {"plan": cmd_plan, "validate": cmd_validate, "build": cmd_build, "verify": cmd_verify,
     "pin": cmd_pin, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
