#!/usr/bin/env bash
# Download the 120 pinned NZ EMI FinalEnergyPrices ByMonth CSVs (quarterly
# months Jan/Apr/Jul/Oct, 199701..202610) from the Electricity Authority's
# public anonymous Azure blob container.
#
# Phase 1, per file: resumable curl into .part (stall-based abort, no
# --max-time), ETag check against the pinned container listing whenever a
# transfer happens, Content-Length check, then rename.
# Phase 2, per file: size, Content-MD5 (4 files carry one in the listing),
# SHA-256 record, and full semantic validation (exact header, exact prices
# in one profile per file: fixed 2-decimal, or the canonical trailing-zero-
# stripped CRLF form of the 2021 re-exports; dates inside the month, every day present with its
# DST-aware period count, (date, period) row order, unique POC per period).
# All files are fetched before validation so a validation failure reports
# every bad file at once and a repaired recipe does not need to re-fetch.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nz_emi_final_energy_nodal_price_cents_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PARSER="$RECIPE_DIR/scripts/emi_prices.py"
UA="openzl-public-datasets-nz-emi-prices-download/1.0"
EXPECTED_FILES=120
EXPECTED_BYTES=1210750784

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Tab is an IFS whitespace character, so `IFS=$'\t' read` would collapse the
# empty content_md5_b64 field; re-split each line on 0x1F instead.
split_row() { IFS=$'\x1f' read -r ym filename size md5b64 etag last_modified url <<< "${1//$'\t'/$'\x1f'}"; }

# ---------------------------------------------------------------- phase 1
count=0
bytes=0
while IFS= read -r line; do
  split_row "$line"
  [[ "$ym" != "year_month" ]] || continue
  if [[ ! "$ym" =~ ^(199[7-9]|20[0-2][0-9])(01|04|07|10)$ \
        || "$filename" != "${ym}_FinalEnergyPrices.csv" \
        || "$url" != "https://emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/DispatchAndPricing/FinalEnergyPrices/ByMonth/$filename" \
        || -z "$etag" || ! "$size" =~ ^[0-9]+$ ]]; then
    echo "malformed sources.tsv row for $ym: $line" >&2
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
printf 'year_month\tfilename\tsize_bytes\tcontent_md5_b64\tetag\tsha256\trow_count\tmin_cents\tmax_cents\tshare_gt_32767\tshare_gt_65535\n' > "$PLAN.tmp"
failed=()
while IFS= read -r line; do
  split_row "$line"
  [[ "$ym" != "year_month" ]] || continue
  target="$CSV_DIR/$filename"
  if ! report="$(python3 -I "$PARSER" validate --file "$target" --month "$ym" --size "$size" --content-md5 "$md5b64")"; then
    echo "validation failed for $filename" >&2
    failed+=("$filename")
    continue
  fi
  python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print("\t".join(sys.argv[2:] + [d["sha256"], str(d["row_count"]), str(d["min"]), str(d["max"]), str(d["share_gt_32767"]), str(d["share_gt_65535"])]))' \
    "$report" "$ym" "$filename" "$size" "$md5b64" "$etag" >> "$PLAN.tmp"
  echo "valid $filename $(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print("rows=%d min=%d max=%d gt32767=%.4f" % (d["row_count"], d["min"], d["max"], d["share_gt_32767"]))' "$report")"
done < "$SOURCES"

if (( ${#failed[@]} > 0 )); then
  echo "semantic validation failed for ${#failed[@]} file(s): ${failed[*]}" >&2
  echo "invalid files are kept in place for inspection; build.sh re-validates and will refuse them" >&2
  exit 1
fi
mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
