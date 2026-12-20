#!/usr/bin/env bash
# Download the three operational-readout CSVs of the SCANIA Component X dataset
# (Swedish National Data Service, researchdata.se 2024-34 version 3, CC BY 4.0).
#
# Pins (sources.tsv): exact byte size and sha256 as published in the v3
# landing page's schema.org DataDownload records. The data files are
# byte-identical to version 2 (same sha256); v3 only replaced a documentation PDF.
#
# api.researchdata.se answers 302 to scania.open.care.snd.se, which supports
# byte ranges, so the big train CSV (1.22 GB) is fetched resumably into .part
# (curl -C -, stall-based abort, no --max-time) and renamed only after size,
# sha256 and header validation pass.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="snd_scania_componentx_hist397_counts_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
UA="openzl-public-datasets-scania/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Semantic check: first line is the published 107-column header with
# vehicle_id,time_step first and exactly 36 columns 397_0..397_35; file ends
# with a newline; the first data row has 107 fields.
check_header() {
  python3 -I -B - "$1" <<'PY'
import sys
path = sys.argv[1]
with open(path, "rb") as fh:
    head = fh.read(1 << 16)
    fh.seek(-1, 2)
    last = fh.read(1)
lines = head.split(b"\n")
hdr = lines[0].decode("ascii").rstrip("\r").split(",")
if len(hdr) != 107 or hdr[:2] != ["vehicle_id", "time_step"]:
    sys.exit(f"{path}: unexpected header start / width {len(hdr)}")
h397 = [c for c in hdr if c.startswith("397_")]
if h397 != [f"397_{k}" for k in range(36)]:
    sys.exit(f"{path}: 397_* columns not exactly 397_0..397_35: {h397}")
if len(lines) < 3 or len(lines[1].split(b",")) != 107:
    sys.exit(f"{path}: first data row malformed")
if last != b"\n":
    sys.exit(f"{path}: file does not end with newline (truncated?)")
print(f"header_ok {path} columns={len(hdr)}")
PY
}

check_file() {  # path size sha
  local path="$1" size="$2" sha="$3" got
  got="$(stat -c %s "$path")"
  if [ "$got" != "$size" ]; then
    echo "size mismatch $path: got $got want $size" >&2
    return 1
  fi
  got="$(sha256sum "$path" | cut -d' ' -f1)"
  if [ "$got" != "$sha" ]; then
    echo "sha256 mismatch $path: got $got want $sha" >&2
    return 1
  fi
  check_header "$path"
}

# Liveness: one-byte range GET of the smallest CSV, following the redirect.
curl -fsSL --max-time 60 --retry 5 --retry-delay 5 --user-agent "$UA" -r 0-0 -o /dev/null \
  "https://api.researchdata.se/dataset/2024-34/3/file/data/test_operational_readouts.csv"

total=0
while IFS=$'\t' read -r split file size sha url; do
  [ "$split" = "split" ] && continue
  [ -n "$split" ] || continue
  out="$DOWNLOAD_DIR/$file"
  if [ -f "$out" ]; then
    if check_file "$out" "$size" "$sha"; then
      echo "cache_hit $file bytes=$size"
      total=$((total + size))
      continue
    fi
    echo "cached $file failed validation; re-downloading"
    rm -f "$out"
  fi
  ok=0
  for attempt in 1 2 3; do
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    echo "[$(date -Is)] fetching $file (attempt $attempt) $url"
    if curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" -o "$out.part" "$url"; then
      if check_file "$out.part" "$size" "$sha"; then
        ok=1
        break
      fi
      echo "validation failed for $file; discarding partial"
      rm -f "$out.part"
    else
      echo "curl failed for $file (attempt $attempt); will resume"
      sleep 30
    fi
  done
  if [ "$ok" != 1 ]; then
    echo "FATAL: $file could not be fetched and validated" >&2
    exit 1
  fi
  mv "$out.part" "$out"
  echo "downloaded $file bytes=$size sha256=$sha"
  total=$((total + size))
done < "$SOURCES"

echo "total_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
