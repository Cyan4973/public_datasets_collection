#!/usr/bin/env python3
"""Qwen2.5-14B-Instruct-GPTQ-Int4 o_proj int4 weight codes: plan, check, validate, build, verify.

Pure standard library. Network I/O is done by download.sh with curl; this
script only parses what curl fetched.

Subcommands
  plan      parse index.json + the three pinned safetensors headers and print one
            TSV line per tensor to fetch: name shard abs_start abs_end len
            (o_proj.qweight, o_proj.qzeros, o_proj.g_idx of layers 0,2,...,46)
  check     semantic check of one downloaded tensor file
  validate  check every downloaded tensor and write downloaded_tensors.tsv
  build     unpack qweight codes, emit samples + index + ingest stats
  verify    independently re-derive and check the output
  selftest  exercise header parsing and both unpackers on synthetic data

GPTQ packing (AutoGPTQ / Optimum, bits=4): qweight is I32 [in/8, out]. Word
qweight[r, c] (little-endian uint32) holds 8 codes; nibble i (bits 4i..4i+3,
low nibble first) is the code of input feature 8r+i, output channel c. Samples
are written as the logical [out_features, in_features] uint8 matrix, row-major
(nn.Linear weight orientation): sample[c * IN + k] = code(k, c).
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

DATASET_ID = "hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8"
SERIES_ID = "qwen25_14b_instruct_gptq_int4_o_proj_codes_u8"
REVISION = "08fdbde5eea15cd2aae884125fbfd604dec19818"
INDEX_SHA256 = "a757f0c0d926c58582ff046ea5738a188c7864afed48146ffa0dbcd955ef3405"
INDEX_TOTAL_SIZE = 9988581376
# shard -> (header_len N, JSON header sha256, full shard size (Hub LFS), selected layers)
SHARDS = {
    "model-00001-of-00003.safetensors": (63392, "35e1028cc83d7f454dba6deef9e98636a3f54a09561ecbcbf43429f00967faad", 3994593192),
    "model-00002-of-00003.safetensors": (102808, "c5be24c08dab58ece5a6d4add18aa01fdcd8eab399f315e7bcba7929a938f920", 3970552224),
    "model-00003-of-00003.safetensors": (11904, "69f3640b27170f7ac743dac67187b552af77393eceb3ae9927b5a4ac9fafab03", 2023614088),
}
NUM_LAYERS = 48
LAYERS = list(range(0, NUM_LAYERS, 2))  # every 2nd layer: 0, 2, ..., 46 (24 layers)
EXPECTED_PER_SHARD = {"model-00001-of-00003.safetensors": 9,   # 0..16
                      "model-00002-of-00003.safetensors": 14,  # 18..44
                      "model-00003-of-00003.safetensors": 1}   # 46
HIDDEN = 5120
IN_F = HIDDEN   # o_proj in_features (40 heads x 128)
OUT_F = HIDDEN  # o_proj out_features
GROUP = 128
PACK = 8        # int4 codes per int32 word
QZERO_WORD = 0x77777777  # legacy AutoGPTQ storage: zero_point - 1 = 7 per nibble (effective zero 8)
COMPANIONS = {
    "qweight": ("I32", [IN_F // PACK, OUT_F], "qw"),
    "qzeros": ("I32", [IN_F // GROUP, OUT_F // PACK], "qz"),
    "g_idx": ("I32", [IN_F], "gi"),
}
NAME_RE = re.compile(r"^model\.layers\.(\d+)\.self_attn\.o_proj\.(qweight|qzeros|g_idx)$")
QWEIGHT_BYTES = IN_F // PACK * OUT_F * 4  # 13,107,200
SAMPLE_BYTES = IN_F * OUT_F               # 26,214,400
EXPECTED_SAMPLES = len(LAYERS)            # 24
EXPECTED_TOTAL_BYTES = EXPECTED_SAMPLES * SAMPLE_BYTES  # 629,145,600
AXES = ["output_channel", "input_feature"]

# Plausibility for trained symmetric GPTQ int4 codes (probe of layer 0, first
# 2 MiB: bell peaked at 8 with share 0.17, H0 3.40 bits, all 16 codes present).
MIN_H0, MAX_H0 = 2.5, 3.95
MAX_MODE_SHARE = 0.35
MAX_PAIR_DEV = 0.15  # |n(8-k) - n(8+k)| / max(...) for k = 1..5
MAX_CONST_ROWS_FRAC = 0.01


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


def tensor_file(download_dir: Path, name: str) -> Path:
    return download_dir / "tensors" / f"{name}.bin"


def sample_rel(layer: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/layer_{layer:02d}_self_attn_o_proj_codes.bin"


# ---------------------------------------------------------------- headers

DTYPE_SIZES = {"U8": 1, "I8": 1, "BF16": 2, "F16": 2, "F32": 4, "I32": 4, "F64": 8, "I64": 8, "BOOL": 1}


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


def check_config(download_dir: Path) -> dict:
    cfg = json.loads((download_dir / "config.json").read_text())
    q = cfg.get("quantization_config", {})
    want = {"quant_method": "gptq", "bits": 4, "group_size": GROUP, "sym": True, "desc_act": False}
    for k, v in want.items():
        if q.get(k) != v:
            die(f"config quantization_config.{k}={q.get(k)!r}, expected {v!r}")
    for k, v in (("hidden_size", HIDDEN), ("num_hidden_layers", NUM_LAYERS), ("num_attention_heads", 40)):
        if cfg.get(k) != v:
            die(f"config {k}={cfg.get(k)!r}, expected {v!r}")
    return q


def load_plan(download_dir: Path) -> list[dict]:
    """Return one entry per tensor to fetch, offsets taken from each shard's own header."""
    check_config(download_dir)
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
    o_layers = sorted(int(m.group(1)) for m in (NAME_RE.match(k) for k in wm) if m and m.group(2) == "qweight")
    if o_layers != list(range(NUM_LAYERS)):
        die(f"o_proj.qweight layers {o_layers[:3]}..{o_layers[-3:]} != 0..{NUM_LAYERS - 1}")
    plan = []
    per_shard = Counter()
    for layer in LAYERS:
        for comp, (dtype, shape, _) in COMPANIONS.items():
            name = f"model.layers.{layer}.self_attn.o_proj.{comp}"
            if name not in wm:
                die(f"{name} missing from index")
            shard = wm[name]
            t = headers[shard][name]
            if t["dtype"] != dtype or t["shape"] != shape:
                die(f"{name}: dtype/shape {t['dtype']} {t['shape']} != {dtype} {shape}")
            n = SHARDS[shard][0]
            o0, o1 = t["data_offsets"]
            if comp == "qweight":
                per_shard[shard] += 1
            plan.append({
                "name": name, "layer": layer, "comp": comp, "shard": shard, "shape": t["shape"],
                "start": 8 + n + o0, "end": 8 + n + o1 - 1, "length": o1 - o0,
            })
    if dict(per_shard) != EXPECTED_PER_SHARD:
        die(f"qweight tensors per shard {dict(per_shard)} != {EXPECTED_PER_SHARD}")
    if sum(p["length"] for p in plan if p["comp"] == "qweight") != EXPECTED_SAMPLES * QWEIGHT_BYTES:
        die("planned qweight bytes mismatch")
    return plan


# ---------------------------------------------------------------- unpack (build path: byte translate)

LO_TABLE = bytes(b & 0x0F for b in range(256))
HI_TABLE = bytes(b >> 4 for b in range(256))


def unpack_codes(data: bytes, in_f: int = IN_F, out_f: int = OUT_F) -> bytes:
    """qweight [in/8, out] little-endian I32 -> [out, in] uint8 codes, row-major.

    Byte j of a little-endian word holds nibbles 2j (low half) and 2j+1 (high half),
    i.e. input features 8r+2j and 8r+2j+1.
    """
    rows = in_f // PACK
    if len(data) != rows * out_f * 4:
        raise ValueError(f"qweight length {len(data)} != {rows * out_f * 4}")
    in_major = []  # in_f rows of out_f codes
    stride = out_f * 4
    for r in range(rows):
        chunk = data[r * stride:(r + 1) * stride]
        for j in range(4):
            col = chunk[j::4]
            in_major.append(col.translate(LO_TABLE))
            in_major.append(col.translate(HI_TABLE))
    m = b"".join(in_major)
    return b"".join(m[c::out_f] for c in range(out_f))


# ---------------------------------------------------------------- stats / checks

def code_stats(codes: bytes, in_f: int = IN_F, out_f: int = OUT_F) -> dict:
    hist = [0] * 256
    for v, n in Counter(codes).items():
        hist[v] = n
    total = len(codes)
    if sum(hist[16:]):
        raise ValueError("code above 15")
    h0 = -sum(n / total * math.log2(n / total) for n in hist[:16] if n)
    mode = max(range(16), key=lambda v: hist[v])
    pair_dev = max(abs(hist[8 - k] - hist[8 + k]) / max(hist[8 - k], hist[8 + k], 1) for k in range(1, 6))
    const_rows = 0
    for c in range(out_f):
        row = codes[c * in_f:(c + 1) * in_f]
        if row.count(row[0]) == in_f:
            const_rows += 1
    return {
        "histogram": hist[:16], "h0_bits": round(h0, 6), "mode": mode,
        "mode_share": round(hist[mode] / total, 6), "pair_dev": round(pair_dev, 6),
        "codes_present": sum(1 for n in hist[:16] if n), "constant_rows": const_rows,
        "min": min(v for v in range(16) if hist[v]), "max": max(v for v in range(16) if hist[v]),
    }


def check_code_stats(name: str, st: dict, out_f: int = OUT_F) -> list[str]:
    errs = []
    if st["codes_present"] != 16:
        errs.append(f"{name}: only {st['codes_present']} of 16 codes present")
    if st["mode"] != 8:
        errs.append(f"{name}: mode is {st['mode']}, expected 8 (symmetric GPTQ bell)")
    if st["mode_share"] > MAX_MODE_SHARE:
        errs.append(f"{name}: mode share {st['mode_share']} > {MAX_MODE_SHARE}")
    if not (MIN_H0 <= st["h0_bits"] <= MAX_H0):
        errs.append(f"{name}: H0 {st['h0_bits']} outside [{MIN_H0}, {MAX_H0}]")
    if st["pair_dev"] > MAX_PAIR_DEV:
        errs.append(f"{name}: +/- pair deviation {st['pair_dev']} > {MAX_PAIR_DEV}")
    if st["constant_rows"] > MAX_CONST_ROWS_FRAC * out_f:
        errs.append(f"{name}: {st['constant_rows']} constant output rows")
    return errs


def check_companion(name: str, comp: str, data: bytes, shape: list[int]) -> list[str]:
    n = 1
    for s in shape:
        n *= s
    if len(data) != 4 * n:
        return [f"{name}: length {len(data)} != {4 * n}"]
    if comp == "qzeros":
        bad = sum(1 for w in struct.unpack(f"<{n}I", data) if w != QZERO_WORD)
        if bad:
            return [f"{name}: {bad} qzeros words differ from 0x{QZERO_WORD:08x}"]
    elif comp == "g_idx":
        g = struct.unpack(f"<{n}i", data)
        if any(g[k] != k // GROUP for k in range(n)):
            return [f"{name}: g_idx is not the trivial k // {GROUP} (act-order?)"]
    return []


def check_tensor(p: dict, data: bytes) -> tuple[list[str], dict | None]:
    if len(data) != p["length"]:
        return [f"{p['name']}: length {len(data)} != {p['length']}"], None
    if p["comp"] == "qweight":
        try:
            st = code_stats(unpack_codes(data))
        except ValueError as exc:
            return [f"{p['name']}: {exc}"], None
        return check_code_stats(p["name"], st), st
    return check_companion(p["name"], p["comp"], data, p["shape"]), None


# ---------------------------------------------------------------- commands

def cmd_plan(a) -> None:
    for p in load_plan(Path(a.download_dir)):
        print(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}")


def cmd_check(a) -> None:
    plan = {p["name"]: p for p in load_plan(Path(a.download_dir))}
    if a.name not in plan:
        die(f"{a.name} not in plan")
    p = plan[a.name]
    errs, st = check_tensor(p, Path(a.file).read_bytes())
    if errs:
        die("; ".join(errs))
    if st:
        print(f"ok {a.name} H0={st['h0_bits']} mode={st['mode']} share={st['mode_share']} "
              f"pair_dev={st['pair_dev']} hist={st['histogram']}")
    else:
        print(f"ok {a.name}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    lines = ["name\tshard\tabs_start\tabs_end\tbytes\tsha256"]
    for p in plan:
        f = tensor_file(d, p["name"])
        if not f.is_file() or f.stat().st_size != p["length"]:
            die(f"missing or truncated {f}")
        data = f.read_bytes()
        errs, _ = check_tensor(p, data)
        if errs:
            die("; ".join(errs))
        lines.append(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}\t{sha256_bytes(data)}")
    extra = sorted(set(x.name for x in (d / "tensors").iterdir()) - {tensor_file(d, p["name"]).name for p in plan})
    if extra:
        die(f"unexpected files in tensors/: {extra[:5]}")
    (d / "downloaded_tensors.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} tensors ({EXPECTED_SAMPLES} qweight), "
          f"{sum(p['length'] for p in plan)} bytes; qzeros all 0x{QZERO_WORD:08x}, g_idx trivial")


def cmd_build(a) -> None:
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    plan = load_plan(d)
    tsv = d / "downloaded_tensors.tsv"
    if not tsv.is_file():
        die("downloaded_tensors.tsv missing; run download.sh")
    recorded = {f[0]: f[5] for f in (l.split("\t") for l in tsv.read_text().splitlines()[1:])}
    for p in plan:
        if p["comp"] != "qweight":
            data = tensor_file(d, p["name"]).read_bytes()
            if recorded.get(p["name"]) != sha256_bytes(data):
                die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
            errs = check_companion(p["name"], p["comp"], data, p["shape"])
            if errs:
                die("; ".join(errs))
    sd = data_root / "samples" / DATASET_ID / SERIES_ID
    sd.mkdir(parents=True, exist_ok=True)
    for old in sd.glob("*"):
        old.unlink()
    rows = []
    stats = {"dataset_id": DATASET_ID, "revision": REVISION, "qzeros_word": f"0x{QZERO_WORD:08x}",
             "layers": LAYERS, "tensors": []}
    agg = [0] * 16
    for p in (q for q in plan if q["comp"] == "qweight"):
        data = tensor_file(d, p["name"]).read_bytes()
        src_sha = sha256_bytes(data)
        if recorded.get(p["name"]) != src_sha:
            die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
        codes = unpack_codes(data)
        st = code_stats(codes)
        errs = check_code_stats(p["name"], st)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["layer"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(codes)
        os.replace(tmp, out)
        for v in range(16):
            agg[v] += st["histogram"][v]
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
            "shape": [OUT_F, IN_F], "axes": AXES, "layer": p["layer"],
            "source_field": p["name"], "source_file": p["shard"],
            "source_byte_range": [p["start"], p["end"]], "source_sha256": src_sha,
            "revision": REVISION, "sha256": sha256_bytes(codes),
            "minimum": st["min"], "maximum": st["max"], "mode": st["mode"],
            "mode_share": st["mode_share"], "h0_bits": st["h0_bits"],
        })
        stats["tensors"].append({"name": p["name"], **st})
        print(f"wrote {rel} H0={st['h0_bits']} mode_share={st['mode_share']} pair_dev={st['pair_dev']} "
              f"code0={st['histogram'][0]} code15={st['histogram'][15]}")
    if len(rows) != EXPECTED_SAMPLES:
        die(f"built {len(rows)} samples, expected {EXPECTED_SAMPLES}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    total = sum(agg)
    stats["total_samples"] = len(rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["histogram"] = agg
    stats["h0_bits"] = round(-sum(n / total * math.log2(n / total) for n in agg if n), 6)
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes, aggregate H0 {stats['h0_bits']}, hist {agg}")


def verify_unpack_struct(src: bytes, sample: bytes, in_f: int = IN_F, out_f: int = OUT_F) -> bool:
    """Independent path: '<I' words + shifts, compared column by column of the [out, in] sample."""
    rows = in_f // PACK
    stride = out_f * 4
    for r in range(rows):
        words = struct.unpack(f"<{out_f}I", src[r * stride:(r + 1) * stride])
        for i in range(PACK):
            k = PACK * r + i
            sh = 4 * i
            if bytes([(w >> sh) & 0xF for w in words]) != sample[k::in_f]:
                return False
    return True


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    check_config(d)
    # independent re-derivation of the tensor set from the index and the raw headers
    wm = json.loads((d / "model.safetensors.index.json").read_text())["weight_map"]
    hdrs = {}
    for shard, (n, sha, _) in SHARDS.items():
        raw = (d / "headers" / f"{shard}.header.json").read_bytes()
        if sha256_bytes(raw) != sha:
            die(f"{shard}: header hash mismatch")
        hdrs[shard] = json.loads(raw)
    expected = {}
    for layer in range(0, NUM_LAYERS, 2):
        name = f"model.layers.{layer}.self_attn.o_proj.qweight"
        t = hdrs[wm[name]][name]
        if t["dtype"] != "I32" or t["shape"] != [IN_F // PACK, OUT_F]:
            die(f"{name}: {t['dtype']} {t['shape']}")
        if t["data_offsets"][1] - t["data_offsets"][0] != QWEIGHT_BYTES:
            die(f"{name}: byte length")
        expected[sample_rel(layer)] = (name, layer, wm[name])
        # companions: constant qzeros and trivial g_idx re-checked by a separate decode
        qz = tensor_file(d, f"model.layers.{layer}.self_attn.o_proj.qzeros").read_bytes()
        if len(qz) != (IN_F // GROUP) * (OUT_F // PACK) * 4 or qz != bytes.fromhex(f"{QZERO_WORD:08x}") * (len(qz) // 4):
            die(f"layer {layer}: qzeros not constant 0x{QZERO_WORD:08x}")
        gi = tensor_file(d, f"model.layers.{layer}.self_attn.o_proj.g_idx").read_bytes()
        if [int.from_bytes(gi[4 * k:4 * k + 4], "little", signed=True) for k in range(IN_F)] != [k // GROUP for k in range(IN_F)]:
            die(f"layer {layer}: g_idx not trivial")
    if len(expected) != EXPECTED_SAMPLES:
        die(f"expected {EXPECTED_SAMPLES} samples, derived {len(expected)}")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_SAMPLES or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived tensor set")
    hashes = set()
    count = total = 0
    agg = Counter()
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            die(f"unexpected sample {rel}")
        name, layer, shard = expected[rel]
        if r["series_id"] != SERIES_ID or r["source_field"] != name or r["layer"] != layer \
                or r["source_file"] != shard or r["shape"] != [OUT_F, IN_F]:
            die(f"{rel}: index metadata mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                     ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", SAMPLE_BYTES), ("value_count", SAMPLE_BYTES)):
            if r.get(k) != v:
                die(f"{rel}: {k}={r.get(k)!r}")
        out = (data_root / rel).read_bytes()
        src = tensor_file(d, name).read_bytes()
        if len(out) != SAMPLE_BYTES or len(src) != QWEIGHT_BYTES:
            die(f"{rel}: sample/source length")
        if sha256_bytes(src) != r["source_sha256"]:
            die(f"{rel}: source tensor hash differs from index")
        if not verify_unpack_struct(src, out):
            die(f"{rel}: sample differs from the struct '<I' re-unpack of {name}")
        sha = sha256_bytes(out)
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        hist = Counter(out)
        if set(hist) - set(range(16)):
            die(f"{rel}: values outside 0..15")
        n = len(out)
        mode, mode_n = hist.most_common(1)[0]
        h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
        if min(hist) != r["minimum"] or max(hist) != r["maximum"] or mode != r["mode"] \
                or abs(mode_n / n - r["mode_share"]) > 1e-5 or abs(h0 - r["h0_bits"]) > 1e-5:
            die(f"{rel}: recomputed stats differ from index")
        if len(hist) != 16 or mode != 8 or mode_n / n > MAX_MODE_SHARE or not (MIN_H0 <= h0 <= MAX_H0):
            die(f"{rel}: degenerate (codes {len(hist)}, mode {mode}, share {mode_n / n:.4f}, H0 {h0:.3f})")
        for k in range(1, 6):
            a_, b_ = hist[8 - k], hist[8 + k]
            if abs(a_ - b_) / max(a_, b_, 1) > MAX_PAIR_DEV:
                die(f"{rel}: asymmetric bell at +/-{k}")
        const = sum(1 for c in range(OUT_F) if len(set(out[c * IN_F:(c + 1) * IN_F])) == 1)
        if const > MAX_CONST_ROWS_FRAC * OUT_F:
            die(f"{rel}: {const} constant output rows")
        agg.update(hist)
        count += 1
        total += n
        print(f"ok {rel} H0={h0:.4f} mode_share={mode_n / n:.4f}")
    if total != EXPECTED_TOTAL_BYTES:
        die(f"total bytes {total} != {EXPECTED_TOTAL_BYTES}")
    man = tomllib.loads(Path(a.manifest).read_text())
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != {SERIES_ID}:
        die(f"manifest series set {sorted(mseries)} != [{SERIES_ID}]")
    s = mseries[SERIES_ID]
    if s["sample_count"] != count or s["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {count}/{total}")
    if (s["numeric_kind"], s["bit_width"]) != ("uint", 8):
        die("manifest numeric_kind/bit_width")
    print(f"verify ok: {count} samples, {total} bytes, aggregate hist {[agg[v] for v in range(16)]}")


def cmd_selftest(a) -> None:
    """Synthetic GPTQ-like module: header parse, slicing, both unpackers, checks."""
    import random
    rng = random.Random(7)
    in_f, out_f = 256, 64
    # ground-truth code matrix code[k][c], bell around 8
    code = [[max(0, min(15, int(round(rng.gauss(8, 2.2))))) for _ in range(out_f)] for _ in range(in_f)]
    words = []
    for r in range(in_f // PACK):
        for c in range(out_f):
            w = 0
            for i in range(PACK):
                w |= code[PACK * r + i][c] << (4 * i)
            words.append(w)
    qw = struct.pack(f"<{len(words)}I", *words)
    qz = struct.pack("<I", QZERO_WORD) * ((in_f // GROUP) * (out_f // PACK))
    gi = struct.pack(f"<{in_f}i", *[k // GROUP for k in range(in_f)])
    sc = struct.pack(f"<{(in_f // GROUP) * out_f}e", *[0.01] * ((in_f // GROUP) * out_f))
    tensors = {"m.qweight": ("I32", [in_f // PACK, out_f], qw), "m.qzeros": ("I32", [in_f // GROUP, out_f // PACK], qz),
               "m.scales": ("F16", [in_f // GROUP, out_f], sc), "m.g_idx": ("I32", [in_f], gi)}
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
    o0, o1 = h["m.qweight"]["data_offsets"]
    got = fileb[8 + n + o0:8 + n + o1]
    assert got == qw
    out = unpack_codes(got, in_f, out_f)
    truth = bytes(code[k][c] for c in range(out_f) for k in range(in_f))  # [out, in] row-major
    assert out == truth, "translate unpacker mismatch"
    assert verify_unpack_struct(got, out, in_f, out_f), "struct unpacker mismatch"
    # hand-checked word: codes 0..7 in nibble order -> 0x76543210
    one = struct.pack("<I", 0x76543210) + b"\x00" * 4 * (out_f - 1)
    one = one + b"\x00" * (out_f * 4 * (in_f // PACK) - len(one))
    u = unpack_codes(one, in_f, out_f)
    assert [u[k] for k in range(8)] == list(range(8)), [u[k] for k in range(8)]
    bad = bytearray(out)
    bad[5] ^= 1
    assert not verify_unpack_struct(got, bytes(bad), in_f, out_f)
    st = code_stats(out, in_f, out_f)
    assert not check_code_stats("syn", st, out_f), check_code_stats("syn", st, out_f)
    assert not check_companion("qz", "qzeros", qz, [in_f // GROUP, out_f // PACK])
    assert not check_companion("gi", "g_idx", gi, [in_f])
    assert check_companion("qz", "qzeros", b"\x88" * len(qz), [in_f // GROUP, out_f // PACK])
    assert check_companion("gi", "g_idx", struct.pack(f"<{in_f}i", *([1] + [k // GROUP for k in range(1, in_f)])), [in_f])
    # degenerate code matrices are rejected
    assert check_code_stats("const", code_stats(bytes([8]) * (in_f * out_f), in_f, out_f), out_f)
    assert check_code_stats("flat", code_stats(bytes(v % 16 for v in range(in_f * out_f)), in_f, out_f), out_f)
    badh = dict(hdr)
    badh["m.g_idx"] = {"dtype": "I32", "shape": [in_f], "data_offsets": [0, 20]}
    try:
        parse_header(json.dumps(badh).encode(), 0, 0)
        raise AssertionError("bad length not caught")
    except ValueError:
        pass
    Path(a.out).write_bytes(fileb)
    print(f"selftest ok; synthetic {len(fileb)} bytes; H0={st['h0_bits']} hist={st['histogram']}; "
          f"expected corpus {EXPECTED_SAMPLES} samples / {EXPECTED_TOTAL_BYTES} bytes")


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
