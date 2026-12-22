#!/usr/bin/env bash
# Download the 15 pinned EIA-923 annual final-release archives (2011-2025).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eia923_generation_fuel_monthly_total_mmbtu_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
# EIA's edge returns 403 for custom User-Agent strings; curl's default UA is accepted.
EXPECTED_FILES=15
EXPECTED_BYTES=317264525

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

check_zip() {
  # Semantic check: a readable ZIP whose single Schedules 2-5 xlsx member has the pinned name, size and CRC32.
  python3 -I - "$1" "$2" "$3" "$4" <<'PY'
import sys, zipfile
path, member, crc, size = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
z = zipfile.ZipFile(path)
names = [n for n in z.namelist() if "Schedules_2_3_4_5" in n]
if names != [member]:
    sys.exit(f"unexpected Schedules 2-5 members {names}")
info = z.getinfo(member)
if "%08x" % info.CRC != crc or info.file_size != size:
    sys.exit("inner member CRC32/size differ from pin")
PY
}

count=0
total=0
while IFS=$'\t' read -r year url size_bytes sha256 inner_member inner_crc32 inner_size; do
  [[ "$year" != "year" ]] || continue
  target="$DOWNLOAD_DIR/f923_${year}.zip"
  part="$target.part"
  if [[ -f "$target" ]] && [[ "$(stat -c %s "$target")" = "$size_bytes" ]] \
     && [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha256" ]]; then
    echo "cache_hit year=$year bytes=$size_bytes"
  else
    rm -f "$target"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size_bytes )); then
      echo "discarding oversized partial year=$year"
      rm -f "$part"
    fi
    if [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size_bytes )); then
      echo "fetch year=$year bytes=$size_bytes url=$url"
      curl --fail --location --silent --show-error --globoff \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --output "$part" "$url"
    fi
    actual_size="$(stat -c %s "$part")"
    if [[ "$actual_size" != "$size_bytes" ]]; then
      echo "size mismatch year=$year expected=$size_bytes actual=$actual_size (rerun to resume)" >&2
      exit 1
    fi
    actual_sha="$(sha256sum "$part" | awk '{print $1}')"
    if [[ "$actual_sha" != "$sha256" ]]; then
      echo "sha256 mismatch year=$year expected=$sha256 actual=$actual_sha; upstream archive revised?" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
  fi
  check_zip "$target" "$inner_member" "$inner_crc32" "$inner_size" || {
    echo "invalid archive payload year=$year" >&2
    exit 1
  }
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected total bytes $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
