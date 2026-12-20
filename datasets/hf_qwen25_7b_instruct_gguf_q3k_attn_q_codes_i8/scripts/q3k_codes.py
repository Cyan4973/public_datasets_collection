#!/usr/bin/env python3
"""GGUF Q3_K attn_q weight codes of Qwen/Qwen2.5-7B-Instruct-GGUF q3_k_m (pure stdlib).

Subcommands
  selftest                      synthetic GGUF header + reference-packed Q3_K blocks
  plan     --download-dir D     parse the pinned GGUF header, print the 28 tensor byte ranges
  check    --download-dir D --name N --file F    semantic check of one fetched tensor slice
  validate --download-dir D     whole-set check, writes downloaded_tensors.tsv (sha256 per slice)
  build    --download-dir D --data-root R --stats S
  verify   --download-dir D --data-root R --manifest M

Q3_K block (llama.cpp ggml-common.h block_q3_K, QK_K = 256, 110 bytes):
  hmask[32]  high bit of every 3-bit code (element e -> hmask[e % 32] bit e // 32)
  qs[64]     low 2 bits (element 128n + 32j + l -> qs[32n + l] bits 2j..2j+1)
  scales[12] sixteen 6-bit sub-block scales (16 weights each), packed
  d          f16 super-block scale (last two bytes)
dequantize_row_q3_K: m = 1; for n in (0, 128): shift = 0; for j in 0..3:
  for l in 0..31: q = ((qs[l] >> shift) & 3) - ((hm[l] & m) ? 0 : 4)
  shift += 2; m <<= 1     (m is NOT reset between the halves: bits 0-3, then 4-7)
  after each half: qs += 32 (hm stays at hmask[0..31])
  w = d * (scale6[sub] - 32) * q
The stored code q (-4..3) is what this recipe emits, one int8 byte per weight, in
tensor element order (ne0 fastest), i.e. a row-major [ne1 = 3584 rows, ne0 = 3584 cols].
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

DATASET_ID = "hf_qwen25_7b_instruct_gguf_q3k_attn_q_codes_i8"
SERIES_ID = "qwen25_7b_instruct_q3k_attn_q_codes_i8"
REVISION = "bb5d59e06d9551d752d08b292a50eb208b07ab1f"
GGUF_NAME = "qwen2.5-7b-instruct-q3_k_m.gguf"
FILE_SIZE = 3808391072
FILE_SHA256 = "a96b16179dc6cc9afdf0cf7a96a80c199cbd00b9be207c3465be21cb721cca5e"
HEADER_BYTES = 5953440  # bytes 0..5953439: KV + 339 tensor infos (end 5953433) + padding to 32
HEADER_SHA256 = "5ad5ff1e1f877dd18ae63f74286b8ffaa0a72f41ba2b28a579b74ddb008e2752"

NUM_LAYERS = 28
NE0 = NE1 = 3584
QK_K = 256
BLOCK_BYTES = 110
GGML_TYPE_F32 = 0
GGML_TYPE_F16 = 1
GGML_TYPE_Q3_K = 11
GGML_TYPE_Q4_K = 12
GGML_TYPE_Q5_K = 13
GGML_TYPE_Q6_K = 14
FILE_TYPE_MOSTLY_Q3_K_M = 12
ARCH = "qwen2"
N_ELEM = NE0 * NE1
N_BLOCKS = N_ELEM // QK_K                      # 50,176
TENSOR_BYTES = N_BLOCKS * BLOCK_BYTES          # 5,519,360
SAMPLE_BYTES = N_ELEM                          # 12,845,056
EXPECTED_SAMPLES = NUM_LAYERS
EXPECTED_TOTAL_BYTES = SAMPLE_BYTES * EXPECTED_SAMPLES
AXES = ["output_row_ne1", "input_col_ne0"]

# Anti-degeneracy bounds for one complete tensor. They are deliberately loose: layers
# differ a lot (blk.0: H0 2.873, mode 0 at 21.1%, -4 at 7.5%; blk.1: H0 2.381, mode 0
# at 46.8%), so the bounds only reject collapsed or broken decodes, not layer variation.
MIN_H0, MAX_H0 = 1.2, 2.995
MAX_MODE_SHARE = 0.80
MIN_NEG4_SHARE, MAX_NEG4_SHARE = 0.0005, 0.30
MAX_ZERO_D_FRAC = 0.001
MAX_CONST_ROWS_FRAC = 0.01

TYPE_BLOCK = {GGML_TYPE_F32: (1, 4), GGML_TYPE_F16: (1, 2), GGML_TYPE_Q3_K: (QK_K, 110),
              GGML_TYPE_Q4_K: (QK_K, 144), GGML_TYPE_Q5_K: (QK_K, 176), GGML_TYPE_Q6_K: (QK_K, 210)}

# int8 two's-complement byte of code L - 4 for L = 0..7, and the inverse
L_TO_BYTE = bytes(((v & 7) - 4) & 0xFF for v in range(256))
BYTE_TO_L = bytes(((v - 252) & 0xFF) if v >= 252 else (v + 4 if v <= 3 else 0xFF) for v in range(256))


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tensor_file(d: Path, name: str) -> Path:
    return d / "tensors" / f"{name}.bin"


def sample_rel(layer: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/blk_{layer:02d}_attn_q_q3k_codes.bin"


def to_signed(b: int) -> int:
    return b - 256 if b >= 128 else b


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
    if kv.get("general.architecture") != ARCH or kv.get("general.file_type") != FILE_TYPE_MOSTLY_Q3_K_M:
        raise ValueError(f"unexpected arch/file_type {kv.get('general.architecture')}/{kv.get('general.file_type')}")
    if kv.get(f"{ARCH}.block_count") != num_layers or kv.get(f"{ARCH}.embedding_length") != ne[0]:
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
        name = f"blk.{layer}.attn_q.weight"
        t = by_name.get(name)
        if t is None:
            raise ValueError(f"{name} missing")
        # the type is asserted from the parsed header, never assumed from the q3_k_m mix
        if t["type"] != GGML_TYPE_Q3_K or t["dims"] != [ne[0], ne[1]]:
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
        die(f"plan does not hold {EXPECTED_SAMPLES} tensors of {TENSOR_BYTES} bytes")
    return plan


# ---------------------------------------------------------------- unpacking

def _f16(h: int) -> float:
    return struct.unpack("<e", struct.pack("<H", h))[0]


def unpack_codes(data: bytes) -> bytes:
    """Fast path: gather hmask/qs byte planes of all blocks, combine with big-int masks.

    For group (n, j) (32 consecutive elements 128n + 32j + 0..31 of every block):
      L = ((qs[32n + l] >> 2j) & 3) | (((hmask[l] >> (4n + j)) & 1) << 2), code = L - 4.
    """
    nb = len(data) // BLOCK_BYTES
    if nb * BLOCK_BYTES != len(data):
        raise ValueError("data length not a multiple of 110")
    n = nb * 32
    m03 = int.from_bytes(b"\x03" * n, "little")
    m01 = int.from_bytes(b"\x01" * n, "little")
    hm = int.from_bytes(b"".join(data[i * BLOCK_BYTES: i * BLOCK_BYTES + 32] for i in range(nb)), "little")
    planes: list[bytes] = []
    for h in range(2):
        qs = int.from_bytes(b"".join(data[i * BLOCK_BYTES + 32 + 32 * h: i * BLOCK_BYTES + 64 + 32 * h]
                                     for i in range(nb)), "little")
        for j in range(4):
            y = ((qs >> (2 * j)) & m03) | (((hm >> (4 * h + j)) & m01) << 2)
            planes.append(y.to_bytes(n, "little").translate(L_TO_BYTE))
    return b"".join(planes[k][i * 32:(i + 1) * 32] for i in range(nb) for k in range(8))


def _q3k_scales_literal(sc12: bytes) -> list[int]:
    """Literal port of the aux[]/kmask unpack of the 12-byte scale field (returns raw 6-bit values)."""
    kmask1, kmask2 = 0x03030303, 0x0F0F0F0F
    aux = list(struct.unpack("<3I", sc12)) + [0]
    tmp = aux[2]
    aux[2] = ((aux[0] >> 4) & kmask2) | (((tmp >> 4) & kmask1) << 4)
    aux[3] = ((aux[1] >> 4) & kmask2) | (((tmp >> 6) & kmask1) << 4)
    aux[0] = (aux[0] & kmask2) | (((tmp >> 0) & kmask1) << 4)
    aux[1] = (aux[1] & kmask2) | (((tmp >> 2) & kmask1) << 4)
    return list(struct.unpack("<16b", struct.pack("<4I", *[a & 0xFFFFFFFF for a in aux])))


def dequant_block_literal(blk: bytes) -> tuple[list[int], list[float]]:
    """Literal transcription of llama.cpp dequantize_row_q3_K for one block: (codes, weights)."""
    d_all = _f16(struct.unpack_from("<H", blk, 108)[0])
    scales = _q3k_scales_literal(blk[96:108])
    codes: list[int] = []
    ys: list[float] = []
    q = 32          # x[i].qs
    hm = 0          # x[i].hmask
    m = 1
    is_ = 0
    for _n in range(0, QK_K, 128):
        shift = 0
        for _j in range(4):
            dl = d_all * (scales[is_] - 32)
            is_ += 1
            for l in range(16):
                c = ((blk[q + l + 0] >> shift) & 3) - (0 if (blk[hm + l + 0] & m) else 4)
                codes.append(c)
                ys.append(dl * c)
            dl = d_all * (scales[is_] - 32)
            is_ += 1
            for l in range(16):
                c = ((blk[q + l + 16] >> shift) & 3) - (0 if (blk[hm + l + 16] & m) else 4)
                codes.append(c)
                ys.append(dl * c)
            shift += 2
            m = (m << 1) & 0xFF
        q += 32
    return codes, ys


def unpack_block_reference(blk: bytes) -> bytes:
    codes, _ = dequant_block_literal(blk)
    return bytes(c & 0xFF for c in codes)


def pack_block_reference(codes: list[int], scales6: list[int], d_bits: int) -> bytes:
    """Reference packer (llama.cpp quantize_row_q3_K_ref layout) for synthetic tests.

    codes in -4..3, scales6 the stored 6-bit scale values 0..63 (= Ls + 32 in the C code).
    """
    L = [c + 4 for c in codes]
    hmask = bytearray(32)
    m, hmb = 0, 1
    for j in range(QK_K):
        if L[j] > 3:
            hmask[m] |= hmb
            L[j] -= 4
        m += 1
        if m == QK_K // 8:
            m = 0
            hmb <<= 1
    qs = bytearray(64)
    for j in range(0, QK_K, 128):
        for l in range(32):
            qs[j // 4 + l] = L[j + l] | (L[j + l + 32] << 2) | (L[j + l + 64] << 4) | (L[j + l + 96] << 6)
    sc = bytearray(12)
    for j in range(16):
        lv = scales6[j]
        if j < 8:
            sc[j] = lv & 0xF
        else:
            sc[j - 8] |= (lv & 0xF) << 4
        lv >>= 4
        sc[j % 4 + 8] |= lv << (2 * (j // 4))
    return bytes(hmask) + bytes(qs) + bytes(sc) + struct.pack("<H", d_bits)


def repack_from_codes(codes: bytes, nb: int) -> tuple[bytes, bytes]:
    """Inverse direction (used by verify): codes -> concatenated hmask[32] and qs[64] of every block."""
    L = codes.translate(BYTE_TO_L)
    if b"\xff" in L:
        raise ValueError("stored code outside -4..3")
    lo = L.translate(bytes(v & 3 for v in range(256)))
    hi = L.translate(bytes((v >> 2) & 1 for v in range(256)))
    hm_parts, qs_parts = [], []
    for i in range(nb):
        base = i * QK_K
        g = [hi[base + 32 * k: base + 32 * k + 32] for k in range(8)]
        hm_parts.append(bytes(g[0][l] | (g[1][l] << 1) | (g[2][l] << 2) | (g[3][l] << 3)
                              | (g[4][l] << 4) | (g[5][l] << 5) | (g[6][l] << 6) | (g[7][l] << 7)
                              for l in range(32)))
        for j in (0, 128):
            a, b, c, e = (lo[base + j + 32 * k: base + j + 32 * k + 32] for k in range(4))
            qs_parts.append(bytes(w | (x << 2) | (y << 4) | (z << 6) for w, x, y, z in zip(a, b, c, e)))
    return b"".join(hm_parts), b"".join(qs_parts)


def source_planes(data: bytes, nb: int) -> tuple[bytes, bytes]:
    hm = b"".join(data[i * BLOCK_BYTES: i * BLOCK_BYTES + 32] for i in range(nb))
    qs = b"".join(data[i * BLOCK_BYTES + 32: i * BLOCK_BYTES + 96] for i in range(nb))
    return hm, qs


# ---------------------------------------------------------------- checks

def block_d_stats(data: bytes) -> dict:
    nb = len(data) // BLOCK_BYTES
    zero = nonfinite = 0
    mags = []
    for i in range(nb):
        h = struct.unpack_from("<H", data, i * BLOCK_BYTES + 108)[0]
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
    hist_b = Counter(codes)
    hist = {to_signed(k): v for k, v in hist_b.items()}
    n = len(codes)
    mode, mode_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
    rows = n // ne0
    const = sum(1 for r in range(rows) if codes[r * ne0:(r + 1) * ne0].count(codes[r * ne0]) == ne0)
    return {"histogram": [hist.get(v, 0) for v in range(-4, 4)], "distinct": len(hist),
            "min": min(hist), "max": max(hist), "mode": mode, "mode_share": round(mode_n / n, 6),
            "neg4_share": round(hist.get(-4, 0) / n, 6), "h0_bits": round(h0, 6), "const_rows": const}


def check_stats(name: str, st: dict, dst: dict, rows: int = NE1) -> list[str]:
    errs = []
    if st["distinct"] != 8 or st["min"] != -4 or st["max"] != 3:
        errs.append(f"{name}: {st['distinct']} distinct codes, range {st['min']}..{st['max']}")
    if st["mode_share"] > MAX_MODE_SHARE:
        errs.append(f"{name}: mode {st['mode']} share {st['mode_share']}")
    if not (MIN_NEG4_SHARE <= st["neg4_share"] <= MAX_NEG4_SHARE):
        errs.append(f"{name}: code -4 share {st['neg4_share']} outside [{MIN_NEG4_SHARE}, {MAX_NEG4_SHARE}]")
    if not (MIN_H0 <= st["h0_bits"] <= MAX_H0):
        errs.append(f"{name}: H0 {st['h0_bits']} outside [{MIN_H0}, {MAX_H0}]")
    if st["const_rows"] > MAX_CONST_ROWS_FRAC * rows:
        errs.append(f"{name}: {st['const_rows']} constant rows")
    if dst["d_nonfinite"] or dst["d_zero"] > MAX_ZERO_D_FRAC * dst["blocks"]:
        errs.append(f"{name}: d non-finite {dst['d_nonfinite']} zero {dst['d_zero']}")
    if not (1e-8 < dst["d_abs_median"] < 1e-1):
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
    print(f"ok {a.name} H0={st['h0_bits']} mode={st['mode']}@{st['mode_share']} neg4={st['neg4_share']} "
          f"median|d|={st['d_abs_median']:.3g} d_zero={st['d_zero']}")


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
    agg = [0] * 8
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
        for v in range(8):
            agg[v] += st["histogram"][v]
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
            "shape": [NE1, NE0], "axes": AXES, "layer": p["layer"],
            "source_field": p["name"], "source_file": GGUF_NAME,
            "source_byte_range": [p["start"], p["end"]], "source_sha256": src_sha,
            "revision": REVISION, "sha256": sha256_bytes(codes),
            "minimum": st["min"], "maximum": st["max"], "mode": st["mode"],
            "mode_share": st["mode_share"], "neg4_share": st["neg4_share"], "h0_bits": st["h0_bits"],
        })
        stats["tensors"].append({"name": p["name"], **st, **dst})
        print(f"wrote {rel} H0={st['h0_bits']} mode={st['mode']}@{st['mode_share']} "
              f"hist[-4..3]={st['histogram']}")
    if len(rows) != EXPECTED_SAMPLES:
        die(f"built {len(rows)} samples, expected {EXPECTED_SAMPLES}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    total = sum(agg)
    stats["total_samples"] = len(rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["histogram_codes_-4_to_3"] = agg
    stats["h0_bits"] = round(-sum(n / total * math.log2(n / total) for n in agg if n), 6)
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes, aggregate H0 {stats['h0_bits']}, "
          f"hist[-4..3]={agg}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # independent re-derivation of the tensor set straight from the raw header
    raw = (d / "header.bin").read_bytes()
    if len(raw) != HEADER_BYTES or sha256_bytes(raw) != HEADER_SHA256:
        die("header.bin differs from the pinned header")
    g = parse_gguf(raw)
    if g["kv"].get("general.file_type") != FILE_TYPE_MOSTLY_Q3_K_M or g["kv"].get("general.architecture") != ARCH:
        die("general.file_type / architecture")
    tinfo = {t["name"]: t for t in g["tensors"]}
    expected = {}
    for layer in range(NUM_LAYERS):
        name = f"blk.{layer}.attn_q.weight"
        t = tinfo[name]
        if t["type"] != GGML_TYPE_Q3_K or t["dims"] != [NE0, NE1]:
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
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "int"), ("bit_width", 8),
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
        # (1) inverse direction: re-pack the stored codes into hmask/qs planes, compare with the source
        try:
            hm, qs = repack_from_codes(out, N_BLOCKS)
        except ValueError as e:
            die(f"{rel}: {e}")
        shm, sqs = source_planes(src, N_BLOCKS)
        if hm != shm or qs != sqs:
            die(f"{rel}: re-packed hmask/qs planes differ from the source tensor")
        # (2) literal llama.cpp dequantize_row_q3_K indexing on every 97th block
        for i in range(0, N_BLOCKS, 97):
            if unpack_block_reference(src[i * BLOCK_BYTES:(i + 1) * BLOCK_BYTES]) != out[i * QK_K:(i + 1) * QK_K]:
                die(f"{rel}: block {i} differs from the reference decode")
        sha = sha256_bytes(out)
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        hist = {to_signed(k): v for k, v in Counter(out).items()}
        n = len(out)
        mode, mode_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
        h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
        if min(hist) != r["minimum"] or max(hist) != r["maximum"] or mode != r["mode"] \
                or abs(mode_n / n - r["mode_share"]) > 1e-5 or abs(h0 - r["h0_bits"]) > 1e-5 \
                or abs(hist.get(-4, 0) / n - r["neg4_share"]) > 1e-5:
            die(f"{rel}: recomputed stats differ from index")
        const = sum(1 for k in range(NE1) if len(set(out[k * NE0:(k + 1) * NE0])) == 1)
        st = {"distinct": len(hist), "min": min(hist), "max": max(hist), "mode": mode,
              "mode_share": mode_n / n, "neg4_share": hist.get(-4, 0) / n, "h0_bits": h0, "const_rows": const}
        errs = check_stats(rel, st, block_d_stats(src))
        if errs:
            die("; ".join(errs))
        agg.update(hist)
        count += 1
        total += n
        print(f"ok {rel} H0={h0:.4f} mode={mode}@{mode_n / n:.4f} neg4={hist.get(-4, 0) / n:.4f}")
    if total != EXPECTED_TOTAL_BYTES:
        die(f"total bytes {total} != {EXPECTED_TOTAL_BYTES}")
    man = tomllib.loads(Path(a.manifest).read_text())
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != {SERIES_ID}:
        die(f"manifest series set {sorted(mseries)} != [{SERIES_ID}]")
    s = mseries[SERIES_ID]
    if s["sample_count"] != count or s["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {count}/{total}")
    if (s["numeric_kind"], s["bit_width"]) != ("int", 8):
        die("manifest numeric_kind/bit_width")
    print(f"verify ok: {count} samples, {total} bytes, aggregate hist[-4..3] {[agg[v] for v in range(-4, 4)]}")


def _gguf_kv(k: str, t: int, v) -> bytes:
    kb = k.encode()
    out = struct.pack("<Q", len(kb)) + kb + struct.pack("<I", t)
    if t == 8:
        vb = v.encode()
        return out + struct.pack("<Q", len(vb)) + vb
    if t == 9:
        return out + struct.pack("<IQ", 8, len(v)) + b"".join(struct.pack("<Q", len(s)) + s.encode() for s in v)
    return out + struct.pack("<" + _SCALAR[t], v)


def _synthetic_gguf(ne: tuple[int, int], layers: int, alignment: int | None,
                    q_type: int = GGML_TYPE_Q3_K) -> tuple[bytes, int, list[int]]:
    kvs = [("general.architecture", 8, ARCH), ("general.file_type", 4, FILE_TYPE_MOSTLY_Q3_K_M),
           (f"{ARCH}.block_count", 4, layers), (f"{ARCH}.embedding_length", 4, ne[0]),
           ("tokenizer.ggml.tokens", 9, ["a", "bb", "ccc"]), ("general.quantization_version", 4, 2)]
    if alignment:
        kvs.append(("general.alignment", 4, alignment))
    al = alignment or 32
    tensors = []
    pos = 0
    for layer in range(layers):
        for nm, dims, ty in ((f"blk.{layer}.attn_q.bias", [ne[0]], GGML_TYPE_F32),
                             (f"blk.{layer}.attn_q.weight", [ne[0], ne[1]], q_type),
                             (f"blk.{layer}.attn_v.weight", [ne[0], 4], GGML_TYPE_Q5_K)):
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
    return hdr, ds + pos, [ds + t[3] for t in tensors if t[0].endswith("attn_q.weight")]


def cmd_selftest(a) -> None:
    import random
    rng = random.Random(11)
    # header parsing, with and without general.alignment; wrong tensor type rejected
    for al in (None, 64):
        hdr, fsize, starts = _synthetic_gguf((512, 8), 3, al)
        plan = make_plan(hdr, fsize, 3, (512, 8))
        if [p["start"] for p in plan] != starts or any(p["length"] != 512 * 8 // 256 * 110 for p in plan):
            die(f"selftest: plan offsets (alignment {al})")
        try:
            make_plan(hdr, fsize + 1, 3, (512, 8))
            die("selftest: wrong file size accepted")
        except ValueError:
            pass
    hdr, fsize, _ = _synthetic_gguf((512, 8), 2, None, GGML_TYPE_Q4_K)
    try:
        make_plan(hdr, fsize, 2, (512, 8))
        die("selftest: non-Q3_K attn_q accepted")
    except ValueError:
        pass
    # Q3_K blocks from a reference packer, decoded with the literal dequantize_row_q3_K port
    nb = 300
    blocks, codes_all = [], []
    for i in range(nb):
        codes = [rng.randrange(-4, 4) for _ in range(QK_K)]
        if i == 0:
            codes = [(k % 8) - 4 for k in range(QK_K)]
        scales6 = [rng.randrange(64) for _ in range(16)]
        d_bits = struct.unpack("<H", struct.pack("<e", rng.choice([1, -1]) * rng.uniform(1e-5, 1e-3)))[0]
        blk = pack_block_reference(codes, scales6, d_bits)
        if len(blk) != BLOCK_BYTES:
            die("selftest: block size")
        lc, deq = dequant_block_literal(blk)
        if lc != codes:
            die(f"selftest: literal decode block {i}")
        if _q3k_scales_literal(blk[96:108]) != scales6:
            die(f"selftest: 6-bit scale unpack block {i}")
        dv = _f16(d_bits)
        if any(deq[k] != dv * (scales6[k // 16] - 32) * codes[k] for k in range(QK_K)):
            die("selftest: dequant")
        blocks.append(blk)
        codes_all.extend(codes)
    data = b"".join(blocks)
    fast = unpack_codes(data)
    if fast != bytes(c & 0xFF for c in codes_all):
        die("selftest: fast unpack differs from known codes")
    hm, qs = repack_from_codes(fast, nb)
    if (hm, qs) != source_planes(data, nb):
        die("selftest: repack differs from source planes")
    # hand-checked blocks: all codes 3 (L=7) -> hmask 0xFF, qs 0xFF; all -4 (L=0) -> zeros;
    # all codes -1 (L=3) -> hmask 0x00, qs 0xFF
    for c, hmb, qsb in ((3, 0xFF, 0xFF), (-4, 0x00, 0x00), (-1, 0x00, 0xFF), (0, 0xFF, 0x00)):
        blk = pack_block_reference([c] * QK_K, [33] * 16, 0x3C00)
        if blk[:32] != bytes([hmb]) * 32 or blk[32:96] != bytes([qsb]) * 64 \
                or dequant_block_literal(blk)[1][0] != float(c):
            die(f"selftest: hand-checked block code {c}")
    # the hmask bit of the second half: only element 128 + 32*j + l uses bit 4 + j of hmask[l]
    codes = [-4] * QK_K
    codes[128 + 5] = 0                    # L=4: hmask[5] bit 4 only
    blk = pack_block_reference(codes, [32] * 16, 0x3C00)
    if blk[5] != 0x10 or any(blk[k] for k in range(32) if k != 5) or any(blk[32:96]):
        die("selftest: second-half hmask bit placement")
    if list(unpack_codes(blk)) != [c & 0xFF for c in codes]:
        die("selftest: second-half hmask decode")
    # positional check: element k of block 0 carries (k % 8) - 4
    if [to_signed(b) for b in fast[:QK_K]] != [(k % 8) - 4 for k in range(QK_K)]:
        die("selftest: element order")
    # degenerate input rejected; out-of-range stored code rejected by the re-packer
    okd = {"blocks": 1, "d_zero": 0, "d_nonfinite": 0, "d_abs_median": 1e-4}
    if not check_stats("const", code_stats(bytes([0]) * (NE0 * 4), NE0), okd, 4):
        die("selftest: constant codes accepted")
    if not check_stats("nan", code_stats(bytes(L_TO_BYTE[:8]) * (NE0 // 2), NE0),
                       {"blocks": 10, "d_zero": 0, "d_nonfinite": 1, "d_abs_median": 1e-4}, 4):
        die("selftest: non-finite d accepted")
    if not check_stats("no-neg4", code_stats(bytes(L_TO_BYTE[1:8]) * NE0, NE0), okd, 7):
        die("selftest: missing code -4 accepted")
    try:
        repack_from_codes(bytes([4]) * QK_K, 1)
        die("selftest: code 4 accepted by re-packer")
    except ValueError:
        pass
    print("selftest ok: GGUF header parse (alignment default/64, type assert), Q3_K literal port, "
          "pack/unpack/repack/dequant/scales, hmask second-half bits, checks")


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
