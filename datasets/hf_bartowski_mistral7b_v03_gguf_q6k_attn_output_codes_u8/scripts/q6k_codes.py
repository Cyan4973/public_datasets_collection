#!/usr/bin/env python3
"""GGUF Q6_K attn_output weight codes of bartowski/Mistral-7B-Instruct-v0.3-GGUF (pure stdlib).

Subcommands
  selftest                      synthetic GGUF header + reference-packed Q6_K blocks
  plan     --download-dir D     parse the pinned GGUF header, print the 32 tensor byte ranges
  check    --download-dir D --name N --file F    semantic check of one fetched tensor slice
  validate --download-dir D     whole-set check, writes downloaded_tensors.tsv (sha256 per slice)
  build    --download-dir D --data-root R --stats S
  verify   --download-dir D --data-root R --manifest M

Q6_K block (llama.cpp ggml-common.h block_q6_K, QK_K = 256, 210 bytes):
  ql[128]  low 4 bits of the 256 codes
  qh[64]   high 2 bits
  scales[16] int8 sub-block scales (16 weights each)
  d        f16 super-block scale (last two bytes)
dequantize_row_q6_K: for each 128-weight half (ql += 64, qh += 32), l = 0..31:
  q[l]    = (ql[l]    & 15) | (((qh[l] >> 0) & 3) << 4)
  q[l+32] = (ql[l+32] & 15) | (((qh[l] >> 2) & 3) << 4)
  q[l+64] = (ql[l]    >> 4) | (((qh[l] >> 4) & 3) << 4)
  q[l+96] = (ql[l+32] >> 4) | (((qh[l] >> 6) & 3) << 4)
  w = d * scales[sub] * (q - 32)
The stored code q (0..63) is what this recipe emits, one byte per weight, in tensor
element order (ne0 fastest), i.e. a row-major [ne1 = 4096 output rows, ne0 = 4096 inputs].
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_bartowski_mistral7b_v03_gguf_q6k_attn_output_codes_u8"
SERIES_ID = "mistral7b_v03_q6k_attn_output_codes_u8"
REVISION = "61fd4167fff3ab01ee1cfe0da183fa27a944db48"
GGUF_NAME = "Mistral-7B-Instruct-v0.3-Q6_K.gguf"
FILE_SIZE = 5947248864
FILE_SHA256 = "757d75df89821a94841f341f3270b0709d36891dd8fbc41dfd059d213b54c3f5"
HEADER_BYTES = 757984  # bytes 0..757983: KV + tensor infos (end 757971) + padding to 32
HEADER_SHA256 = "a28a8755a6624c0c5668dc240dc5c25ac6d15c2ea882049d61a09a056d6892ee"

NUM_LAYERS = 32
NE0 = NE1 = 4096
QK_K = 256
BLOCK_BYTES = 210
GGML_TYPE_F32 = 0
GGML_TYPE_Q6_K = 14
FILE_TYPE_MOSTLY_Q6_K = 18
N_ELEM = NE0 * NE1
N_BLOCKS = N_ELEM // QK_K
TENSOR_BYTES = N_BLOCKS * BLOCK_BYTES          # 13,762,560
SAMPLE_BYTES = N_ELEM                           # 16,777,216
EXPECTED_SAMPLES = NUM_LAYERS
EXPECTED_TOTAL_BYTES = SAMPLE_BYTES * EXPECTED_SAMPLES
AXES = ["output_row_ne1", "input_col_ne0"]

# Degeneracy bounds for one complete tensor (probe of 1,000 blocks of blk.0: H0 5.774,
# 64 distinct codes, mode 0 at 3.9%, bell around 32).
MIN_H0, MAX_H0 = 5.2, 5.99
MAX_MODE_SHARE = 0.10
MAX_ZERO_D_FRAC = 0.001
MAX_CONST_ROWS_FRAC = 0.01

TYPE_BLOCK = {GGML_TYPE_F32: (1, 4), GGML_TYPE_Q6_K: (QK_K, BLOCK_BYTES)}


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tensor_file(d: Path, name: str) -> Path:
    return d / "tensors" / f"{name}.bin"


def sample_rel(layer: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/blk_{layer:02d}_attn_output_q6k_codes.bin"


# ---------------------------------------------------------------- GGUF header parsing

_SCALAR = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


class _Reader:
    def __init__(self, b: bytes):
        self.b, self.o = b, 0

    def take(self, fmt: str):
        size = struct.calcsize("<" + fmt)
        if self.o + size > len(self.b):
            raise ValueError("truncated GGUF header")
        v = struct.unpack_from("<" + fmt, self.b, self.o)[0]
        self.o += size
        return v

    def string(self) -> str:
        n = self.take("Q")
        if n > 1 << 24 or self.o + n > len(self.b):
            raise ValueError("bad GGUF string length")
        s = self.b[self.o:self.o + n].decode("utf-8")
        self.o += n
        return s

    def value(self, t: int):
        if t == 8:
            return self.string()
        if t == 9:
            et, n = self.take("I"), self.take("Q")
            if n > 1 << 24:
                raise ValueError("bad GGUF array length")
            return [self.value(et) for _ in range(n)]
        if t not in _SCALAR:
            raise ValueError(f"unknown GGUF value type {t}")
        return self.take(_SCALAR[t])


def parse_gguf(raw: bytes) -> dict:
    r = _Reader(raw)
    if raw[:4] != b"GGUF":
        raise ValueError("not a GGUF file")
    r.o = 4
    version = r.take("I")
    if version != 3:
        raise ValueError(f"GGUF version {version} != 3")
    n_tensors, n_kv = r.take("Q"), r.take("Q")
    kv = {}
    for _ in range(n_kv):
        k = r.string()
        kv[k] = r.value(r.take("I"))
    tensors = []
    for _ in range(n_tensors):
        name = r.string()
        nd = r.take("I")
        dims = [r.take("Q") for _ in range(nd)]
        tensors.append({"name": name, "dims": dims, "type": r.take("I"), "offset": r.take("Q")})
    align = kv.get("general.alignment", 32)
    if not isinstance(align, int) or align <= 0 or align & (align - 1):
        raise ValueError(f"bad general.alignment {align!r}")
    end = r.o
    data_start = (end + align - 1) // align * align
    return {"version": version, "kv": kv, "tensors": tensors, "header_end": end,
            "alignment": align, "data_start": data_start}


def tensor_nbytes(t: dict) -> int:
    if t["type"] not in TYPE_BLOCK:
        raise ValueError(f"{t['name']}: unexpected ggml type {t['type']}")
    blk, nb = TYPE_BLOCK[t["type"]]
    n = 1
    for x in t["dims"]:
        n *= x
    if t["dims"][0] % blk:
        raise ValueError(f"{t['name']}: ne0 not a multiple of block size")
    return n // blk * nb


def make_plan(raw: bytes, file_size: int = FILE_SIZE, num_layers: int = NUM_LAYERS,
              ne: tuple[int, int] = (NE0, NE1)) -> list[dict]:
    g = parse_gguf(raw)
    kv = g["kv"]
    if kv.get("general.architecture") != "llama" or kv.get("general.file_type") != FILE_TYPE_MOSTLY_Q6_K:
        raise ValueError(f"unexpected arch/file_type {kv.get('general.architecture')}/{kv.get('general.file_type')}")
    if kv.get("llama.block_count") != num_layers or kv.get("llama.embedding_length") != ne[0]:
        raise ValueError("unexpected block_count/embedding_length")
    if kv.get("general.quantization_version") != 2:
        raise ValueError("unexpected quantization_version")
    if len(raw) < g["data_start"]:
        raise ValueError("header range shorter than data_start")
    # every tensor: aligned, contiguous up to alignment padding, last one ends at the file size
    ts = sorted(g["tensors"], key=lambda t: t["offset"])
    pos = 0
    for t in ts:
        if t["offset"] % g["alignment"] or t["offset"] != (pos + g["alignment"] - 1) // g["alignment"] * g["alignment"]:
            raise ValueError(f"{t['name']}: offset {t['offset']} not contiguous/aligned (expected after {pos})")
        pos = t["offset"] + tensor_nbytes(t)
    if g["data_start"] + pos != file_size:
        raise ValueError(f"data section ends at {g['data_start'] + pos}, file size {file_size}")
    by_name = {t["name"]: t for t in g["tensors"]}
    plan = []
    for layer in range(num_layers):
        name = f"blk.{layer}.attn_output.weight"
        t = by_name.get(name)
        if t is None:
            raise ValueError(f"{name} missing")
        if t["type"] != GGML_TYPE_Q6_K or t["dims"] != [ne[0], ne[1]]:
            raise ValueError(f"{name}: type {t['type']} dims {t['dims']}")
        n = tensor_nbytes(t)
        start = g["data_start"] + t["offset"]
        plan.append({"name": name, "layer": layer, "start": start, "end": start + n - 1, "length": n})
    return plan


def load_plan(d: Path) -> list[dict]:
    raw = (d / "header.bin").read_bytes()
    if len(raw) != HEADER_BYTES or sha256_bytes(raw) != HEADER_SHA256:
        die("header.bin size/sha256 differs from the pinned header")
    try:
        plan = make_plan(raw)
    except ValueError as e:
        die(str(e))
    if len(plan) != EXPECTED_SAMPLES or any(p["length"] != TENSOR_BYTES for p in plan):
        die("plan does not hold 32 tensors of 13,762,560 bytes")
    return plan


# ---------------------------------------------------------------- unpacking

def _f16(h: int) -> float:
    return struct.unpack("<e", struct.pack("<H", h))[0]


def unpack_codes(data: bytes) -> bytes:
    """Fast path: gather the ql/qh byte planes of all blocks, combine with big-int masks."""
    nb = len(data) // BLOCK_BYTES
    if nb * BLOCK_BYTES != len(data):
        raise ValueError("data length not a multiple of 210")
    out_parts: list[list[bytes]] = [[] for _ in range(8)]
    n = nb * 32
    m0f = int.from_bytes(b"\x0f" * n, "little")
    m03 = int.from_bytes(b"\x03" * n, "little")
    for h in range(2):
        qa = b"".join(data[i * BLOCK_BYTES + 64 * h: i * BLOCK_BYTES + 64 * h + 32] for i in range(nb))
        qb = b"".join(data[i * BLOCK_BYTES + 64 * h + 32: i * BLOCK_BYTES + 64 * h + 64] for i in range(nb))
        qh = b"".join(data[i * BLOCK_BYTES + 128 + 32 * h: i * BLOCK_BYTES + 160 + 32 * h] for i in range(nb))
        a, b, c = (int.from_bytes(x, "little") for x in (qa, qb, qh))
        ys = (
            (a & m0f) | ((c & m03) << 4),
            (b & m0f) | (((c >> 2) & m03) << 4),
            ((a >> 4) & m0f) | (((c >> 4) & m03) << 4),
            ((b >> 4) & m0f) | (((c >> 6) & m03) << 4),
        )
        for j, y in enumerate(ys):
            out_parts[4 * h + j] = y.to_bytes(n, "little")
    planes = out_parts
    return b"".join(planes[k][i * 32:(i + 1) * 32] for i in range(nb) for k in range(8))


def unpack_block_reference(blk: bytes) -> list[int]:
    """Literal transcription of llama.cpp dequantize_row_q6_K indexing (codes only)."""
    y = [0] * QK_K
    ql, qh = 0, 128
    for n in range(0, QK_K, 128):
        for l in range(32):
            y[n + l] = (blk[ql + l] & 0xF) | (((blk[qh + l] >> 0) & 3) << 4)
            y[n + l + 32] = (blk[ql + l + 32] & 0xF) | (((blk[qh + l] >> 2) & 3) << 4)
            y[n + l + 64] = (blk[ql + l] >> 4) | (((blk[qh + l] >> 4) & 3) << 4)
            y[n + l + 96] = (blk[ql + l + 32] >> 4) | (((blk[qh + l] >> 6) & 3) << 4)
        ql += 64
        qh += 32
    return y


def dequant_block_reference(blk: bytes) -> list[float]:
    d = _f16(struct.unpack_from("<H", blk, 208)[0])
    sc = struct.unpack_from("<16b", blk, 192)
    q = unpack_block_reference(blk)
    return [d * sc[i // 16] * (q[i] - 32) for i in range(QK_K)]


def pack_block_reference(codes: list[int], scales: list[int], d_bits: int) -> bytes:
    """Reference packer (llama.cpp quantize_row_q6_K_ref layout) for synthetic tests."""
    ql = bytearray(128)
    qh = bytearray(64)
    for j in range(0, QK_K, 128):
        for l in range(32):
            q1, q2, q3, q4 = codes[j + l], codes[j + l + 32], codes[j + l + 64], codes[j + l + 96]
            ql[j // 2 + l] = (q1 & 0xF) | ((q3 & 0xF) << 4)
            ql[j // 2 + l + 32] = (q2 & 0xF) | ((q4 & 0xF) << 4)
            qh[j // 4 + l] = (q1 >> 4) | ((q2 >> 4) << 2) | ((q3 >> 4) << 4) | ((q4 >> 4) << 6)
    return bytes(ql) + bytes(qh) + struct.pack("<16b", *scales) + struct.pack("<H", d_bits)


def repack_from_codes(codes: bytes, nb: int) -> tuple[bytes, bytes]:
    """Inverse direction (used by verify): codes -> concatenated ql[128] and qh[64] of every block."""
    lo = codes.translate(bytes(v & 0xF for v in range(256)))
    hi = codes.translate(bytes((v >> 4) & 3 for v in range(256)))
    ql_parts, qh_parts = [], []
    for i in range(nb):
        base = i * QK_K
        for j in (0, 128):
            l1 = lo[base + j: base + j + 32]
            l2 = lo[base + j + 32: base + j + 64]
            l3 = lo[base + j + 64: base + j + 96]
            l4 = lo[base + j + 96: base + j + 128]
            h1 = hi[base + j: base + j + 32]
            h2 = hi[base + j + 32: base + j + 64]
            h3 = hi[base + j + 64: base + j + 96]
            h4 = hi[base + j + 96: base + j + 128]
            ql_parts.append(bytes(x | (y << 4) for x, y in zip(l1, l3)))
            ql_parts.append(bytes(x | (y << 4) for x, y in zip(l2, l4)))
            qh_parts.append(bytes(a | (b << 2) | (c << 4) | (e << 6) for a, b, c, e in zip(h1, h2, h3, h4)))
    return b"".join(ql_parts), b"".join(qh_parts)


def source_planes(data: bytes, nb: int) -> tuple[bytes, bytes]:
    ql = b"".join(data[i * BLOCK_BYTES: i * BLOCK_BYTES + 128] for i in range(nb))
    qh = b"".join(data[i * BLOCK_BYTES + 128: i * BLOCK_BYTES + 192] for i in range(nb))
    return ql, qh


# ---------------------------------------------------------------- checks

def block_d_stats(data: bytes) -> dict:
    nb = len(data) // BLOCK_BYTES
    zero = nonfinite = 0
    mags = []
    for i in range(nb):
        h = struct.unpack_from("<H", data, i * BLOCK_BYTES + 208)[0]
        if (h & 0x7C00) == 0x7C00:
            nonfinite += 1
            continue
        v = abs(_f16(h))
        if v == 0.0:
            zero += 1
        elif i % 64 == 0:
            mags.append(v)
    mags.sort()
    return {"blocks": nb, "d_zero": zero, "d_nonfinite": nonfinite,
            "d_abs_median": mags[len(mags) // 2] if mags else 0.0}


def code_stats(codes: bytes, ne0: int = NE0) -> dict:
    hist = Counter(codes)
    n = len(codes)
    mode, mode_n = hist.most_common(1)[0]
    h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
    rows = n // ne0
    const = sum(1 for r in range(rows) if codes[r * ne0:(r + 1) * ne0].count(codes[r * ne0]) == ne0)
    return {"histogram": [hist.get(v, 0) for v in range(64)], "distinct": len(hist),
            "min": min(hist), "max": max(hist), "mode": mode, "mode_share": round(mode_n / n, 6),
            "h0_bits": round(h0, 6), "const_rows": const}


def check_stats(name: str, st: dict, dst: dict, rows: int = NE1) -> list[str]:
    errs = []
    if st["distinct"] != 64 or st["min"] != 0 or st["max"] != 63:
        errs.append(f"{name}: {st['distinct']} distinct codes, range {st['min']}..{st['max']}")
    if st["mode_share"] > MAX_MODE_SHARE:
        errs.append(f"{name}: mode {st['mode']} share {st['mode_share']}")
    if not (MIN_H0 <= st["h0_bits"] <= MAX_H0):
        errs.append(f"{name}: H0 {st['h0_bits']} outside [{MIN_H0}, {MAX_H0}]")
    if st["const_rows"] > MAX_CONST_ROWS_FRAC * rows:
        errs.append(f"{name}: {st['const_rows']} constant rows")
    if dst["d_nonfinite"] or dst["d_zero"] > MAX_ZERO_D_FRAC * dst["blocks"]:
        errs.append(f"{name}: d non-finite {dst['d_nonfinite']} zero {dst['d_zero']}")
    if not (1e-8 < dst["d_abs_median"] < 1e-2):
        errs.append(f"{name}: implausible median |d| {dst['d_abs_median']}")
    return errs


def check_slice(name: str, data: bytes) -> tuple[list[str], dict]:
    if len(data) != TENSOR_BYTES:
        return [f"{name}: {len(data)} bytes != {TENSOR_BYTES}"], {}
    codes = unpack_codes(data)
    st = code_stats(codes)
    dst = block_d_stats(data)
    return check_stats(name, st, dst), {**st, **dst}


# ---------------------------------------------------------------- commands

def cmd_plan(a) -> None:
    for p in load_plan(Path(a.download_dir)):
        print(f"{p['name']}\t{p['layer']}\t{p['start']}\t{p['end']}\t{p['length']}")


def cmd_check(a) -> None:
    d = Path(a.download_dir)
    plan = {p["name"]: p for p in load_plan(d)}
    if a.name not in plan:
        die(f"{a.name} not in plan")
    errs, st = check_slice(a.name, Path(a.file).read_bytes())
    if errs:
        die("; ".join(errs))
    print(f"ok {a.name} H0={st['h0_bits']} mode={st['mode']}@{st['mode_share']} median|d|={st['d_abs_median']:.3g} "
          f"d_zero={st['d_zero']}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    lines = ["name\tlayer\tstart\tend\tlength\tsha256"]
    for p in plan:
        f = tensor_file(d, p["name"])
        if not f.is_file():
            die(f"missing {f}")
        data = f.read_bytes()
        if len(data) != p["length"]:
            die(f"{p['name']}: {len(data)} bytes")
        lines.append(f"{p['name']}\t{p['layer']}\t{p['start']}\t{p['end']}\t{p['length']}\t{sha256_bytes(data)}")
    extra = sorted(set(x.name for x in (d / "tensors").iterdir()) - {tensor_file(d, p["name"]).name for p in plan})
    if extra:
        die(f"unexpected files in tensors/: {extra[:5]}")
    (d / "downloaded_tensors.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} tensors, {sum(p['length'] for p in plan)} bytes")


def _recorded(d: Path) -> dict:
    tsv = d / "downloaded_tensors.tsv"
    if not tsv.is_file():
        die("downloaded_tensors.tsv missing; run download.sh")
    return {f[0]: f[5] for f in (l.split("\t") for l in tsv.read_text().splitlines()[1:]) if len(f) == 6}


def cmd_build(a) -> None:
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    plan = load_plan(d)
    recorded = _recorded(d)
    sd = data_root / "samples" / DATASET_ID / SERIES_ID
    sd.mkdir(parents=True, exist_ok=True)
    for old in sd.glob("*"):
        old.unlink()
    rows = []
    stats = {"dataset_id": DATASET_ID, "revision": REVISION, "source_file": GGUF_NAME, "tensors": []}
    agg = [0] * 64
    for p in plan:
        data = tensor_file(d, p["name"]).read_bytes()
        src_sha = sha256_bytes(data)
        if recorded.get(p["name"]) != src_sha:
            die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
        codes = unpack_codes(data)
        st = code_stats(codes)
        dst = block_d_stats(data)
        errs = check_stats(p["name"], st, dst)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["layer"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(codes)
        os.replace(tmp, out)
        for v in range(64):
            agg[v] += st["histogram"][v]
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
            "shape": [NE1, NE0], "axes": AXES, "layer": p["layer"],
            "source_field": p["name"], "source_file": GGUF_NAME,
            "source_byte_range": [p["start"], p["end"]], "source_sha256": src_sha,
            "revision": REVISION, "sha256": sha256_bytes(codes),
            "minimum": st["min"], "maximum": st["max"], "mode": st["mode"],
            "mode_share": st["mode_share"], "h0_bits": st["h0_bits"],
        })
        stats["tensors"].append({"name": p["name"], **st, **dst})
        print(f"wrote {rel} H0={st['h0_bits']} mode={st['mode']}@{st['mode_share']} "
              f"code0={st['histogram'][0]} code32={st['histogram'][32]} code63={st['histogram'][63]}")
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
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes, aggregate H0 {stats['h0_bits']}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # independent re-derivation of the tensor set straight from the raw header
    raw = (d / "header.bin").read_bytes()
    if len(raw) != HEADER_BYTES or sha256_bytes(raw) != HEADER_SHA256:
        die("header.bin differs from the pinned header")
    g = parse_gguf(raw)
    if g["kv"].get("general.file_type") != FILE_TYPE_MOSTLY_Q6_K:
        die("general.file_type")
    tinfo = {t["name"]: t for t in g["tensors"]}
    expected = {}
    for layer in range(NUM_LAYERS):
        name = f"blk.{layer}.attn_output.weight"
        t = tinfo[name]
        if t["type"] != GGML_TYPE_Q6_K or t["dims"] != [NE0, NE1]:
            die(f"{name}: type/dims")
        expected[sample_rel(layer)] = (name, layer, g["data_start"] + t["offset"])
    recorded = _recorded(d)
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
        name, layer, start = expected[rel]
        if r["series_id"] != SERIES_ID or r["source_field"] != name or r["layer"] != layer \
                or r["source_byte_range"] != [start, start + TENSOR_BYTES - 1] or r["shape"] != [NE1, NE0]:
            die(f"{rel}: index metadata mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                     ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", SAMPLE_BYTES), ("value_count", SAMPLE_BYTES)):
            if r.get(k) != v:
                die(f"{rel}: {k}={r.get(k)!r}")
        out = (data_root / rel).read_bytes()
        src = tensor_file(d, name).read_bytes()
        if len(out) != SAMPLE_BYTES or len(src) != TENSOR_BYTES:
            die(f"{rel}: sample/source length")
        ssha = sha256_bytes(src)
        if ssha != r["source_sha256"] or ssha != recorded.get(name):
            die(f"{rel}: source slice hash differs from index/downloaded_tensors.tsv")
        # (1) inverse direction: re-pack the stored codes into ql/qh planes, compare with the source
        ql, qh = repack_from_codes(out, N_BLOCKS)
        sql, sqh = source_planes(src, N_BLOCKS)
        if ql != sql or qh != sqh:
            die(f"{rel}: re-packed ql/qh planes differ from the source tensor")
        if max(out) > 63:
            die(f"{rel}: code above 63")
        # (2) literal llama.cpp indexing on every 97th block
        for i in range(0, N_BLOCKS, 97):
            if bytes(unpack_block_reference(src[i * BLOCK_BYTES:(i + 1) * BLOCK_BYTES])) != out[i * QK_K:(i + 1) * QK_K]:
                die(f"{rel}: block {i} differs from the reference decode")
        sha = sha256_bytes(out)
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        hist = Counter(out)
        n = len(out)
        mode, mode_n = hist.most_common(1)[0]
        h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
        if min(hist) != r["minimum"] or max(hist) != r["maximum"] or mode != r["mode"] \
                or abs(mode_n / n - r["mode_share"]) > 1e-5 or abs(h0 - r["h0_bits"]) > 1e-5:
            die(f"{rel}: recomputed stats differ from index")
        const = sum(1 for k in range(NE1) if len(set(out[k * NE0:(k + 1) * NE0])) == 1)
        st = {"distinct": len(hist), "min": min(hist), "max": max(hist), "mode": mode,
              "mode_share": mode_n / n, "h0_bits": h0, "const_rows": const}
        errs = check_stats(rel, st, block_d_stats(src))
        if errs:
            die("; ".join(errs))
        agg.update(hist)
        count += 1
        total += n
        print(f"ok {rel} H0={h0:.4f} mode={mode}@{mode_n / n:.4f}")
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
    print(f"verify ok: {count} samples, {total} bytes, aggregate hist {[agg[v] for v in range(64)]}")


def _gguf_kv(k: str, t: int, v) -> bytes:
    kb = k.encode()
    out = struct.pack("<Q", len(kb)) + kb + struct.pack("<I", t)
    if t == 8:
        vb = v.encode()
        return out + struct.pack("<Q", len(vb)) + vb
    if t == 9:
        return out + struct.pack("<IQ", 8, len(v)) + b"".join(struct.pack("<Q", len(s)) + s.encode() for s in v)
    return out + struct.pack("<" + _SCALAR[t], v)


def _synthetic_gguf(ne: tuple[int, int], layers: int, alignment: int | None) -> tuple[bytes, int, list[int]]:
    kvs = [("general.architecture", 8, "llama"), ("general.file_type", 4, FILE_TYPE_MOSTLY_Q6_K),
           ("llama.block_count", 4, layers), ("llama.embedding_length", 4, ne[0]),
           ("tokenizer.ggml.tokens", 9, ["a", "bb", "ccc"]), ("general.quantization_version", 4, 2)]
    if alignment:
        kvs.append(("general.alignment", 4, alignment))
    al = alignment or 32
    tensors = []
    pos = 0
    for layer in range(layers):
        for nm, dims, ty in ((f"blk.{layer}.attn_norm.weight", [ne[0]], GGML_TYPE_F32),
                             (f"blk.{layer}.attn_output.weight", [ne[0], ne[1]], GGML_TYPE_Q6_K)):
            pos = (pos + al - 1) // al * al
            tensors.append((nm, dims, ty, pos))
            pos += tensor_nbytes({"name": nm, "dims": dims, "type": ty})
    hdr = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(kvs)) + b"".join(_gguf_kv(*x) for x in kvs)
    for nm, dims, ty, off in tensors:
        nb = nm.encode()
        hdr += struct.pack("<Q", len(nb)) + nb + struct.pack("<I", len(dims)) + \
            b"".join(struct.pack("<Q", x) for x in dims) + struct.pack("<IQ", ty, off)
    ds = (len(hdr) + al - 1) // al * al
    hdr += b"\0" * (ds - len(hdr))
    return hdr, ds + pos, [ds + t[3] for t in tensors if t[2] == GGML_TYPE_Q6_K]


def cmd_selftest(a) -> None:
    import random
    rng = random.Random(14)
    # header parsing, with and without general.alignment
    for al in (None, 64):
        hdr, fsize, starts = _synthetic_gguf((512, 8), 3, al)
        plan = make_plan(hdr, fsize, 3, (512, 8))
        if [p["start"] for p in plan] != starts or any(p["length"] != 512 * 8 // 256 * 210 for p in plan):
            die(f"selftest: plan offsets (alignment {al})")
        try:
            make_plan(hdr, fsize + 1, 3, (512, 8))
            die("selftest: wrong file size accepted")
        except ValueError:
            pass
    # Q6_K blocks from a reference packer
    nb = 300
    blocks, codes_all, refs = [], [], []
    for i in range(nb):
        codes = [rng.randrange(64) for _ in range(QK_K)]
        if i == 0:
            codes = list(range(64)) * 4
        scales = [rng.randrange(-128, 128) for _ in range(16)]
        d_bits = struct.unpack("<H", struct.pack("<e", rng.choice([1, -1]) * rng.uniform(1e-6, 1e-4)))[0]
        blk = pack_block_reference(codes, scales, d_bits)
        if len(blk) != BLOCK_BYTES:
            die("selftest: block size")
        if unpack_block_reference(blk) != codes:
            die(f"selftest: reference unpack block {i}")
        deq = dequant_block_reference(blk)
        dv = _f16(d_bits)
        if any(abs(deq[k] - dv * scales[k // 16] * (codes[k] - 32)) > 1e-12 for k in range(QK_K)):
            die("selftest: dequant")
        blocks.append(blk)
        codes_all.extend(codes)
    data = b"".join(blocks)
    fast = unpack_codes(data)
    if fast != bytes(codes_all):
        die("selftest: fast unpack differs from known codes")
    ql, qh = repack_from_codes(fast, nb)
    if (ql, qh) != source_planes(data, nb):
        die("selftest: repack differs from source planes")
    # hand-checked block: all codes 0x2A (=42 -> ql nibble 0xA, qh bits 2) -> ql 0xAA, qh 0xAA
    blk = pack_block_reference([42] * QK_K, [1] * 16, 0x3C00)
    if blk[:128] != b"\xaa" * 128 or blk[128:192] != b"\xaa" * 64 or dequant_block_reference(blk)[0] != 10.0:
        die("selftest: hand-checked block")
    # positional check: code index k carries value k % 64 in block 0 (sub-plane ordering)
    if list(fast[:QK_K]) != list(range(64)) * 4:
        die("selftest: element order")
    # degenerate input rejected
    st = code_stats(bytes([32]) * (NE0 * 4), NE0)
    if not check_stats("const", st, {"blocks": 1, "d_zero": 0, "d_nonfinite": 0, "d_abs_median": 1e-5}, 4):
        die("selftest: constant codes accepted")
    if not check_stats("nan", code_stats(bytes(range(64)) * 64 * 4, NE0),
                       {"blocks": 10, "d_zero": 0, "d_nonfinite": 1, "d_abs_median": 1e-5}, 4):
        die("selftest: non-finite d accepted")
    print("selftest ok: GGUF header parse (alignment default/64), Q6_K pack/unpack/repack/dequant, checks")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for nm in ("plan", "validate"):
        p = sub.add_parser(nm)
        p.add_argument("--download-dir", required=True)
    p = sub.add_parser("check")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--file", required=True)
    p = sub.add_parser("build")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--stats", required=True)
    p = sub.add_parser("verify")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "plan": cmd_plan, "check": cmd_check, "validate": cmd_validate,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
