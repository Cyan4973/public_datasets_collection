#!/usr/bin/env bash
# Independently re-check the built samples. For every pinned file: re-parse the
# local FLAC STREAMINFO with an own parser, re-decode with ffmpeg through a
# different path (s32le, 24-bit codes left-justified), repack to 24-bit and
# require its MD5 to equal the STREAMINFO MD5 signature, require the stored
# sample to equal the arithmetic right shift by 8 of the decoded words
# (byte-exact), and recompute the statistics recorded in the index with the same
# degenerate-output policy as build.sh. Required decoder: ffmpeg.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
command -v ffmpeg >/dev/null 2>&1 || { echo "FATAL: ffmpeg is required" >&2; exit 1; }

export DATA_ROOT RECIPE_DIR DATASET_ID
python3 -I - <<'PY'
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "fram_f5_sv1088_hydrophone_pcm_s24_in_i32"
data_root = Path(os.environ["DATA_ROOT"])
recipe_dir = Path(os.environ["RECIPE_DIR"])
flac_dir = data_root / "downloads" / DATASET_ID / "flac"
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
SR = 48000
TOTAL = 28_800_000
BLOCK = 10 * SR
EXPECTED_DATES = ["20160810", "20160924", "20161108", "20161223", "20170206", "20170323", "20170507", "20170621"]
# same degenerate-output policy as scripts/fram.py
MAX_ZERO_FRACTION = 0.01
MAX_CLIP_FRACTION = 1e-4
MAX_LOW_BYTE_SHARE = 0.02
MIN_ABOVE_16BIT_FRACTION = 0.01
MIN_BLOCK_SD = 1000.0
if sys.byteorder != "little":
    raise SystemExit("verify assumes a little-endian host")


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def streaminfo(path):
    with path.open("rb") as fh:
        head = fh.read(42)
    if head[:4] != b"fLaC" or head[4] & 0x7F != 0:
        fail(f"{path.name}: not a FLAC stream starting with STREAMINFO")
    bits = int.from_bytes(head[18:26], "big")
    return {"sample_rate": bits >> 44, "channels": ((bits >> 41) & 0x7) + 1,
            "bps": ((bits >> 36) & 0x1F) + 1, "total": bits & ((1 << 36) - 1), "md5": head[26:42].hex()}


manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
    fail("manifest must declare exactly one primary series " + SERIES_ID)
series = prim[0]

lines = (recipe_dir / "scripts" / "pinned_files.tsv").read_text(encoding="utf-8").splitlines()
hdr = lines[0].split("\t")
pinned = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l.strip()]
if [p["date"] for p in pinned] != EXPECTED_DATES:
    fail("pinned table dates differ from the selection rule")
pinned_ids = [p["sample_id"] for p in pinned]

if not index_path.is_file():
    fail(f"missing index {index_path}")
rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
if [r["sample_id"] for r in rows] != pinned_ids:
    fail("index sample ids differ from the pinned list")
out_dir = data_root / series["output_path"]
if {p.name for p in out_dir.iterdir()} != {f"{s}.bin" for s in pinned_ids}:
    fail("sample directory content differs from the pinned list")

values, sizes, sds, means = [], [], [], []
for row, pin in zip(rows, pinned):
    sid = row["sample_id"]
    if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID or row.get("role") != "primary":
        fail(f"{sid}: wrong identity fields")
    if (row["numeric_kind"], int(row["bit_width"]), row["endianness"], int(row["element_size_bytes"])) != ("int", 32, "little", 4):
        fail(f"{sid}: wrong numeric representation")
    flac = flac_dir / f"{sid}.flac"
    if flac.stat().st_size != int(pin["size_bytes"]):
        fail(f"{sid}: local FLAC size differs from pinned")
    si = streaminfo(flac)
    if (si["sample_rate"], si["channels"], si["bps"], si["total"]) != (SR, 1, 24, TOTAL):
        fail(f"{sid}: source is not 48 kHz / mono / 24-bit / 28.8M samples: {si}")
    if si["md5"] != pin["streaminfo_md5"]:
        fail(f"{sid}: STREAMINFO MD5 differs from the pinned table")
    path = data_root / row["sample_path"]
    if path.stat().st_size != TOTAL * 4 or int(row["sample_size_bytes"]) != TOTAL * 4 or int(row["value_count"]) != TOTAL:
        fail(f"{sid}: sample size/value_count disagree with total_samples*4")
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(flac),
                             "-map", "0:a:0", "-vn", "-f", "s32le", "-acodec", "pcm_s32le", "-"], stdout=subprocess.PIPE)
    md5 = hashlib.md5()
    n = zeros = clips = above16 = 0
    s1 = s2 = 0
    lo = hi = None
    low_counts = [0] * 256
    pad_ok = True
    block_sd = []
    carry = b""
    with path.open("rb") as sf:
        while True:
            chunk = proc.stdout.read(4 * BLOCK - len(carry))
            if not chunk:
                break
            buf = carry + chunk
            if len(buf) < 4 * BLOCK:
                carry = buf
                continue
            carry = b""
            words = array("i")
            words.frombytes(buf)
            if buf[0::4].count(0) != len(words):
                pad_ok = False
            packed = bytearray(3 * len(words))
            packed[0::3] = buf[1::4]
            packed[1::3] = buf[2::4]
            packed[2::3] = buf[3::4]
            md5.update(packed)
            vals = array("i", [w >> 8 for w in words])
            stored = array("i")
            stored.frombytes(sf.read(4 * len(vals)))
            if stored != vals:
                fail(f"{sid}: stored sample differs from (decoded word >> 8) near sample {n}")
            k = len(vals)
            n += k
            b1 = sum(vals)
            b2 = 0
            for v in vals:
                b2 += v * v
            s1 += b1
            s2 += b2
            m = b1 / k
            block_sd.append(math.sqrt(max(b2 / k - m * m, 0.0)))
            clo, chi = min(vals), max(vals)
            lo = clo if lo is None else min(lo, clo)
            hi = chi if hi is None else max(hi, chi)
            zeros += vals.count(0)
            clips += vals.count((1 << 23) - 1) + vals.count(-(1 << 23))
            above16 += sum(1 for v in vals if not -32768 <= v <= 32767)
            for v in vals:
                low_counts[v & 0xFF] += 1
        if carry:
            fail(f"{sid}: decoded stream is not a whole number of 10-s blocks ({len(carry)} trailing bytes)")
        if sf.read(1):
            fail(f"{sid}: stored sample longer than the decoded stream")
    if proc.wait() != 0:
        fail(f"{sid}: ffmpeg re-decode failed")
    if not pad_ok:
        fail(f"{sid}: ffmpeg s32le words are not 24-bit left-justified")
    if n != TOTAL:
        fail(f"{sid}: decoded {n} samples != {TOTAL}")
    if md5.hexdigest() != si["md5"]:
        fail(f"{sid}: re-decoded 24-bit MD5 != STREAMINFO MD5")
    mean = s1 / n
    sd = math.sqrt(max(s2 / n - mean * mean, 0.0))
    zero_fraction = zeros / n
    above = above16 / n
    low_share = max(low_counts) / n
    low_distinct = sum(1 for c in low_counts if c)
    if lo == hi:
        fail(f"{sid}: constant")
    if (lo, hi) != (row["min"], row["max"]):
        fail(f"{sid}: min/max {lo}/{hi} != index {row['min']}/{row['max']}")
    if abs(mean - row["mean"]) > 0.01 or abs(sd - row["sd"]) > 0.01:
        fail(f"{sid}: mean/sd {mean}/{sd} != index {row['mean']}/{row['sd']}")
    if abs(min(block_sd) - row["block_sd_min"]) > 0.01 or abs(max(block_sd) - row["block_sd_max"]) > 0.01 or len(block_sd) != row["blocks"]:
        fail(f"{sid}: block sd range disagrees with index")
    if min(block_sd) < MIN_BLOCK_SD:
        fail(f"{sid}: 10-s block sd {min(block_sd)} below {MIN_BLOCK_SD}")
    if abs(zero_fraction - row["zero_fraction"]) > 1e-7 or zero_fraction > MAX_ZERO_FRACTION:
        fail(f"{sid}: zero fraction {zero_fraction}")
    if clips != row["clip_count"] or clips / n > MAX_CLIP_FRACTION:
        fail(f"{sid}: clip count {clips}")
    if abs(above - row["above_16bit_fraction"]) > 1e-7 or above < MIN_ABOVE_16BIT_FRACTION:
        fail(f"{sid}: above-16-bit fraction {above}")
    if low_distinct != 256 or low_distinct != row["low_byte_distinct"] or abs(low_share - row["low_byte_max_share"]) > 1e-7 or low_share > MAX_LOW_BYTE_SHARE:
        fail(f"{sid}: low byte not 24-bit-like (distinct={low_distinct}, max share={low_share})")
    values.append(n)
    sizes.append(n * 4)
    sds.append(sd)
    means.append(mean)
    print(f"ok {sid} n={n} range={lo}..{hi} mean={mean:.1f} sd={sd:.1f} block_sd={min(block_sd):.0f}..{max(block_sd):.0f} "
          f"above16={above:.4f} low_share={low_share:.5f} clip={clips} zero={zero_fraction:.2e} md5_ok")

if len(set(round(s) for s in sds)) < 2:
    fail("all files have identical sd (suspicious duplicates)")
if series["sample_count"] != len(rows):
    fail(f"manifest sample_count {series['sample_count']} != {len(rows)}")
if series["total_size_bytes"] != sum(sizes):
    fail(f"manifest total_size_bytes {series['total_size_bytes']} != {sum(sizes)}")
if sum(sizes) > 1_000_000_000:
    fail("primary bytes exceed 1 GB cap")
if statistics.median(values) < 1000 or sum(values) < 10000:
    fail("below primary floors")
print(f"verified samples={len(rows)} primary_values={sum(values)} primary_bytes={sum(sizes)} "
      f"median_values={statistics.median(values)} hours={sum(values) / SR / 3600:.3f}")
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
