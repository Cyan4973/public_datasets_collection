#!/usr/bin/env bash
# Independently re-check the built samples. For every track: re-parse the local
# FLAC STREAMINFO with an own parser, re-decode with ffmpeg through a different
# path (s32le stereo, 24-bit codes left-justified), repack to 24-bit and require
# its MD5 to equal the STREAMINFO MD5 signature, require the sample to equal the
# arithmetic right shift by 8 of the decoded left channel (byte-exact), and
# recompute the statistics recorded in the index with the same degenerate-output
# policy as build.sh. Required decoder: ffmpeg.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_open_goldberg_ishizaka_24bit_piano_pcm_i32"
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
import os
import statistics
import subprocess
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "goldberg_piano_left_pcm_s24_in_i32"
data_root = Path(os.environ["DATA_ROOT"])
recipe_dir = Path(os.environ["RECIPE_DIR"])
flac_dir = data_root / "downloads" / DATASET_ID / "flac"
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
SR = 96000
CHUNK_FRAMES = 1 << 18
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
series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
if len(series) != 1 or series[0]["role"] != "primary":
    fail("manifest must declare exactly one primary series " + SERIES_ID)
series = series[0]
if len([s for s in manifest["series"] if s.get("role") == "primary"]) != 1:
    fail("exactly one primary series expected")

lines = (recipe_dir / "scripts" / "pinned_files.tsv").read_text(encoding="utf-8").splitlines()
hdr = lines[0].split("\t")
pinned = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l.strip()]
if [int(p["track"]) for p in pinned] != list(range(3, 32, 3)):
    fail("pinned table is not tracks 3, 6, ..., 30")
pinned_ids = [p["sample_id"] for p in pinned]

if not index_path.is_file():
    fail(f"missing index {index_path}")
rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
if [r["sample_id"] for r in rows] != pinned_ids:
    fail("index sample ids differ from the pinned track list")
out_dir = data_root / series["output_path"]
if {p.name for p in out_dir.iterdir()} != {f"{s}.bin" for s in pinned_ids}:
    fail("sample directory content differs from the pinned track list")

values, sizes = [], []
for row, pin in zip(rows, pinned):
    sid = row["sample_id"]
    if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID or row.get("role") != "primary":
        fail(f"{sid}: wrong identity fields")
    if (row["numeric_kind"], int(row["bit_width"]), row["endianness"], int(row["element_size_bytes"])) != ("int", 32, "little", 4):
        fail(f"{sid}: wrong numeric representation")
    flac = flac_dir / f"{sid}.flac"
    si = streaminfo(flac)
    if (si["sample_rate"], si["channels"], si["bps"]) != (SR, 2, 24):
        fail(f"{sid}: source is not 96 kHz / stereo / 24-bit: {si}")
    if si["total"] != int(pin["total_samples"]) or si["md5"] != pin["streaminfo_md5"]:
        fail(f"{sid}: STREAMINFO differs from the pinned table")
    path = data_root / row["sample_path"]
    if path.stat().st_size != si["total"] * 4 or int(row["sample_size_bytes"]) != si["total"] * 4 or int(row["value_count"]) != si["total"]:
        fail(f"{sid}: sample size/value_count disagree with total_samples*4")
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(flac),
                             "-map", "0:a:0", "-vn", "-f", "s32le", "-acodec", "pcm_s32le", "-"], stdout=subprocess.PIPE)
    md5 = hashlib.md5()
    frames = zeros = above16 = 0
    lo = hi = None
    low_counts = [0] * 256
    pad_ok = True
    right_all_equal = True
    lead = trail = 0
    lead_done = False
    carry = b""
    with path.open("rb") as sf:
        while True:
            chunk = proc.stdout.read(8 * CHUNK_FRAMES)
            if not chunk:
                break
            buf = carry + chunk
            usable = len(buf) - len(buf) % 8
            carry, buf = buf[usable:], buf[:usable]
            if not buf:
                continue
            words = array("i")
            words.frombytes(buf)
            if buf[0::4].count(0) != len(words):  # pad byte of every word must be 0
                pad_ok = False
            # repack every channel word to 24-bit LE for the STREAMINFO MD5
            packed = bytearray(3 * len(words))
            packed[0::3] = buf[1::4]
            packed[1::3] = buf[2::4]
            packed[2::3] = buf[3::4]
            md5.update(packed)
            left = array("i", [v >> 8 for v in words[0::2]])
            right = words[1::2]
            if right_all_equal and words[0::2] != right:
                right_all_equal = False
            stored = array("i")
            stored.frombytes(sf.read(4 * len(left)))
            if stored != left:
                fail(f"{sid}: stored sample differs from (decoded left channel >> 8) near frame {frames}")
            n = len(left)
            frames += n
            clo, chi = min(left), max(left)
            lo = clo if lo is None else min(lo, clo)
            hi = chi if hi is None else max(hi, chi)
            zeros += left.count(0)
            above16 += sum(1 for v in left if v >= 32768 or v < -32768)
            for v in left:
                low_counts[v & 0xFF] += 1
            if not lead_done:
                k = 0
                while k < n and left[k] == 0:
                    k += 1
                lead += k
                lead_done = k < n
            k = n - 1
            while k >= 0 and left[k] == 0:
                k -= 1
            trail = trail + n if k < 0 else n - 1 - k
        if sf.read(1):
            fail(f"{sid}: stored sample longer than the decoded stream")
    if proc.wait() != 0 or carry:
        fail(f"{sid}: ffmpeg re-decode failed")
    if not pad_ok:
        fail(f"{sid}: ffmpeg s32le words are not 24-bit left-justified")
    if frames != si["total"]:
        fail(f"{sid}: decoded {frames} frames != STREAMINFO {si['total']}")
    if md5.hexdigest() != si["md5"]:
        fail(f"{sid}: re-decoded 24-bit stereo MD5 != STREAMINFO MD5")
    if right_all_equal:
        fail(f"{sid}: dual-mono track")
    if lead >= frames:
        trail = frames
    zero_fraction = zeros / frames
    above = above16 / frames
    low_share = max(low_counts) / frames
    low_distinct = sum(1 for c in low_counts if c)
    if lo == hi:
        fail(f"{sid}: constant")
    if (lo, hi) != (row["min"], row["max"]):
        fail(f"{sid}: min/max {lo}/{hi} != index {row['min']}/{row['max']}")
    if abs(zero_fraction - row["zero_fraction"]) > 1e-7 or zero_fraction > 0.5:
        fail(f"{sid}: zero fraction {zero_fraction}")
    if abs(above - row["above_16bit_fraction"]) > 1e-7 or above < 0.01:
        fail(f"{sid}: above-16-bit fraction {above} (index {row['above_16bit_fraction']}, min 0.01)")
    if low_distinct != 256 or low_distinct != row["low_byte_distinct"] or abs(low_share - row["low_byte_max_share"]) > 1e-7 or low_share > 0.02:
        fail(f"{sid}: low byte not 24-bit-like (distinct={low_distinct}, max share={low_share})")
    if round(lead / SR, 4) != row["leading_silence_s"] or round(trail / SR, 4) != row["trailing_silence_s"]:
        fail(f"{sid}: edge silence {lead}/{trail} disagrees with index")
    if (lead + trail) / frames > 0.5:
        fail(f"{sid}: dominated by edge digital silence")
    values.append(frames)
    sizes.append(frames * 4)
    print(f"ok {sid} frames={frames} range={lo}..{hi} above16={above:.4f} low_share={low_share:.5f} "
          f"zero={zero_fraction:.5f} lead={lead / SR:.3f}s trail={trail / SR:.3f}s md5_ok")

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
