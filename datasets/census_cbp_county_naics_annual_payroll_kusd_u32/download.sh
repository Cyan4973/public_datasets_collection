#!/usr/bin/env bash
# Fetch the 26 pinned NAICS-era (1998-2023) Census County Business Patterns
# county zips cbpYYco.zip (387,401,664 bytes total) with resumable curl, then
# validate each: exact size, single pinned member name, member size/CRC32
# (central directory and a full inflate), exact pinned CSV header, and a
# semantic parse of every row under the recipe's missing-value policy.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="census_cbp_county_naics_annual_payroll_kusd_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

RES="$RECIPE_DIR/scripts/resources.tsv"
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
total=0
while IFS=$'\t' read -r -u 3 year url size member _csz _usz _crc _hdr; do
  [[ "$year" == "year" ]] && continue
  name="cbp${year:2:2}co.zip"
  target="$DL_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "cache_hit $name"
  else
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      echo "oversized partial $target.part; discarding"
      rm -f "$target.part"
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" != "$size" ]]; then
      echo "fetch $url -> $target.part (resumable)"
      if ! curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 -o "$target.part" "$url"; then
        echo "curl failed for $url; partial kept for resume" >&2
        exit 1
      fi
    fi
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size" >&2
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  python3 -I "$RECIPE_DIR/scripts/cbp.py" validate --zip "$target" --year "$year"
  total=$((total + size))
done 3< "$RES"

(cd "$DL_DIR" && sha256sum cbp??co.zip > SHA256SUMS)
echo "sha256 of downloaded zips (Census publishes none; size + member CRC32 are pinned):"
cat "$DL_DIR/SHA256SUMS"
if [[ "$total" != "387401664" ]]; then
  echo "total bytes $total != 387401664" >&2
  exit 1
fi
echo "[$(date -Is)] download done bytes=$total"
