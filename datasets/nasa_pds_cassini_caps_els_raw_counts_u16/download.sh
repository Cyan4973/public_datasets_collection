#!/usr/bin/env bash
# Download the 90 pinned Cassini CAPS ELS uncalibrated products listed in
# products.tsv (one Saturn-orbit 6-hour product per calendar month,
# 2004-05 .. 2012-06) from NASA PDS PPI, volume COCAPS_9001
# (CO-E_J_S_SW-CAPS-2-UNCALIBRATED-V1.0), plus each product's detached label,
# the ELS_U<n>.FMT of its day directory, and two small volume documents.
#
# Validation per product (scripts/validate_product.py): pinned size
# (= ROWS x 40), pinned MD5 (also equal to the label MD5_CHECKSUM), label
# structure, FMT column layout, COLLAPSE_FLAG==3 share >= 95 %, value ranges
# and >= 50,000 kept rows. Any failure is fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_cassini_caps_els_raw_counts_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR/doc"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

VOL="https://pds-ppi.igpp.ucla.edu/data/CO-E_J_S_SW-CAPS-2-UNCALIBRATED-V1.0"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
PRODUCTS="$RECIPE_DIR/products.tsv"
EXPECTED=90

n="$(tail -n +2 "$PRODUCTS" | grep -c .)"
[ "$n" -eq "$EXPECTED" ] || { echo "FATAL: products.tsv has $n rows, expected $EXPECTED"; exit 1; }

small_get() {  # url out
  local url="$1" out="$2"
  if [ ! -s "$out" ]; then
    curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 -A "$UA" -o "$out.part" "$url"
    mv "$out.part" "$out"
  fi
}

# Volume documents (provenance / rights / fill-value definition).
small_get "$VOL/AAREADME.TXT" "$DL_DIR/doc/AAREADME.TXT"
small_get "$VOL/CATALOG/CO_CAPS_UNCALIBRATED_DS.CAT" "$DL_DIR/doc/CO_CAPS_UNCALIBRATED_DS.CAT"
grep -q "may be" "$DL_DIR/doc/AAREADME.TXT" || { echo "FATAL: AAREADME.TXT unexpected content"; exit 1; }
grep -q "semi-logarithmic" "$DL_DIR/doc/CO_CAPS_UNCALIBRATED_DS.CAT" || { echo "FATAL: DS catalog unexpected content"; exit 1; }

ok=0
total=0
while IFS=$'\t' read -r month pid dir rows size md5 start target; do
  [ "$month" = "month" ] && continue
  ver="${pid##*_}"
  pdir="$DL_DIR/$pid"
  mkdir -p "$pdir"
  base="$VOL$dir/$pid"
  small_get "$base.LBL" "$pdir/$pid.LBL"
  small_get "$VOL$dir/ELS_$ver.FMT" "$pdir/ELS_$ver.FMT"
  dat="$pdir/$pid.DAT"
  if [ -s "$dat" ] && [ "$(stat -c %s "$dat")" = "$size" ] && \
     python3 -I -B "$RECIPE_DIR/scripts/validate_product.py" "$dat" "$pdir/$pid.LBL" "$pdir/ELS_$ver.FMT" "$pid" "$rows" "$size" "$md5" >/dev/null; then
    echo "cache_hit $pid"
    ok=$((ok + 1)); total=$((total + size))
    continue
  fi
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 -sS -A "$UA" -o "$dat.part" "$base.DAT"; then
      break
    fi
    [ "$attempt" -ge 4 ] && { echo "FATAL: download failed $pid"; exit 1; }
    # A failed resume (e.g. HTTP 416 on an over-long partial) restarts cleanly.
    if [ -f "$dat.part" ] && [ "$(stat -c %s "$dat.part")" -ge "$size" ]; then rm -f "$dat.part"; fi
    sleep 20
  done
  if ! python3 -I -B "$RECIPE_DIR/scripts/validate_product.py" "$dat.part" "$pdir/$pid.LBL" "$pdir/ELS_$ver.FMT" "$pid" "$rows" "$size" "$md5"; then
    rm -f "$dat.part"
    echo "FATAL: $pid failed validation"; exit 1
  fi
  mv "$dat.part" "$dat"
  echo "downloaded month=$month $pid bytes=$size md5=$md5"
  ok=$((ok + 1)); total=$((total + size))
done < "$PRODUCTS"

[ "$ok" -eq "$EXPECTED" ] || { echo "FATAL: only $ok/$EXPECTED products valid"; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$ok dat_bytes=$total"
