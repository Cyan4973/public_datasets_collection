#!/usr/bin/env python3
"""Q4_K sub-block scale and min codes of bartowski/Mistral-Nemo-Instruct-2407-GGUF Q4_K_M (pure stdlib).

Subcommands
  selftest                      synthetic GGUF header + reference-packed Q4_K blocks
  plan     --download-dir D     parse the pinned GGUF header, print the 40 attn_q byte ranges
  check    --download-dir D --name N --file F    semantic check of one fetched tensor slice
  validate --download-dir D     whole-set check, writes downloaded_tensors.tsv (sha256 per slice)
  build    --download-dir D --data-root R --stats S
  verify   --download-dir D --data-root R --manifest M

Q4_K block (llama.cpp ggml-common.h block_q4_K, QK_K = 256, 144 bytes):
  d        f16 super-block scale of the scales      (bytes 0..1)
  dmin     f16 super-block scale of the mins        (bytes 2..3)
  scales   12 bytes: eight 6-bit scale codes + eight 6-bit min codes, packed (bytes 4..15)
  qs       128 bytes: 256 4-bit weight codes       (bytes 16..143)
get_scale_min_k4(j, q) (ggml-quants.c), j = sub-block 0..7 of 32 weights:
  j < 4:  sc = q[j] & 63;                           m = q[j + 4] & 63
  j >= 4: sc = (q[j + 4] & 0xF) | ((q[j - 4] >> 6) << 4)
          m  = (q[j + 4] >>  4) | ((q[j]     >> 6) << 4)
dequantize_row_q4_K: w = d * sc * q4 - dmin * m.
This recipe emits the sc codes (series 1) and the m codes (series 2), one uint8 per
sub-block, in super-block x sub-block order as stored (8 values per 144-byte block;
row-major [ne1 = 4096 rows, 20 super-blocks x 8 sub-blocks = 160 per row]).
d, dmin and the 4-bit qs codes are not emitted.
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

DATASET_ID = "hf_bartowski_mistral_nemo_2407_gguf_q4k_attn_q_superblock_scale_min_codes_u8"
SERIES = {
    "scale": "mistral_nemo_2407_q4k_attn_q_subblock_scale_codes_u8",
    "min": "mistral_nemo_2407_q4k_attn_q_subblock_min_codes_u8",
}
REVISION = "a2dd64a0a76ea1bdb2bb6ab6fa5496b003c7c908"
GGUF_NAME = "Mistral-Nemo-Instruct-2407-Q4_K_M.gguf"
FILE_SIZE = 7477208192
FILE_SHA256 = "7c1a10d202d8788dbe5628dc962254d10654c853cae6aaeca0618f05490d4a46"
HEADER_BYTES = 7885952  # bytes 0..7885951: 44 KV + 363 tensor infos (end 7885921) + padding to 32
HEADER_SHA256 = "c324172840fb89213d1c5946c79de715ca2c65f343f6007400682a0187b6c693"

NUM_LAYERS = 40
NE0, NE1 = 5120, 4096
QK_K = 256
SUB = 8                                         # sub-blocks of 32 weights per super-block
BLOCK_BYTES = 144
GGML_TYPE_F32 = 0
GGML_TYPE_F16 = 1
GGML_TYPE_Q4_K = 12
GGML_TYPE_Q6_K = 14
FILE_TYPE_MOSTLY_Q4_K_M = 15
ARCH = "llama"
N_ELEM = NE0 * NE1
N_BLOCKS = N_ELEM // QK_K                       # 81,920
TENSOR_BYTES = N_BLOCKS * BLOCK_BYTES           # 11,796,480
SAMPLE_BYTES = N_BLOCKS * SUB                   # 655,360 per series per layer
ROW_LEN = NE0 // QK_K * SUB                     # 160 codes per output row
EXPECTED_SAMPLES = NUM_LAYERS                   # per series
AXES = ["output_row_ne1", "subblock_along_input_ne0"]

# Anti-degeneracy bounds for one complete tensor, per series (loose: they reject broken
# or collapsed decodes, not layer variation).
MIN_DISTINCT = 24
MAX_MODE_SHARE = 0.50
MIN_H0, MAX_H0 = 2.5, 5.99
MIN_TOP_SHARE = 0.005          # share of code 63 (the super-block maximum anchor), scales
MAX_TOP_SHARE = 0.60
MIN_BLOCK_MAX63_SCALE = 0.50   # fraction of super-blocks whose largest scale code is 63
MAX_CONST_ROWS_FRAC = 0.01
MAX_ZERO_D_FRAC = 0.001

TYPE_BLOCK = {GGML_TYPE_F32: (1, 4), GGML_TYPE_F16: (1, 2), 10: (QK_K, 84), 11: (QK_K, 110),
              GGML_TYPE_Q4_K: (QK_K, 144), 13: (QK_K, 176), GGML_TYPE_Q6_K: (QK_K, 210)}

LO6 = bytes(v & 63 for v in range(256))
LO4 = bytes(v & 0xF for v in range(256))
HI4 = bytes(v >> 4 for v in range(256))
TOP2_TO_54 = bytes(((v >> 6) << 4) for v in range(256))     # bits 7..6 -> bits 5..4
BIT54_TO_76 = bytes((((v >> 4) & 3) << 6) for v in range(256))  # bits 5..4 -> bits 7..6
LO4_TO_HI = bytes(((v & 0xF) << 4) for v in range(256))


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def tensor_file(d: Path, name: str) -> Path:
    return d / "tensors" / f"{name}.bin"


def sample_rel(kind: str, layer: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES[kind]}/blk_{layer:02d}_attn_q_q4k_{kind}_codes.bin"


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
    if kv.get("general.architecture") != ARCH or kv.get("general.file_type") != FILE_TYPE_MOSTLY_Q4_K_M:
        raise ValueError(f"unexpected arch/file_type {kv.get('general.architecture')}/{kv.get('general.file_type')}")
    if kv.get(f"{ARCH}.block_count") != num_layers or kv.get(f"{ARCH}.embedding_length") != ne[0]:
        raise ValueError("unexpected block_count/embedding_length")
    if kv.get("general.quantization_version") != 2:
        raise ValueError("unexpected quantization_version")
    if kv.get("general.license") != "apache-2.0":
        raise ValueError(f"GGUF general.license {kv.get('general.license')!r} != apache-2.0")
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
        # the type is asserted from the parsed header, never assumed from the Q4_K_M mix
        if t["type"] != GGML_TYPE_Q4_K or t["dims"] != [ne[0], ne[1]]:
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


def get_scale_min_k4(j: int, q: bytes) -> tuple[int, int]:
    """Literal port of ggml get_scale_min_k4."""
    if j < 4:
        d = q[j] & 63
        m = q[j + 4] & 63
    else:
        d = (q[j + 4] & 0xF) | ((q[j - 4] >> 6) << 4)
        m = (q[j + 4] >> 4) | ((q[j - 0] >> 6) << 4)
    return d, m


def unpack_block_reference(blk: bytes) -> tuple[list[int], list[int]]:
    q = blk[4:16]
    sc, mn = [], []
    for j in range(SUB):
        a, b = get_scale_min_k4(j, q)
        sc.append(a)
        mn.append(b)
    return sc, mn


def _or_bytes(a: bytes, b: bytes) -> bytes:
    n = len(a)
    return (int.from_bytes(a, "little") | int.from_bytes(b, "little")).to_bytes(n, "little")


def unpack_scale_min(data: bytes) -> tuple[bytes, bytes]:
    """Fast path: one strided byte column per packed scale byte, combined with translate
    tables and big-int ORs (the OR-ed bit fields are disjoint, so it acts per byte)."""
    nb = len(data) // BLOCK_BYTES
    if nb * BLOCK_BYTES != len(data):
        raise ValueError("data length not a multiple of 144")
    q = [data[4 + k::BLOCK_BYTES] for k in range(12)]
    sc_cols, mn_cols = [], []
    for j in range(SUB):
        if j < 4:
            sc_cols.append(q[j].translate(LO6))
            mn_cols.append(q[j + 4].translate(LO6))
        else:
            sc_cols.append(_or_bytes(q[j + 4].translate(LO4), q[j - 4].translate(TOP2_TO_54)))
            mn_cols.append(_or_bytes(q[j + 4].translate(HI4), q[j].translate(TOP2_TO_54)))
    sc = bytearray(nb * SUB)
    mn = bytearray(nb * SUB)
    for j in range(SUB):
        sc[j::SUB] = sc_cols[j]
        mn[j::SUB] = mn_cols[j]
    return bytes(sc), bytes(mn)


def repack_scales(sc: bytes, mn: bytes) -> list[bytes]:
    """Inverse direction (used by verify): codes -> the 12 packed scale byte columns."""
    if len(sc) != len(mn) or len(sc) % SUB:
        raise ValueError("code stream lengths")
    if max(sc, default=0) > 63 or max(mn, default=0) > 63:
        raise ValueError("stored code above 63")
    s = [sc[j::SUB] for j in range(SUB)]
    m = [mn[j::SUB] for j in range(SUB)]
    cols = [b""] * 12
    for j in range(4):
        cols[j] = _or_bytes(s[j], s[j + 4].translate(BIT54_TO_76))
        cols[j + 4] = _or_bytes(m[j], m[j + 4].translate(BIT54_TO_76))
        cols[j + 8] = _or_bytes(s[j + 4].translate(LO4), m[j + 4].translate(LO4_TO_HI))
    return cols


def source_scale_cols(data: bytes) -> list[bytes]:
    return [data[4 + k::BLOCK_BYTES] for k in range(12)]


def pack_block_reference(qs4: list[int], ls: list[int], lm: list[int], d_bits: int, dmin_bits: int) -> bytes:
    """Reference packer (llama.cpp quantize_row_q4_K_ref layout) for synthetic tests."""
    scales = bytearray(12)
    for j in range(SUB):
        if j < 4:
            scales[j] = ls[j]
            scales[j + 4] = lm[j]
        else:
            scales[j + 4] = (ls[j] & 0xF) | ((lm[j] & 0xF) << 4)
            scales[j - 4] |= ((ls[j] >> 4) << 6)
            scales[j - 0] |= ((lm[j] >> 4) << 6)
    qs = bytearray(128)
    for j in range(0, QK_K, 64):
        for l in range(32):
            qs[j // 2 + l] = qs4[j + l] | (qs4[j + l + 32] << 4)
    return struct.pack("<HH", d_bits, dmin_bits) + bytes(scales) + bytes(qs)


def dequant_block_literal(blk: bytes) -> list[float]:
    """Literal transcription of llama.cpp dequantize_row_q4_K for one block."""
    d = _f16(struct.unpack_from("<H", blk, 0)[0])
    mn = _f16(struct.unpack_from("<H", blk, 2)[0])
    scales = blk[4:16]
    q = 16
    ys: list[float] = []
    is_ = 0
    for _j in range(0, QK_K, 64):
        sc, m = get_scale_min_k4(is_ + 0, scales)
        d1, m1 = d * sc, mn * m
        sc, m = get_scale_min_k4(is_ + 1, scales)
        d2, m2 = d * sc, mn * m
        for l in range(32):
            ys.append(d1 * (blk[q + l] & 0xF) - m1)
        for l in range(32):
            ys.append(d2 * (blk[q + l] >> 4) - m2)
        q += 32
        is_ += 2
    return ys


# ---------------------------------------------------------------- checks

def block_d_stats(data: bytes) -> dict:
    nb = len(data) // BLOCK_BYTES
    out = {"blocks": nb}
    for nm, off in (("d", 0), ("dmin", 2)):
        zero = nonfinite = 0
        mags = []
        for i in range(nb):
            h = struct.unpack_from("<H", data, i * BLOCK_BYTES + off)[0]
            if (h & 0x7C00) == 0x7C00:
                nonfinite += 1
                continue
            v = abs(_f16(h))
            if v == 0.0:
                zero += 1
            elif i % 64 == 0:
                mags.append(v)
        mags.sort()
        out[f"{nm}_zero"] = zero
        out[f"{nm}_nonfinite"] = nonfinite
        out[f"{nm}_abs_median"] = mags[len(mags) // 2] if mags else 0.0
    return out


def code_stats(codes: bytes, row_len: int = ROW_LEN) -> dict:
    hist = Counter(codes)
    n = len(codes)
    mode, mode_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
    rows = n // row_len
    const = sum(1 for r in range(rows) if codes[r * row_len:(r + 1) * row_len].count(codes[r * row_len]) == row_len)
    nb = n // SUB
    bmax63 = sum(1 for i in range(nb) if max(codes[i * SUB:(i + 1) * SUB]) == 63)
    return {"distinct": len(hist), "min": min(hist), "max": max(hist), "mode": mode,
            "mode_share": round(mode_n / n, 6), "top63_share": round(hist.get(63, 0) / n, 6),
            "h0_bits": round(h0, 6), "const_rows": const,
            "block_max63_frac": round(bmax63 / nb, 6) if nb else 0.0,
            "mean": round(sum(k * v for k, v in hist.items()) / n, 6)}


def check_stats(name: str, kind: str, st: dict, rows: int = NE1) -> list[str]:
    errs = []
    if st["max"] > 63:
        errs.append(f"{name}/{kind}: code {st['max']} > 63")
    if st["distinct"] < MIN_DISTINCT:
        errs.append(f"{name}/{kind}: only {st['distinct']} distinct codes")
    if st["mode_share"] > MAX_MODE_SHARE:
        errs.append(f"{name}/{kind}: mode {st['mode']} share {st['mode_share']}")
    if not (MIN_H0 <= st["h0_bits"] <= MAX_H0):
        errs.append(f"{name}/{kind}: H0 {st['h0_bits']} outside [{MIN_H0}, {MAX_H0}]")
    if st["const_rows"] > MAX_CONST_ROWS_FRAC * rows:
        errs.append(f"{name}/{kind}: {st['const_rows']} constant rows")
    if kind == "scale":
        if not (MIN_TOP_SHARE <= st["top63_share"] <= MAX_TOP_SHARE):
            errs.append(f"{name}/scale: code-63 share {st['top63_share']} outside [{MIN_TOP_SHARE}, {MAX_TOP_SHARE}]")
        if st["block_max63_frac"] < MIN_BLOCK_MAX63_SCALE:
            errs.append(f"{name}/scale: only {st['block_max63_frac']} of super-blocks reach scale code 63")
    return errs


def check_d(name: str, dst: dict) -> list[str]:
    errs = []
    if dst["d_nonfinite"] or dst["dmin_nonfinite"]:
        errs.append(f"{name}: non-finite d/dmin {dst['d_nonfinite']}/{dst['dmin_nonfinite']}")
    if dst["d_zero"] > MAX_ZERO_D_FRAC * dst["blocks"]:
        errs.append(f"{name}: {dst['d_zero']} zero d")
    if not (1e-8 < dst["d_abs_median"] < 1e-1):
        errs.append(f"{name}: implausible median |d| {dst['d_abs_median']}")
    return errs


def check_slice(name: str, data: bytes) -> tuple[list[str], dict]:
    if len(data) != TENSOR_BYTES:
        return [f"{name}: {len(data)} bytes != {TENSOR_BYTES}"], {}
    sc, mn = unpack_scale_min(data)
    sst, mst = code_stats(sc), code_stats(mn)
    dst = block_d_stats(data)
    errs = check_stats(name, "scale", sst) + check_stats(name, "min", mst) + check_d(name, dst)
    return errs, {"scale": sst, "min": mst, **dst}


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
    print(f"ok {a.name} scale H0={st['scale']['h0_bits']} mode={st['scale']['mode']} 63={st['scale']['top63_share']} "
          f"| min H0={st['min']['h0_bits']} mode={st['min']['mode']} | median|d|={st['d_abs_median']:.3g}")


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
    root = data_root / "samples" / DATASET_ID
    for kind in SERIES:
        sd = root / SERIES[kind]
        sd.mkdir(parents=True, exist_ok=True)
        for old in sd.glob("*"):
            old.unlink()
    for stray in root.glob("*"):
        if stray.name not in SERIES.values():
            die(f"unexpected entry {stray} in samples dir")
    rows = []
    stats = {"dataset_id": DATASET_ID, "revision": REVISION, "source_file": GGUF_NAME, "tensors": []}
    agg = {k: Counter() for k in SERIES}
    for p in plan:
        data = tensor_file(d, p["name"]).read_bytes()
        src_sha = sha256_bytes(data)
        if recorded.get(p["name"]) != src_sha:
            die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
        errs, st = check_slice(p["name"], data)
        if errs:
            die("; ".join(errs))
        streams = dict(zip(("scale", "min"), unpack_scale_min(data)))
        for kind in ("scale", "min"):
            codes = streams[kind]
            rel = sample_rel(kind, p["layer"])
            out = data_root / rel
            tmp = out.with_suffix(".tmp")
            tmp.write_bytes(codes)
            os.replace(tmp, out)
            agg[kind].update(codes)
            s = st[kind]
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES[kind], "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
                "shape": [NE1, ROW_LEN], "axes": AXES, "layer": p["layer"],
                "source_field": f"{p['name']} Q4_K scales[12] unpacked {kind} codes",
                "source_file": GGUF_NAME, "source_byte_range": [p["start"], p["end"]],
                "source_sha256": src_sha, "revision": REVISION, "sha256": sha256_bytes(codes),
                "minimum": s["min"], "maximum": s["max"], "mode": s["mode"], "mode_share": s["mode_share"],
                "top63_share": s["top63_share"], "h0_bits": s["h0_bits"],
            })
            print(f"wrote {rel} H0={s['h0_bits']} mode={s['mode']}@{s['mode_share']} 63={s['top63_share']} "
                  f"mean={s['mean']} range={s['min']}..{s['max']}")
        stats["tensors"].append({"name": p["name"], **st})
    if len(rows) != EXPECTED_SAMPLES * len(SERIES):
        die(f"built {len(rows)} samples, expected {EXPECTED_SAMPLES * len(SERIES)}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    stats["total_samples"] = len(rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    for kind in SERIES:
        c = agg[kind]
        n = sum(c.values())
        stats[f"{kind}_histogram_0_to_63"] = [c.get(v, 0) for v in range(64)]
        stats[f"{kind}_h0_bits"] = round(-sum(x / n * math.log2(x / n) for x in c.values()), 6)
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes, aggregate H0 scale "
          f"{stats['scale_h0_bits']} min {stats['min_h0_bits']}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # independent re-derivation of the tensor set straight from the raw header
    raw = (d / "header.bin").read_bytes()
    if len(raw) != HEADER_BYTES or sha256_bytes(raw) != HEADER_SHA256:
        die("header.bin differs from the pinned header")
    g = parse_gguf(raw)
    if g["kv"].get("general.file_type") != FILE_TYPE_MOSTLY_Q4_K_M or g["kv"].get("general.architecture") != ARCH:
        die("general.file_type / architecture")
    tinfo = {t["name"]: t for t in g["tensors"]}
    expected = {}
    for layer in range(NUM_LAYERS):
        name = f"blk.{layer}.attn_q.weight"
        t = tinfo[name]
        if t["type"] != GGML_TYPE_Q4_K or t["dims"] != [NE0, NE1]:
            die(f"{name}: type/dims")
        for kind in SERIES:
            expected[sample_rel(kind, layer)] = (kind, name, layer, g["data_start"] + t["offset"])
    recorded = _recorded(d)
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != len(expected) or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived tensor set")
    by_rel = {r["sample_path"]: r for r in rows}
    hashes = set()
    count = {k: 0 for k in SERIES}
    total = {k: 0 for k in SERIES}
    agg = {k: Counter() for k in SERIES}
    for layer in range(NUM_LAYERS):
        name = f"blk.{layer}.attn_q.weight"
        start = g["data_start"] + tinfo[name]["offset"]
        src = tensor_file(d, name).read_bytes()
        if len(src) != TENSOR_BYTES:
            die(f"{name}: source length")
        ssha = sha256_bytes(src)
        if ssha != recorded.get(name):
            die(f"{name}: source slice hash differs from downloaded_tensors.tsv")
        out = {}
        for kind in SERIES:
            rel = sample_rel(kind, layer)
            r = by_rel.get(rel)
            if r is None:
                die(f"{rel} missing from index")
            if r["series_id"] != SERIES[kind] or r["layer"] != layer \
                    or r["source_field"] != f"{name} Q4_K scales[12] unpacked {kind} codes" \
                    or r["source_byte_range"] != [start, start + TENSOR_BYTES - 1] \
                    or r["shape"] != [NE1, ROW_LEN] or r["source_sha256"] != ssha:
                die(f"{rel}: index metadata mismatch")
            for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                         ("endianness", "little"), ("element_size_bytes", 1),
                         ("sample_size_bytes", SAMPLE_BYTES), ("value_count", SAMPLE_BYTES)):
                if r.get(k) != v:
                    die(f"{rel}: {k}={r.get(k)!r}")
            b = (data_root / rel).read_bytes()
            if len(b) != SAMPLE_BYTES:
                die(f"{rel}: sample length")
            sha = sha256_bytes(b)
            if sha != r["sha256"] or sha in hashes:
                die(f"{rel}: hash mismatch or duplicate")
            hashes.add(sha)
            out[kind] = b
        # (1) inverse direction: re-pack both stored streams into the 12 packed scale bytes
        try:
            cols = repack_scales(out["scale"], out["min"])
        except ValueError as e:
            die(f"{name}: {e}")
        if cols != source_scale_cols(src):
            die(f"{name}: re-packed scales[12] differ from the source tensor")
        # (2) literal get_scale_min_k4 on every 97th block (and the last one)
        for i in list(range(0, N_BLOCKS, 97)) + [N_BLOCKS - 1]:
            sc, mn = unpack_block_reference(src[i * BLOCK_BYTES:(i + 1) * BLOCK_BYTES])
            if bytes(sc) != out["scale"][i * SUB:(i + 1) * SUB] or bytes(mn) != out["min"][i * SUB:(i + 1) * SUB]:
                die(f"{name}: block {i} differs from the literal get_scale_min_k4 decode")
        dst = block_d_stats(src)
        errs = check_d(name, dst)
        for kind in SERIES:
            b = out[kind]
            r = by_rel[sample_rel(kind, layer)]
            hist = Counter(b)
            n = len(b)
            mode, mode_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
            h0 = -sum(c / n * math.log2(c / n) for c in hist.values())
            if min(hist) != r["minimum"] or max(hist) != r["maximum"] or mode != r["mode"] \
                    or abs(mode_n / n - r["mode_share"]) > 1e-5 or abs(h0 - r["h0_bits"]) > 1e-5 \
                    or abs(hist.get(63, 0) / n - r["top63_share"]) > 1e-5:
                die(f"{name}/{kind}: recomputed stats differ from index")
            const = sum(1 for k in range(NE1) if len(set(b[k * ROW_LEN:(k + 1) * ROW_LEN])) == 1)
            bmax = sum(1 for i in range(N_BLOCKS) if max(b[i * SUB:(i + 1) * SUB]) == 63)
            st = {"distinct": len(hist), "min": min(hist), "max": max(hist), "mode": mode,
                  "mode_share": mode_n / n, "top63_share": hist.get(63, 0) / n, "h0_bits": h0,
                  "const_rows": const, "block_max63_frac": bmax / N_BLOCKS}
            errs += check_stats(name, kind, st)
            agg[kind].update(hist)
            count[kind] += 1
            total[kind] += n
            print(f"ok {name}/{kind} H0={h0:.4f} mode={mode}@{mode_n / n:.4f} 63={hist.get(63, 0) / n:.4f}")
        if errs:
            die("; ".join(errs))
    if out["scale"] == out["min"]:
        die("scale and min streams identical")
    man = tomllib.loads(Path(a.manifest).read_text())
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != set(SERIES.values()):
        die(f"manifest series set {sorted(mseries)} != {sorted(SERIES.values())}")
    for kind, sid in SERIES.items():
        s = mseries[sid]
        if s["sample_count"] != count[kind] or s["total_size_bytes"] != total[kind]:
            die(f"manifest {sid} sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                f"!= {count[kind]}/{total[kind]}")
        if (s["numeric_kind"], s["bit_width"]) != ("uint", 8):
            die(f"manifest {sid} numeric_kind/bit_width")
        if count[kind] != EXPECTED_SAMPLES or total[kind] != EXPECTED_SAMPLES * SAMPLE_BYTES:
            die(f"{sid}: {count[kind]} samples / {total[kind]} bytes")
    print(f"verify ok: {sum(count.values())} samples, {sum(total.values())} bytes; "
          f"scale mean {sum(k * v for k, v in agg['scale'].items()) / total['scale']:.3f}, "
          f"min mean {sum(k * v for k, v in agg['min'].items()) / total['min']:.3f}")


# ---------------------------------------------------------------- selftest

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
                    q_type: int = GGML_TYPE_Q4_K) -> tuple[bytes, int, list[int]]:
    kvs = [("general.architecture", 8, ARCH), ("general.file_type", 4, FILE_TYPE_MOSTLY_Q4_K_M),
           ("general.license", 8, "apache-2.0"),
           (f"{ARCH}.block_count", 4, layers), (f"{ARCH}.embedding_length", 4, ne[0]),
           ("tokenizer.ggml.tokens", 9, ["a", "bb", "ccc"]), ("general.quantization_version", 4, 2)]
    if alignment:
        kvs.append(("general.alignment", 4, alignment))
    al = alignment or 32
    tensors = []
    pos = 0
    for layer in range(layers):
        for nm, dims, ty in ((f"blk.{layer}.attn_norm.weight", [ne[0]], GGML_TYPE_F32),
                             (f"blk.{layer}.attn_q.weight", [ne[0], ne[1]], q_type),
                             (f"blk.{layer}.attn_v.weight", [ne[0], 4], GGML_TYPE_Q6_K)):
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
    rng = random.Random(12)
    # header parsing, with and without general.alignment; wrong tensor type rejected
    for al in (None, 64):
        hdr, fsize, starts = _synthetic_gguf((512, 8), 3, al)
        plan = make_plan(hdr, fsize, 3, (512, 8))
        if [p["start"] for p in plan] != starts or any(p["length"] != 512 * 8 // 256 * 144 for p in plan):
            die(f"selftest: plan offsets (alignment {al})")
        try:
            make_plan(hdr, fsize + 1, 3, (512, 8))
            die("selftest: wrong file size accepted")
        except ValueError:
            pass
    hdr, fsize, _ = _synthetic_gguf((512, 8), 2, None, GGML_TYPE_Q6_K)
    try:
        make_plan(hdr, fsize, 2, (512, 8))
        die("selftest: non-Q4_K attn_q accepted")
    except ValueError:
        pass
    # Q4_K blocks from the reference packer, decoded literally and by the fast path
    nb = 400
    blocks, sc_all, mn_all = [], [], []
    for i in range(nb):
        qs4 = [rng.randrange(16) for _ in range(QK_K)]
        ls = [rng.randrange(64) for _ in range(SUB)]
        lm = [rng.randrange(64) for _ in range(SUB)]
        if i == 0:
            ls, lm = [63, 0, 1, 62, 48, 15, 16, 47], [0, 63, 32, 31, 63, 0, 33, 17]
        if i == 1:
            ls, lm = [63] * SUB, [63] * SUB
        if i == 2:
            ls, lm = [0] * SUB, [0] * SUB
        d_bits = struct.unpack("<H", struct.pack("<e", rng.uniform(1e-5, 1e-3)))[0]
        m_bits = struct.unpack("<H", struct.pack("<e", rng.uniform(1e-5, 1e-3)))[0]
        blk = pack_block_reference(qs4, ls, lm, d_bits, m_bits)
        if len(blk) != BLOCK_BYTES:
            die("selftest: block size")
        sc, mn = unpack_block_reference(blk)
        if sc != ls or mn != lm:
            die(f"selftest: literal get_scale_min_k4 block {i}: {sc}/{mn} vs {ls}/{lm}")
        dv, mv = _f16(d_bits), _f16(m_bits)
        ys = dequant_block_literal(blk)
        if any(ys[k] != dv * ls[k // 32] * qs4[k] - mv * lm[k // 32] for k in range(QK_K)):
            die(f"selftest: dequant block {i}")
        blocks.append(blk)
        sc_all.extend(ls)
        mn_all.extend(lm)
    data = b"".join(blocks)
    fsc, fmn = unpack_scale_min(data)
    if fsc != bytes(sc_all) or fmn != bytes(mn_all):
        die("selftest: fast unpack differs from the known codes")
    if max(fsc) > 63 or max(fmn) > 63:
        die("selftest: code above 63")
    if repack_scales(fsc, fmn) != source_scale_cols(data):
        die("selftest: re-pack differs from the source scale bytes")
    # hand-checked packing: all 63 -> scales bytes all 0xFF; all zero -> zeros
    if blocks[1][4:16] != b"\xff" * 12 or blocks[2][4:16] != b"\x00" * 12:
        die("selftest: hand-checked scale bytes")
    # sub-block 5 scale 0x30 (bits 5..4 = 3) lives in the top two bits of q[1]; low nibble in q[9]
    blk = pack_block_reference([0] * QK_K, [0, 0, 0, 0, 0, 0x30 | 0x7, 0, 0], [0] * SUB, 0x3C00, 0x3C00)
    if blk[4 + 1] != 0xC0 or blk[4 + 9] != 0x07 or any(blk[4 + k] for k in range(12) if k not in (1, 9)):
        die("selftest: high-sub-block bit placement")
    # degenerate input rejected
    if not check_stats("const", "scale", code_stats(bytes([40]) * (ROW_LEN * 8)), 8):
        die("selftest: constant codes accepted")
    if not check_stats("hi", "min", {**code_stats(bytes(range(64)) * ROW_LEN), "max": 64}, 64):
        die("selftest: code 64 accepted")
    try:
        repack_scales(bytes([64]) * SUB, bytes(SUB))
        die("selftest: code 64 accepted by re-packer")
    except ValueError:
        pass
    bad = {"blocks": 10, "d_zero": 0, "d_nonfinite": 1, "dmin_zero": 0, "dmin_nonfinite": 0,
           "d_abs_median": 1e-4, "dmin_abs_median": 1e-4}
    if not check_d("nan", bad):
        die("selftest: non-finite d accepted")
    print("selftest ok: GGUF header parse (alignment default/64, type assert), get_scale_min_k4 literal "
          "port vs reference packer, fast unpack, re-pack, dequant, bit placement, checks")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("probe")
    p.add_argument("--file", required=True)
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
    {"selftest": cmd_selftest, "probe": cmd_probe, "plan": cmd_plan, "check": cmd_check,
     "validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


def cmd_probe(a) -> None:
    """Stats of a partial slice (whole blocks), used only for documenting the calibration."""
    data = Path(a.file).read_bytes()
    data = data[:len(data) // BLOCK_BYTES * BLOCK_BYTES]
    sc, mn = unpack_scale_min(data)
    print(json.dumps({"blocks": len(data) // BLOCK_BYTES, "scale": code_stats(sc), "min": code_stats(mn),
                      **block_d_stats(data)}))


if __name__ == "__main__":
    main()
