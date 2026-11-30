#!/usr/bin/env bash
# Fetch the two pinned Princeton MagNet steady-state single-cycle MAT files
# (3E6 and N30 Cycle.mat, MATLAB v7.3/HDF5) plus the release LICENSE, README,
# source catalog and file inventory from Hugging Face dataset
# minjiechen/MagNet at commit b07e355860adaa8ed7ac91c39a5179817836e9e9.
# Big files are resumable (curl -C - into .part) with stall-based limits;
# every file is size- and sha256-checked, and each MAT file is structurally
# validated (HDF5 superblock, /Data/Voltage and /Data/Current dims, f64 LE,
# deflate-only chunk pipeline) before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="princeton_magnet_ferrite_single_cycle_vi_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REV="b07e355860adaa8ed7ac91c39a5179817836e9e9"
BASE="https://huggingface.co/datasets/minjiechen/MagNet/resolve/$REV/releases/magnet-steady-state-raw"
UA="openzl-public-datasets-magnet/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"
export PYTHONDONTWRITEBYTECODE=1

sha_ok() { # file sha256
  [ -f "$1" ] && [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ]
}

fetch_small() { # repo-relative path, local name, size, sha256
  local rel="$1" out="$DOWNLOAD_DIR/$2" size="$3" sha="$4"
  if sha_ok "$out" "$sha"; then echo "cached $2"; return; fi
  curl -fsSL --retry 5 --retry-delay 3 --max-time 300 --max-filesize $((size + 4096)) \
    -A "$UA" -o "$out.part" "$BASE/$rel"
  local got; got=$(stat -c %s "$out.part")
  [ "$got" = "$size" ] || { echo "FATAL: $2 size $got != $size" >&2; rm -f "$out.part"; exit 1; }
  sha_ok "$out.part" "$sha" || { echo "FATAL: $2 sha256 mismatch" >&2; rm -f "$out.part"; exit 1; }
  mv "$out.part" "$out"
  echo "fetched $2 bytes=$size sha256=$sha"
}

fetch_big() { # repo-relative path, local name, size, sha256
  local rel="$1" out="$DOWNLOAD_DIR/$2" size="$3" sha="$4" part="$DOWNLOAD_DIR/$2.part"
  if sha_ok "$out" "$sha"; then echo "cached $2"; return; fi
  rm -f "$out"
  # Liveness: one-byte range GET (follows the LFS/xet redirect).
  curl -fsSL --max-time 120 -A "$UA" -r 0-0 -o /dev/null "$BASE/$rel" \
    || { echo "FATAL: $2 not reachable" >&2; exit 1; }
  local attempts=0
  while :; do
    local have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" -gt "$size" ]; then echo "FATAL: $part larger than $size; removing" >&2; rm -f "$part"; exit 1; fi
    [ "$have" -eq "$size" ] && break
    attempts=$((attempts + 1))
    [ "$attempts" -le 30 ] || { echo "FATAL: $2 did not complete after 30 attempts" >&2; exit 1; }
    echo "fetching $2 (have=$have of $size, attempt $attempts)"
    curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --connect-timeout 60 -A "$UA" -o "$part" "$BASE/$rel" || { echo "curl interrupted; resuming"; sleep 5; }
  done
  sha_ok "$part" "$sha" || { echo "FATAL: $2 sha256 mismatch; removing partial" >&2; rm -f "$part"; exit 1; }
  mv "$part" "$out"
  echo "fetched $2 bytes=$size sha256=$sha"
}

# 1. Release metadata (license notice, card, catalog, inventory), pinned.
fetch_small "LICENSE" "LICENSE" 491 5d4b619e8be795ae098d79e0030e4b62093c308725e5856b23f38c3cbb6ae4f7
fetch_small "README.md" "README.md" 4150 359bb03e9ef2171752cdc92c8293a7f4be64efbd6f2a9552c918b407eda2d811
fetch_small "source-catalog.json" "source-catalog.json" 14975 f96479d1e72e32dfad5d621416e8ab47853d63e83e1b891106c3a83e4a46dfd3
fetch_small "metadata/source_files.jsonl" "source_files.jsonl" 12801 c5c48a3ca68ee66efa2b2167a4e9706fedeaa95ce452977078d5fffb1fc21aa5

grep -q "Creative Commons" "$DOWNLOAD_DIR/LICENSE" && grep -q "(CC BY 4.0)" "$DOWNLOAD_DIR/LICENSE" \
  || { echo "FATAL: LICENSE does not state CC BY 4.0" >&2; exit 1; }

# 2. Cross-check the release inventory for the two selected Cycle files.
python3 -I - "$DOWNLOAD_DIR" <<'PY'
import json, sys
d = sys.argv[1]
cat = json.load(open(f"{d}/source-catalog.json", encoding="utf-8"))
if cat["license"]["spdx"] != "CC-BY-4.0":
    raise SystemExit(f"catalog license {cat['license']!r}")
inv = {}
for line in open(f"{d}/source_files.jsonl", encoding="utf-8"):
    if line.strip():
        r = json.loads(line)
        inv[r["path"]] = r
want = {
    "data/cycle/3E6/3E6_TX-22-14-6.4_Data1_Cycle.mat": ("3E6", 7013, 76127234, "122c97902004149a6e33e4bffc9adb93dd07f2dc11c2a2bb12ffbdbb9d40032f"),
    "data/cycle/N30/N30_22.1X13.7X6.35_Data1_Cycle.mat": ("N30", 14281, 154245838, "d2deca26443cc19055a3262d3b3b3a46ee38403acf6911ec29c129307aec0c5a"),
}
for path, (mat, n, size, sha) in want.items():
    r = inv.get(path)
    if r is None:
        raise SystemExit(f"{path} not in source_files.jsonl")
    got = (r["material_id"], r["record_count"], r["size_bytes"], r["sha256"], r["role"], r["provenance_status"], r["container"])
    if got != (mat, n, size, sha, "cycle", "verified-pair", "matlab-v7.3"):
        raise SystemExit(f"{path}: inventory entry changed: {got}")
    logical = r["logical_path"]
    if cat["source_checksums"].get(logical) != sha:
        raise SystemExit(f"{logical}: catalog checksum mismatch")
print("inventory_validation=ok license=CC-BY-4.0 files=2 provenance=verified-pair")
PY

# 3. The two single-cycle MAT files.
fetch_big "data/cycle/3E6/3E6_TX-22-14-6.4_Data1_Cycle.mat" "3E6_TX-22-14-6.4_Data1_Cycle.mat" \
  76127234 122c97902004149a6e33e4bffc9adb93dd07f2dc11c2a2bb12ffbdbb9d40032f
fetch_big "data/cycle/N30/N30_22.1X13.7X6.35_Data1_Cycle.mat" "N30_22.1X13.7X6.35_Data1_Cycle.mat" \
  154245838 d2deca26443cc19055a3262d3b3b3a46ee38403acf6911ec29c129307aec0c5a

# 4. Semantic validation of the MAT/HDF5 structure.
python3 -I "$RECIPE_DIR/scripts/magnet_cycle.py" check-file \
  --mat "$DOWNLOAD_DIR/3E6_TX-22-14-6.4_Data1_Cycle.mat" --records 7013
python3 -I "$RECIPE_DIR/scripts/magnet_cycle.py" check-file \
  --mat "$DOWNLOAD_DIR/N30_22.1X13.7X6.35_Data1_Cycle.mat" --records 14281

echo "[$(date -Is)] download done dataset=$DATASET_ID"
