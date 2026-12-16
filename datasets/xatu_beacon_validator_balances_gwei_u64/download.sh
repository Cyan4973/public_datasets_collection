#!/usr/bin/env bash
# Footer-driven range projection of 72 pinned Xatu canonical_beacon_validators hourly
# parquet exports (one per month, 2021-01 .. 2026-12; see months.tsv / discover.sh).
# Whole files are NEVER fetched. Per month:
#   1. range-GET the exact parquet footer; require the pinned file size (Content-Range),
#      the pinned ETag and the pinned footer sha256 (re-exported files are rejected)
#   2. parse the footer; re-derive target epoch + row groups from the epoch column
#      statistics and require them to equal the pinned plan
#   3. range-GET only the epoch, index and balance column chunks of those row groups
#      (never meta_client_* / geo / any other column)
#   4. decode every fetched chunk (ZSTD pages) and require row count, null count and
#      min/max to equal the footer metadata
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_beacon_validator_balances_gwei_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MONTHS="$RECIPE_DIR/months.tsv"
PY="$RECIPE_DIR/scripts/xatu_balances.py"
BASE="https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_validators"
UA="openzl-public-datasets-xatu-validator-balances/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -c 'import compression.zstd' 2>/dev/null || { echo "ERROR: python3 >= 3.14 with compression.zstd is required" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/selftest_xpq.py"

range_get() {  # url first last dest headers
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" -r "$2-$3" -D "$5" --output "$4" "$1"
}

months=0
fetched=0
while IFS=$'\t' read -r -u 3 month path size etag lastmod flen fsha nrg rows epoch rgs cbytes; do
  case "$month" in ''|'#'*) continue ;; esac
  url="$BASE/$path.parquet"
  dir="$DOWNLOAD_DIR/$month"
  mkdir -p "$dir"
  footer="$dir/footer.bin"
  if [ -f "$footer" ] && [ "$(sha256sum "$footer" | cut -d' ' -f1)" = "$fsha" ]; then
    :
  else
    rm -f "$footer" "$footer.part"
    range_get "$url" "$((size - flen))" "$((size - 1))" "$footer.part" "$dir/footer.hdr"
    total="$(tr -d '\r' < "$dir/footer.hdr" | awk 'tolower($1)=="content-range:" {split($3,a,"/"); print a[2]}' | tail -1)"
    got_etag="$(tr -d '\r' < "$dir/footer.hdr" | awk 'tolower($1)=="etag:" {print $2}' | tail -1 | tr -d '"')"
    if [ "$total" != "$size" ]; then
      echo "ERROR: $month $path size $total != pinned $size (file re-exported?)" >&2; rm -f "$footer.part"; exit 1
    fi
    if [ "$got_etag" != "$etag" ]; then
      echo "ERROR: $month $path ETag $got_etag != pinned $etag (file re-exported?)" >&2; rm -f "$footer.part"; exit 1
    fi
    if [ "$(sha256sum "$footer.part" | cut -d' ' -f1)" != "$fsha" ]; then
      echo "ERROR: $month footer sha256 differs from the pin" >&2; rm -f "$footer.part"; exit 1
    fi
    mv "$footer.part" "$footer"
    fetched=$((fetched + flen))
  fi
  plan="$(python3 -I -B "$PY" plan "$footer" "$size")"
  python3 -I -c '
import json, sys
p = json.loads(sys.argv[1])
want = (int(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
got = (p["target_epoch"], ",".join(map(str, p["row_groups"])), p["chunk_bytes"])
if got != want:
    raise SystemExit(f"plan {got} != pinned {want}")
for r in p["ranges"]:
    print(r["rg"], r["column"], r["start"], r["end"])
' "$plan" "$epoch" "$rgs" "$cbytes" > "$dir/ranges.txt"
  while read -r rg col start end; do
    dest="$(printf '%s/rg%02d_%s.bin' "$dir" "$rg" "$col")"
    want=$((end - start))
    if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" -eq "$want" ]; then continue; fi
    rm -f "$dest" "$dest.part"
    range_get "$url" "$start" "$((end - 1))" "$dest.part" "$dest.hdr"
    got_etag="$(tr -d '\r' < "$dest.hdr" | awk 'tolower($1)=="etag:" {print $2}' | tail -1 | tr -d '"')"
    if [ "$got_etag" != "$etag" ] || [ "$(stat -c %s "$dest.part")" -ne "$want" ]; then
      echo "ERROR: $month rg$rg $col: ETag/length mismatch ($got_etag, $(stat -c %s "$dest.part") of $want)" >&2
      rm -f "$dest.part"; exit 1
    fi
    rm -f "$dest.hdr"
    mv "$dest.part" "$dest"
    fetched=$((fetched + want))
  done < "$dir/ranges.txt"
  if ! python3 -I -B "$PY" check --months "$MONTHS" --month "$month" --month-dir "$dir"; then
    echo "ERROR: $month chunks failed semantic validation; removing them" >&2
    rm -f "$dir"/rg*_*.bin
    exit 1
  fi
  months=$((months + 1))
done 3< "$MONTHS"

if [ "$months" -ne 72 ]; then
  echo "ERROR: expected 72 pinned months, processed $months" >&2; exit 1
fi
du_bytes="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID months=$months fetched_this_run=$fetched on_disk=$du_bytes"
