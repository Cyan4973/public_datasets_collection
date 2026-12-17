#!/usr/bin/env python3
"""DeepSeek-V3-0324 FP8 E4M3 shared-expert down_proj weight codes: shards, plan, check,
validate, build, verify, selftest.

Pure standard library. All network I/O is done by download.sh with curl; this script
only parses what curl fetched.

Subcommands
  shards    print "shard header_len" for the 58 pinned shards (consumed by download.sh)
  plan      parse index.json + the pinned safetensors headers and print one TSV line per
            selected tensor: key shard abs_start abs_end len
  check     semantic check of one downloaded tensor
  validate  check every downloaded tensor and write downloaded_tensors.tsv
  build     write the uint8 code samples (identity copy), index and ingest stats
  verify    independently re-derive and check the output
  selftest  synthetic safetensors file + E4M3 decode / degeneracy checks

FP8 E4M3 (OCP float8_e4m3fn) code layout: bit 7 = sign, bits 3-6 = biased exponent
(bias 7), bits 0-2 = mantissa; 0x7F / 0xFF = NaN, no infinities, max finite 448 (0x7E).
DeepSeek's reference dequantizer (deepseek-ai/DeepSeek-V3 @9b4e9788e4a3a731f7567338ed15d3ec549ce03b,
inference/kernel.py L83-85) computes y = float32(x) * s with one weight_scale_inv
value s per 128x128 block; the quantizer in the same file (L28) uses s = amax / 448.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "hf_deepseek_v3_0324_fp8_e4m3_shared_expert_down_proj_codes_u8"
SERIES_ID = "deepseek_v3_0324_shared_expert_down_proj_fp8_e4m3_codes_u8"
REVISION = "e9b33add76883f293d6bf61f6bd89b497e80e335"
INDEX_SHA256 = "a2c5d238ab1e8301a117336e9797e0d3551cb8f6dc9dc787318b23d8f54c9248"
INDEX_TENSORS = 91991
CONFIG_SHA256 = "79ddea672a62e95d3f0be27be434375538e1988975971cffcf87c96c1de84a65"
# layer -> (shard, header_len N, header sha256, shard size (Hub API), tensor data_offsets[0])
LAYERS = {
    3: ("model-00001-of-000163.safetensors", 34119, "1a61d5970d3deaa585bf8b95fbddf4f43f878ccbe88d25bd3cf40fded5b10a6b", 5234139343, 3824478592),
    4: ("model-00004-of-000163.safetensors", 73668, "916885fc941fdd912c0ba9c13afea1939c495ba7bdbdf9cf156f8eeb00529221", 4302349996, 1497703136),
    5: ("model-00007-of-000163.safetensors", 75097, "b57a87df607c98b99243a83c27f31c6a631392018c9e1fb7c241f2129b1c48df", 4306080097, 33067008),
    6: ("model-00009-of-000163.safetensors", 73862, "216978181bfdf1224024a2909fa5c3aa5b1c63279b6a36936c8d8b95ac72fc84", 4302350190, 2936700640),
    7: ("model-00013-of-000163.safetensors", 73172, "bdee355a9fa22084a95f312666fd53bf4290248339ff8c052daf7b3cfb28b6a2", 4302317244, 220193504),
    8: ("model-00015-of-000163.safetensors", 73890, "cc63de81865b8f2e53fd6d6be22f5f90203f913e32af2dcba08df69e9802506c", 4302350218, 3127588064),
    9: ("model-00018-of-000163.safetensors", 73698, "ed42360b83cdef6f315b1dbcf7688892ac23a1824fc58cd7816b061b378d3488", 4302350026, 1732641504),
    10: ("model-00021-of-000163.safetensors", 74085, "68c88d9ccaf6928866c5884e7ace6dac07440efc8a90fe1c0ff8079baf300ab2", 4302350413, 337694944),
    11: ("model-00023-of-000163.safetensors", 74480, "2273436d508d7c12fcd4e299c259d8bf9ff98d44551e700b3a5d791d09010a12", 4302350808, 3245057248),
    12: ("model-00026-of-000163.safetensors", 74292, "d97f1e135cef720e998066f6ac3a3415243b183383452addfc11a2539aad3811", 4302350620, 1850110688),
    13: ("model-00029-of-000163.safetensors", 74120, "90177a5a9904fe701eaca8704a0d7f94f0ffec6a4128b20fd2dab0057d5b6d9a", 4302350448, 455164128),
    14: ("model-00031-of-000163.safetensors", 74496, "229a4566412f831e5ac851a1b175e4a85f4025757995206447ce8cd5a3681bba", 4302350824, 3362526432),
    15: ("model-00035-of-000163.safetensors", 73745, "6e8bdc1af9a22f5a54b85766939d1742d62284d1fce1f5f2e147291500d14b8d", 4302317817, 220193504),
    16: ("model-00037-of-000163.safetensors", 74466, "66fbabb14d79601679901c46230ab87955174d48df69739364be00f43f1f8344", 4302350794, 3127588064),
    17: ("model-00040-of-000163.safetensors", 74274, "4321e342ba90a4390f33202557303a2b17565ee202d4f9292aa5e841d2d596e0", 4302350602, 1732641504),
    18: ("model-00043-of-000163.safetensors", 74104, "74c489e6c3b6f3698a3ac075839329b9843c3c7c328a76d802bc7e1132b5c4cd", 4302350432, 337694944),
    19: ("model-00045-of-000163.safetensors", 74480, "92d535456ee15d9bfad0e1b2786fe154e1022632fc930868eb17a55691acba64", 4302350808, 3245057248),
    20: ("model-00048-of-000163.safetensors", 74292, "b6281bfa07e495b643dbac676a7dd06b5ca16834efbf7bf250b60924648b2270", 4302350620, 1850110688),
    21: ("model-00051-of-000163.safetensors", 74120, "11c7017de93f6f6c0ce66c1f190dbf2a20e60c595179197c8e65eec0d2916125", 4302350448, 455164128),
    22: ("model-00053-of-000163.safetensors", 74496, "a683580f4a000b4f46e783696cc4138ac8f6896c2693ebed090979e774944038", 4302350824, 3362526432),
    23: ("model-00057-of-000163.safetensors", 73745, "6a584c77d48b96945e150a539a10236d3c1dde3456fdbe36a45c2bf964d54145", 4302317817, 220193504),
    24: ("model-00059-of-000163.safetensors", 74466, "bd81a191df768f39ccb9b52f6bf7e888cac4df13df848185229e31dab733c93e", 4302350794, 3127588064),
    25: ("model-00062-of-000163.safetensors", 74274, "ac0c9d31ab1aa8bb0d054440c396392f4b4533fd1f14f53ba9e81cea8d2cdd39", 4302350602, 1732641504),
    26: ("model-00065-of-000163.safetensors", 74104, "6b436b9fa51c81acc40ee901898d48a75bc54365bbf46ef217180bcad795453c", 4302350432, 337694944),
    27: ("model-00067-of-000163.safetensors", 74480, "792427bc497f393e90b1cf36bf814fc515016b6c2cfe2fc1741b827ce7eeeaf3", 4302350808, 3245057248),
    28: ("model-00070-of-000163.safetensors", 74292, "17138ca2e8e43289a27cd71af370543ade86079fbcbcb039319a778430fe22da", 4302350620, 1850110688),
    29: ("model-00073-of-000163.safetensors", 74120, "8002781d97f578c0260991c00d2367da71b622e1dd5fa1024a8318a004eaa507", 4302350448, 455164128),
    30: ("model-00075-of-000163.safetensors", 74496, "12cabcf4742a6e16d3adf0032f2ffb59e38b8fe460a0806b43d92b5c9ff5d54b", 4302350824, 3362526432),
    31: ("model-00079-of-000163.safetensors", 73745, "35ca35405913aeda360ad38015918d539ff2532de31393b5bfd286f2dc93380e", 4302317817, 220193504),
    32: ("model-00081-of-000163.safetensors", 74466, "c00cae57d031ef56b77333ba1b661457a4c5f8e75eea8b0dafe9cf170bf5efd4", 4302350794, 3127588064),
    33: ("model-00084-of-000163.safetensors", 74274, "c19b7bdcbffd00ae0acc3967575ed10b379b51fffe1939f64a57c4237d6668b7", 4302350602, 1732641504),
    34: ("model-00087-of-000163.safetensors", 74104, "b326f2d61502da4eb376600d84a31b251519e8fa738e118f0f63d86294084dbe", 4302350432, 337694944),
    35: ("model-00089-of-000163.safetensors", 74480, "fa09baa19b13176f97528db0396481c4558b4aaf79a24a438444f97fc95a735b", 4302350808, 3245057248),
    36: ("model-00092-of-000163.safetensors", 74292, "787c8a4a59a03ecd640bd4114b30a6fe794a897d5331f8a9aee7d4327d4440d4", 4302350620, 1850110688),
    37: ("model-00095-of-000163.safetensors", 74120, "983896ad88f18cc2b1d049485aefadd79de8ddcc54def186669357538cda1735", 4302350448, 455164128),
    38: ("model-00097-of-000163.safetensors", 74496, "a007714a6ae5713ea81fef960a0be407f5e84d54c93b7fc5cf1eeaeb270283fc", 4302350824, 3362526432),
    39: ("model-00101-of-000163.safetensors", 73745, "011da89afba7152ebf643f7f96d92997f365f4d0d01b939f8b2c6550b024016e", 4302317817, 220193504),
    40: ("model-00103-of-000163.safetensors", 74466, "22129bb0e8ec6597ac219cee84f53ecfa8d287e924bb440065ccf7bfeebfe850", 4302350794, 3127588064),
    41: ("model-00106-of-000163.safetensors", 74274, "ae8f76d2dae648a50c657d7591982cab60852b0a7013b1ff4b9f7005b44446be", 4302350602, 1732641504),
    42: ("model-00109-of-000163.safetensors", 74104, "8802ca2388f222e9b1971de05a03849cbd948be25bb40d689b13ad8863a40d87", 4302350432, 337694944),
    43: ("model-00111-of-000163.safetensors", 74480, "4d36c2dc17f1f21d29c7fd4e20efc18633998c124d6dcc027c2abe31b76f3502", 4302350808, 3245057248),
    44: ("model-00114-of-000163.safetensors", 74292, "f3bb3685e3ae28db50c2eb96b636d8f0386b175c05adc45e7c08787ed672878e", 4302350620, 1850110688),
    45: ("model-00117-of-000163.safetensors", 74120, "86f15001076103445ed458d1b4701a7e109d038da2d7f6cb3c0ccf056efd50f1", 4302350448, 455164128),
    46: ("model-00119-of-000163.safetensors", 74496, "d4ee8d1b8366f50d4db9bc666670f899734f2742438c9962936795ad3232d862", 4302350824, 3362526432),
    47: ("model-00123-of-000163.safetensors", 73745, "eac50fa1a7a73b7764098257025528b9cdfa61076e65587cc7f9cfcd2220693a", 4302317817, 220193504),
    48: ("model-00125-of-000163.safetensors", 74466, "f5caad556f37f2ba70b7f408f53ab800dedff54078b77a1e363fca2e967c888f", 4302350794, 3127588064),
    49: ("model-00128-of-000163.safetensors", 74274, "b78fff61c12f525763e1ef876740f6f7cc96092cec0c0ac4b13d5fc2407cf759", 4302350602, 1732641504),
    50: ("model-00131-of-000163.safetensors", 74104, "67882c21ba570a61c6718dd566d59bfc7ad33485f0aa5afdc30d936f815b1591", 4302350432, 337694944),
    51: ("model-00133-of-000163.safetensors", 74480, "b7a2cf07e8c3cf96b5a64b73b93f3d209894d4ce4ce88e5ff15a58bc43181e2f", 4302350808, 3245057248),
    52: ("model-00136-of-000163.safetensors", 74292, "82ffc1b2673ef30776c5001b600cb9fe008072c4e7de47e2e24311dda3cfda97", 4302350620, 1850110688),
    53: ("model-00139-of-000163.safetensors", 74120, "32ec516b0d8fe2928f33c3aed3d046e5b471f45591772cadfedf0c86cf04684c", 4302350448, 455164128),
    54: ("model-00142-of-000163.safetensors", 73745, "f8919b780d0313b629742ca7e45dca3e1bd7e1ffbdb9bfceba83d9dc689b7e79", 4302317817, 220193504),
    55: ("model-00144-of-000163.safetensors", 74466, "b9ebe1fb4e68ab6a1c3a4dbf07e0c80918dec0c7f63bccf49ea43a68df3a4d01", 4302350794, 3127588064),
    56: ("model-00147-of-000163.safetensors", 74274, "05600dbd82d0772e29db3cae6efebada81189fbee676ebe54290b8970fce0597", 4302350602, 1732641504),
    57: ("model-00150-of-000163.safetensors", 74104, "ba4d7dafb45ac5972c46196663d748c9d43d66a2fb9276d5cc38e9914dc3dc8c", 4302350432, 337694944),
    58: ("model-00152-of-000163.safetensors", 74480, "5ba9280d1bdfbecfb910805fb4eb3e94bf1c523aec6233db5fa1b67fe6493c15", 4302350808, 3245057248),
    59: ("model-00155-of-000163.safetensors", 74292, "f1d5b18bc25519bace6caafbf44e6727195b802ac88ed38cec8ec5994dda9a69", 4302350620, 1850110688),
    60: ("model-00158-of-000163.safetensors", 74120, "ce160a4737cb1e020ddd2e5224d5b554cdcc4580208d1ea4d93ef3ad8206ca9d", 4302350448, 455164128),
}
FIRST_MOE_LAYER = 3      # config.first_k_dense_replace
NUM_HIDDEN_LAYERS = 61   # config.num_hidden_layers; layer 61 is the MTP (nextn) module
ROWS = 7168              # hidden_size = down_proj output rows
COLS = 2048              # moe_intermediate_size = down_proj input features
BLOCK = 128              # quantization_config.weight_block_size
TENSOR_BYTES = ROWS * COLS   # 14,680,064 one-byte codes
NAME_FMT = "model.layers.{}.mlp.shared_experts.down_proj.weight"
NAME_RE = re.compile(r"^model\.layers\.(\d+)\.mlp\.shared_experts\.down_proj\.weight$")
DTYPE_SIZES = {"F8_E4M3": 1, "U8": 1, "I8": 1, "BF16": 2, "F16": 2, "F32": 4, "I32": 4,
               "F64": 8, "I64": 8}

# Plausibility thresholds. Probe (2 MiB windows at the start and end of layers 3, 31, 60):
# 254 distinct codes (all but the two NaNs), no NaN, modal share <= 0.024, positive share
# 0.4998-0.5002, sign-mirror L1 <= 0.0051, all 16 exponent fields, no constant rows, and
# every one of the 128x128 blocks in the windows has max magnitude code 0x7E (=448).
MAX_NAN_SHARE = 1e-6
MIN_DISTINCT = 200
MAX_MODAL_SHARE = 0.08
POS_SHARE_RANGE = (0.47, 0.53)
MAX_MIRROR_L1 = 0.05
MIN_EXPONENTS = 12
MAX_CONST_ROW_FRACTION = 0.01
MIN_BLOCKS_AT_448 = 0.95

# |code| with the NaN magnitude 0x7F mapped to 0, so NaN never counts as a block maximum.
MAG_TABLE = bytes((i & 0x7F) if (i & 0x7F) != 0x7F else 0 for i in range(256))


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


def key_of(layer: int) -> str:
    return f"layer_{layer:02d}"


def tensor_file(download_dir: Path, key: str) -> Path:
    return download_dir / "tensors" / f"{key}.f8e4m3"


def sample_rel(key: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{key}.bin"


def e4m3_value(code: int) -> float:
    """Reference OCP E4M3 (fn) decode, used only to document / self-test the layout."""
    s = -1.0 if code & 0x80 else 1.0
    e = (code >> 3) & 0x0F
    m = code & 0x07
    if e == 0x0F and m == 0x07:
        return math.nan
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


def load_config(download_dir: Path) -> dict:
    p = download_dir / "config.json"
    if sha256_file(p) != CONFIG_SHA256:
        die("config.json hash mismatch")
    cfg = json.loads(p.read_text())
    q = cfg.get("quantization_config", {})
    want = {"first_k_dense_replace": FIRST_MOE_LAYER, "num_hidden_layers": NUM_HIDDEN_LAYERS,
            "hidden_size": ROWS, "moe_intermediate_size": COLS, "n_shared_experts": 1,
            "moe_layer_freq": 1, "num_nextn_predict_layers": 1}
    for k, v in want.items():
        if cfg.get(k) != v:
            die(f"config {k}={cfg.get(k)!r}, expected {v!r}")
    if q.get("quant_method") != "fp8" or q.get("fmt") != "e4m3" or q.get("weight_block_size") != [BLOCK, BLOCK]:
        die(f"config quantization_config unexpected: {q}")
    return cfg


def load_plan(download_dir: Path) -> list[dict]:
    load_config(download_dir)
    idx_path = download_dir / "model.safetensors.index.json"
    if sha256_file(idx_path) != INDEX_SHA256:
        die("model.safetensors.index.json hash mismatch")
    wm = json.loads(idx_path.read_text())["weight_map"]
    if len(wm) != INDEX_TENSORS:
        die(f"index lists {len(wm)} tensors, expected {INDEX_TENSORS}")
    found = sorted(int(m.group(1)) for m in (NAME_RE.match(k) for k in wm) if m)
    # MoE layers are first_k_dense_replace .. num_hidden_layers-1; index 61 is the MTP module.
    moe = list(range(FIRST_MOE_LAYER, NUM_HIDDEN_LAYERS))
    if found != moe + [NUM_HIDDEN_LAYERS]:
        die(f"shared_experts.down_proj layers in index {found} != {moe} + MTP {NUM_HIDDEN_LAYERS}")
    if sorted(LAYERS) != moe:
        die("pinned layer table does not cover the MoE layers")
    plan = []
    for layer in moe:
        shard, n, sha, size, off0 = LAYERS[layer]
        name = NAME_FMT.format(layer)
        if wm[name] != shard or wm[name + "_scale_inv"] != shard:
            die(f"{name}: index maps it to {wm[name]}, pinned {shard}")
        raw_len = (download_dir / "headers" / f"{shard}.len").read_bytes()
        if len(raw_len) != 8 or struct.unpack("<Q", raw_len)[0] != n:
            die(f"{shard}: header length prefix mismatch")
        raw = (download_dir / "headers" / f"{shard}.header.json").read_bytes()
        if len(raw) != n or sha256_bytes(raw) != sha:
            die(f"{shard}: header bytes mismatch")
        try:
            h = parse_header(raw, size, n)
        except (ValueError, KeyError) as exc:
            die(f"{shard}: {exc}")
        in_header = {k for k in h if k != "__metadata__"}
        in_index = {k for k, v in wm.items() if v == shard}
        if in_header != in_index:
            die(f"{shard}: header/index tensor sets differ ({len(in_header)} vs {len(in_index)})")
        t = h[name]
        if t["dtype"] != "F8_E4M3" or t["shape"] != [ROWS, COLS]:
            die(f"{name}: dtype/shape {t['dtype']} {t['shape']} != F8_E4M3 [{ROWS},{COLS}]")
        o0, o1 = t["data_offsets"]
        if o1 - o0 != TENSOR_BYTES or o0 != off0:
            die(f"{name}: data_offsets {o0}..{o1} (pinned start {off0}, length {TENSOR_BYTES})")
        sc = h[name + "_scale_inv"]
        if sc["dtype"] != "F32" or sc["shape"] != [ROWS // BLOCK, COLS // BLOCK]:
            die(f"{name}_scale_inv: unexpected {sc['dtype']} {sc['shape']}")
        start = 8 + n + o0
        plan.append({"key": key_of(layer), "layer": layer, "tensor": name, "shard": shard,
                     "start": start, "end": start + TENSOR_BYTES - 1, "length": TENSOR_BYTES})
    return plan


# ---------------------------------------------------------------- stats

def code_stats(codes: bytes) -> dict:
    if len(codes) != TENSOR_BYTES:
        raise ValueError(f"code count {len(codes)} != {TENSOR_BYTES}")
    counts = [codes.count(bytes([k])) for k in range(256)]
    total = len(codes)
    nan = counts[0x7F] + counts[0xFF]
    pos = sum(counts[1:0x7F])
    neg = sum(counts[0x81:0xFF])
    mirror = sum(abs(counts[m] - counts[m | 0x80]) for m in range(0x7F)) / total
    exps = [0] * 16
    for k in range(256):
        exps[(k >> 3) & 0x0F] += counts[k]
    const_rows = 0
    nbr, nbc = ROWS // BLOCK, COLS // BLOCK
    bmax = [[0] * nbc for _ in range(nbr)]
    for r in range(ROWS):
        row = codes[r * COLS:(r + 1) * COLS]
        if row.count(row[:1]) == COLS:
            const_rows += 1
        mag = row.translate(MAG_TABLE)
        br = bmax[r // BLOCK]
        for c in range(nbc):
            m = max(mag[c * BLOCK:(c + 1) * BLOCK])
            if m > br[c]:
                br[c] = m
    blocks_448 = sum(1 for row in bmax for v in row if v == 0x7E)
    h0 = -sum(c / total * math.log2(c / total) for c in counts if c)
    mode = max(range(256), key=lambda k: (counts[k], -k))
    present = [k for k in range(256) if counts[k]]
    return {
        "min": present[0], "max": present[-1], "distinct": len(present),
        "mode": mode, "modal_share": round(counts[mode] / total, 6),
        "nan_count": nan, "zero_count": counts[0x00] + counts[0x80],
        "positive_share": round(pos / max(1, pos + neg), 6),
        "mirror_l1": round(mirror, 6),
        "exponents_present": sum(1 for e in exps if e),
        "constant_rows": const_rows,
        "blocks_at_448": blocks_448, "blocks": nbr * nbc,
        "h0_bits": round(h0, 4),
        "histogram": counts,
    }


def check_stats(key: str, st: dict) -> list[str]:
    errs = []
    if st["nan_count"] > MAX_NAN_SHARE * TENSOR_BYTES:
        errs.append(f"{key}: {st['nan_count']} NaN codes")
    if st["distinct"] < MIN_DISTINCT:
        errs.append(f"{key}: only {st['distinct']} distinct codes")
    if st["modal_share"] > MAX_MODAL_SHARE:
        errs.append(f"{key}: code 0x{st['mode']:02x} covers {st['modal_share']:.3f}")
    if not (POS_SHARE_RANGE[0] <= st["positive_share"] <= POS_SHARE_RANGE[1]):
        errs.append(f"{key}: positive share {st['positive_share']:.4f} not mirrored")
    if st["mirror_l1"] > MAX_MIRROR_L1:
        errs.append(f"{key}: sign-mirror L1 {st['mirror_l1']:.4f}")
    if st["exponents_present"] < MIN_EXPONENTS:
        errs.append(f"{key}: only {st['exponents_present']} exponent fields used")
    if st["constant_rows"] > MAX_CONST_ROW_FRACTION * ROWS:
        errs.append(f"{key}: {st['constant_rows']} constant rows")
    if st["blocks_at_448"] < MIN_BLOCKS_AT_448 * st["blocks"]:
        errs.append(f"{key}: only {st['blocks_at_448']}/{st['blocks']} 128x128 blocks reach |448| "
                    "(offset/alignment or format mismatch)")
    return errs


# ---------------------------------------------------------------- commands

def cmd_shards(a) -> None:
    for layer in sorted(LAYERS):
        shard, n = LAYERS[layer][0], LAYERS[layer][1]
        print(f"{shard}\t{n}")


def cmd_plan(a) -> None:
    for p in load_plan(Path(a.download_dir)):
        print(f"{p['key']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}")


def cmd_check(a) -> None:
    data = Path(a.file).read_bytes()
    if len(data) != TENSOR_BYTES:
        die(f"{a.key}: length {len(data)} != {TENSOR_BYTES}")
    st = code_stats(data)
    errs = check_stats(a.key, st)
    if errs:
        die("; ".join(errs))
    print(f"ok {a.key} distinct={st['distinct']} nan={st['nan_count']} mode=0x{st['mode']:02x}"
          f"({st['modal_share']:.4f}) pos={st['positive_share']:.4f} mirror={st['mirror_l1']:.4f} "
          f"blocks448={st['blocks_at_448']}/{st['blocks']} H0={st['h0_bits']}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    lines = ["key\ttensor\tshard\tabs_start\tabs_end\tbytes\tsha256"]
    for p in plan:
        f = tensor_file(d, p["key"])
        if not f.is_file() or f.stat().st_size != p["length"]:
            die(f"missing or truncated {f}")
        data = f.read_bytes()
        errs = check_stats(p["key"], code_stats(data))
        if errs:
            die("; ".join(errs))
        lines.append(f"{p['key']}\t{p['tensor']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}\t{sha256_bytes(data)}")
    extra = sorted(set(x.name for x in (d / "tensors").iterdir()) - {tensor_file(d, p["key"]).name for p in plan})
    if extra:
        die(f"unexpected files in tensors/: {extra[:5]}")
    (d / "downloaded_tensors.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} tensors, {sum(p['length'] for p in plan)} bytes")


def cmd_build(a) -> None:
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    plan = load_plan(d)
    tsv = d / "downloaded_tensors.tsv"
    if not tsv.is_file():
        die("downloaded_tensors.tsv missing; run download.sh")
    recorded = {ln.split("\t")[0]: ln.split("\t")[6] for ln in tsv.read_text().splitlines()[1:]}
    sd = data_root / "samples" / DATASET_ID / SERIES_ID
    sd.mkdir(parents=True, exist_ok=True)
    for old in sd.glob("*"):
        old.unlink()
    rows = []
    stats = {"dataset_id": DATASET_ID, "revision": REVISION, "samples": []}
    pooled = [0] * 256
    for p in plan:
        codes = tensor_file(d, p["key"]).read_bytes()
        sha = sha256_bytes(codes)
        if recorded.get(p["key"]) != sha:
            die(f"{p['key']}: bytes differ from downloaded_tensors.tsv")
        st = code_stats(codes)
        errs = check_stats(p["key"], st)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["key"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(codes)   # identity: the stored FP8 E4M3 bytes are the uint8 codes
        os.replace(tmp, out)
        for k in range(256):
            pooled[k] += st["histogram"][k]
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
            "shape": [ROWS, COLS], "axes": ["output_row", "input_feature"],
            "layer": p["layer"], "source_field": f"{p['tensor']} (F8_E4M3 codes)",
            "source_file": p["shard"], "source_byte_range": [p["start"], p["end"]],
            "revision": REVISION, "sha256": sha,
            "minimum": st["min"], "maximum": st["max"], "distinct_codes": st["distinct"],
            "modal_code": st["mode"], "modal_share": st["modal_share"],
            "nan_count": st["nan_count"], "zero_count": st["zero_count"],
            "positive_share": st["positive_share"], "blocks_at_448": st["blocks_at_448"],
            "h0_bits": st["h0_bits"],
        })
        stats["samples"].append({"key": p["key"], **st})
        print(f"wrote {rel} distinct={st['distinct']} nan={st['nan_count']} mode=0x{st['mode']:02x}"
              f"({st['modal_share']:.4f}) pos={st['positive_share']:.4f} mirror={st['mirror_l1']:.4f} "
              f"blocks448={st['blocks_at_448']}/{st['blocks']} H0={st['h0_bits']}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    tot = sum(pooled)
    stats["pooled"] = {
        "samples": len(rows), "bytes": tot,
        "h0_bits": round(-sum(c / tot * math.log2(c / tot) for c in pooled if c), 4),
        "nan_total": pooled[0x7F] + pooled[0xFF],
        "distinct": sum(1 for c in pooled if c),
        "h0_range": [min(r["h0_bits"] for r in rows), max(r["h0_bits"] for r in rows)],
        "positive_share_range": [min(r["positive_share"] for r in rows), max(r["positive_share"] for r in rows)],
    }
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {tot} bytes; pooled H0 {stats['pooled']['h0_bits']} "
          f"distinct {stats['pooled']['distinct']} NaN {stats['pooled']['nan_total']}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # Independent re-derivation of the tensor set from index + headers (own parsing).
    wm = json.loads((d / "model.safetensors.index.json").read_text())["weight_map"]
    cfg = json.loads((d / "config.json").read_text())
    moe = range(cfg["first_k_dense_replace"], cfg["num_hidden_layers"])
    expected = {}
    for name, shard in wm.items():
        m = NAME_RE.match(name)
        if not m or int(m.group(1)) not in moe:
            continue
        layer = int(m.group(1))
        raw = (d / "headers" / f"{shard}.header.json").read_bytes()
        n = struct.unpack("<Q", (d / "headers" / f"{shard}.len").read_bytes())[0]
        if len(raw) != n or sha256_bytes(raw) != LAYERS[layer][2]:
            die(f"{shard}: header mismatch")
        t = json.loads(raw)[name]
        if t["dtype"] != "F8_E4M3" or t["shape"] != [ROWS, COLS]:
            die(f"{name}: dtype/shape changed")
        start = 8 + n + t["data_offsets"][0]
        expected[sample_rel(key_of(layer))] = (key_of(layer), layer, shard, start)
    if len(expected) != len(LAYERS):
        die(f"derived {len(expected)} samples, expected {len(LAYERS)}")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != len(expected) or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived tensor set")
    hashes, total = set(), 0
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            die(f"unexpected sample {rel}")
        key, layer, shard, start = expected[rel]
        if (r["layer"], r["source_file"], r["source_byte_range"]) != (layer, shard, [start, start + TENSOR_BYTES - 1]):
            die(f"{rel}: index provenance mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", TENSOR_BYTES), ("value_count", TENSOR_BYTES)):
            if r[k] != v:
                die(f"{rel}: {k}={r[k]!r}")
        out = (data_root / rel).read_bytes()
        src = tensor_file(d, key).read_bytes()
        if len(out) != TENSOR_BYTES or out != src:
            die(f"{rel}: sample is not the byte-identical source tensor")
        sha = sha256_bytes(out)
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        # Different code path for the histogram: collections.Counter.
        c = collections.Counter(out)
        present = sorted(c)
        if (present[0], present[-1], len(present)) != (r["minimum"], r["maximum"], r["distinct_codes"]):
            die(f"{rel}: min/max/distinct mismatch")
        nan = c[0x7F] + c[0xFF]
        if nan != r["nan_count"] or nan > MAX_NAN_SHARE * TENSOR_BYTES:
            die(f"{rel}: NaN count {nan} (index {r['nan_count']})")
        mode = max(present, key=lambda k: (c[k], -k))
        if mode != r["modal_code"] or c[mode] / TENSOR_BYTES > MAX_MODAL_SHARE:
            die(f"{rel}: modal code mismatch or degenerate")
        if len(present) < MIN_DISTINCT:
            die(f"{rel}: degenerate histogram ({len(present)} codes)")
        pos = sum(v for k, v in c.items() if 0 < k < 0x7F)
        neg = sum(v for k, v in c.items() if 0x80 < k < 0xFF)
        ps = pos / (pos + neg)
        if abs(ps - r["positive_share"]) > 1e-5 or not (POS_SHARE_RANGE[0] <= ps <= POS_SHARE_RANGE[1]):
            die(f"{rel}: positive share {ps}")
        # Block-scale structure spot check on 8 fixed blocks, scalar loops.
        for br, bc in ((0, 0), (0, 15), (13, 7), (27, 3), (28, 12), (41, 9), (55, 0), (55, 15)):
            mx = 0
            for rr in range(br * BLOCK, (br + 1) * BLOCK):
                base = rr * COLS + bc * BLOCK
                for j in range(BLOCK):
                    v = out[base + j] & 0x7F
                    if v != 0x7F and v > mx:
                        mx = v
            if mx != 0x7E and r["blocks_at_448"] == 896:
                die(f"{rel}: block ({br},{bc}) max {mx} but index claims all blocks reach 448")
        if r["blocks_at_448"] < MIN_BLOCKS_AT_448 * 896:
            die(f"{rel}: blocks_at_448 {r['blocks_at_448']}")
        rows_const = sum(1 for i in range(ROWS) if len(set(out[i * COLS:(i + 1) * COLS])) == 1)
        if rows_const > MAX_CONST_ROW_FRACTION * ROWS:
            die(f"{rel}: {rows_const} constant rows")
        total += len(out)
    man = tomllib.loads(Path(a.manifest).read_text())
    ms = {s["id"]: s for s in man["series"]}
    if set(ms) != {SERIES_ID}:
        die(f"manifest series {sorted(ms)} != [{SERIES_ID}]")
    if ms[SERIES_ID]["sample_count"] != len(rows) or ms[SERIES_ID]["total_size_bytes"] != total:
        die(f"manifest sample_count/total_size_bytes {ms[SERIES_ID]['sample_count']}/"
            f"{ms[SERIES_ID]['total_size_bytes']} != {len(rows)}/{total}")
    print(f"verify ok: {len(rows)} samples, {total} bytes")


def cmd_selftest(a) -> None:
    """Synthetic safetensors file: header parse, contiguity, slicing; E4M3 layout; stats."""
    import random
    rng = random.Random(7)
    # 1. E4M3 layout spot values (OCP spec table).
    assert e4m3_value(0x00) == 0.0 and math.copysign(1, e4m3_value(0x80)) == -1
    assert e4m3_value(0x38) == 1.0 and e4m3_value(0xB8) == -1.0
    assert e4m3_value(0x7E) == 448.0 and e4m3_value(0xFE) == -448.0
    assert e4m3_value(0x01) == 2.0 ** -9 and e4m3_value(0x08) == 2.0 ** -6
    assert math.isnan(e4m3_value(0x7F)) and math.isnan(e4m3_value(0xFF))
    assert e4m3_value(0x77) == 240.0 and e4m3_value(0x58) == 16.0 and e4m3_value(0x60) == 32.0
    # 2. synthetic safetensors with an F8_E4M3 [256, 256] tensor + F32 scales + BF16 filler
    R, C = 256, 256
    w = bytes(rng.randrange(256) for _ in range(R * C))
    tensors = {
        "model.layers.0.input_layernorm.weight": ("BF16", [12], bytes(rng.randrange(256) for _ in range(24))),
        "model.layers.5.mlp.shared_experts.down_proj.weight": ("F8_E4M3", [R, C], w),
        "model.layers.5.mlp.shared_experts.down_proj.weight_scale_inv": ("F32", [2, 2], struct.pack("<4f", 1e-4, 2e-4, 3e-4, 4e-4)),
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
    t = h["model.layers.5.mlp.shared_experts.down_proj.weight"]
    assert t["dtype"] == "F8_E4M3" and t["shape"] == [R, C]
    st0 = 8 + n + t["data_offsets"][0]
    assert fileb[st0:st0 + R * C] == w
    assert NAME_RE.match("model.layers.5.mlp.shared_experts.down_proj.weight").group(1) == "5"
    assert not NAME_RE.match("model.layers.5.mlp.shared_experts.down_proj.weight_scale_inv")
    assert not NAME_RE.match("model.layers.5.mlp.experts.3.down_proj.weight")
    bad = dict(hdr)
    bad["model.layers.0.input_layernorm.weight"] = {"dtype": "BF16", "shape": [12], "data_offsets": [0, 20]}
    try:
        parse_header(json.dumps(bad).encode(), 0, 0)
        raise AssertionError("bad length not caught")
    except ValueError:
        pass
    try:
        parse_header(hj, len(fileb) + 1, n)
        raise AssertionError("shard size mismatch not caught")
    except ValueError:
        pass
    # 3. stats on a full-size synthetic block-scaled tensor: codes drawn from the probe's
    #    exponent-field histogram (layer 3 window) with uniform mantissa and random sign, no
    #    NaN, then one element of every 128x128 block forced to +/-448 (0x7E / 0xFE), as the
    #    reference quantizer s = amax/448 guarantees.
    exp_w = [548, 613, 1177, 2267, 4540, 9137, 18355, 36569, 73408, 143540, 273103,
             468847, 574761, 378360, 105976, 5951]
    pop = [k for k in range(256) if (k & 0x7F) != 0x7F]
    weights = [exp_w[(k >> 3) & 0x0F] for k in pop]
    synth = bytearray(rng.choices(pop, weights=weights, k=TENSOR_BYTES))
    nbc = COLS // BLOCK
    for br in range(ROWS // BLOCK):
        for bc in range(nbc):
            i = rng.randrange(BLOCK * BLOCK)
            synth[(br * BLOCK + i // BLOCK) * COLS + bc * BLOCK + i % BLOCK] = rng.choice((0x7E, 0xFE))
    synth = bytes(synth)
    stt = code_stats(synth)
    assert stt["blocks_at_448"] == stt["blocks"] == 896, stt["blocks_at_448"]
    assert not check_stats("synth", stt), check_stats("synth", stt)
    # degenerate inputs must fail
    assert check_stats("zeros", code_stats(bytes(TENSOR_BYTES)))
    nanfill = bytes([0x7F]) * 1000 + synth[1000:]
    assert check_stats("nan", code_stats(nanfill))
    onesided = bytes(b & 0x7F if b != 0xFF else 0x7E for b in synth)
    assert check_stats("onesided", code_stats(onesided))
    halved = bytes(max(0, (b & 0x7F) - 8) | (b & 0x80) for b in synth)   # nothing reaches 448
    assert check_stats("halved", code_stats(halved))
    Path(a.out).write_bytes(fileb)
    print(f"selftest ok: E4M3 layout, header/slicing, block-scaled synthetic stats "
          f"(distinct {stt['distinct']}, mode 0x{stt['mode']:02x} {stt['modal_share']}, "
          f"pos {stt['positive_share']}, blocks448 {stt['blocks_at_448']}, H0 {stt['h0_bits']})")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("shards")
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
    {"shards": cmd_shards, "plan": cmd_plan, "check": cmd_check, "validate": cmd_validate,
     "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
