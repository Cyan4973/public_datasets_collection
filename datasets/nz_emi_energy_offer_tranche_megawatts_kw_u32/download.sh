#!/usr/bin/env bash
# Download the 118 pinned NZ EMI BidsAndOffers/Offers daily CSVs for the
# first day of every month 2013-01..2022-10 from the Electricity Authority's
# public anonymous Azure blob container.
#
# Phase 1, per file: resumable curl into .part (stall-based abort, no
# --max-time), ETag check against the pinned container listing whenever a
# transfer happens, Content-Length check, then rename.
# Phase 2, per file: full semantic validation (size, exact 21-column header,
# TradingDate, product vocabulary, exact non-negative 3-decimal Megawatts on
# every Energy/Injection row, tranche 1..5, Y/N latest flag, DST-aware period
# coverage, unique offer keys) and a SHA-256 record in download_plan.tsv.
# All files are fetched before validation so one run reports every bad file.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nz_emi_energy_offer_tranche_megawatts_kw_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PARSER="$RECIPE_DIR/scripts/emi_offers.py"
UA="openzl-public-datasets-nz-emi-offers-download/1.0"
URL_PREFIX="https://emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/BidsAndOffers/Offers"
EXPECTED_FILES=118
EXPECTED_BYTES=2211842375

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# ---------------------------------------------------------------- phase 1
count=0
bytes=0
while IFS=$'\t' read -r tdate filename size etag last_modified url; do
  [[ "$tdate" != "trading_date" ]] || continue
  if [[ ! "$tdate" =~ ^(201[3-9]|202[0-2])(0[1-9]|1[0-2])01$ \
        || "$filename" != "${tdate}_Offers.csv" \
        || "$url" != "$URL_PREFIX/${tdate:0:4}/$filename" \
        || ! "$etag" =~ ^0x[0-9A-F]+$ || ! "$size" =~ ^[0-9]+$ ]]; then
    echo "malformed sources.tsv row for $tdate" >&2
    exit 1
  fi
  target="$CSV_DIR/$filename"
  part="$target.part"
  hdr="$target.headers"
  if [[ -f "$target" && "$(stat -c %s "$target")" != "$size" ]]; then
    echo "discarding wrong-size cached file $filename"
    rm -f "$target"
  fi
  if [[ ! -f "$target" ]]; then
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
      rm -f "$part"
    fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" != "$size" ]]; then
      echo "fetch $filename bytes=$size"
      curl --globoff --fail --silent --show-error --location \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
        --user-agent "$UA" --dump-header "$hdr" --output "$part" "$url"
      got_etag="$(tr -d '\r' < "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
      if [[ -n "$got_etag" && "$got_etag" != "$etag" ]]; then
        echo "ETag mismatch $filename: got $got_etag pinned $etag (upstream revised?)" >&2
        rm -f "$part"
        exit 1
      fi
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size" ]]; then
      echo "size mismatch $filename: got $actual pinned $size" >&2
      exit 1
    fi
    mv "$part" "$target"
    rm -f "$hdr"
  else
    echo "cache_hit $filename"
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
echo "[$(date -Is)] fetch phase done files=$count bytes=$bytes"

# ---------------------------------------------------------------- phase 2
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'trading_date\tfilename\tsize_bytes\tetag\tsha256\trow_count\tenergy_row_count\tmax_kw\tshare_gt_65535\n' > "$PLAN.tmp"
failed=()
while IFS=$'\t' read -r tdate filename size etag last_modified url; do
  [[ "$tdate" != "trading_date" ]] || continue
  target="$CSV_DIR/$filename"
  if ! report="$(python3 -I "$PARSER" validate --file "$target" --size "$size")"; then
    echo "validation failed for $filename" >&2
    failed+=("$filename")
    continue
  fi
  python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print("\t".join(sys.argv[2:] + [d["sha256"], str(d["row_count"]), str(d["energy_row_count"]), str(d["max"]), str(d["share_gt_65535"])]))' \
    "$report" "$tdate" "$filename" "$size" "$etag" >> "$PLAN.tmp"
  echo "valid $filename $(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print("rows=%d energy=%d max_kw=%d gt65535=%.4f zero=%.4f inversions=%d" % (d["row_count"], d["energy_row_count"], d["max"], d["share_gt_65535"], d["zero_count"] / d["energy_row_count"], d["file_order_inversions"]))' "$report")"
done < "$SOURCES"

if (( ${#failed[@]} > 0 )); then
  echo "semantic validation failed for ${#failed[@]} file(s): ${failed[*]}" >&2
  echo "invalid files are kept in place for inspection; build.sh re-validates and will refuse them" >&2
  exit 1
fi
mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
