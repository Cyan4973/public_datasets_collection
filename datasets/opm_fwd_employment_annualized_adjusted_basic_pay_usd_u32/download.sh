#!/usr/bin/env bash
# Download the pinned inputs of opm_fwd_employment_annualized_adjusted_basic_pay_usd_u32:
#   * evidence: the data.opm.gov Data Downloads and API Access pages (open-access /
#     no-PII / no-authentication statements) and the FWD Data Dictionary (field
#     definition), each validated for the quoted text
#   * the employment file listing https://data.opm.gov/api/v1/files/employment; every
#     pinned snapshot in resources.tsv must still be the API's current version with the
#     pinned filename, version and publishDate (otherwise fail: re-run scripts/discover.py)
#   * for each of the 22 pinned September snapshots (2005-2026) of
#     https://data.opm.gov/api/v1/files/employment/<YYYY>/09/<version>/download:
#       - the parquet footer (HTTP range: last footer_len+8 bytes), checked against the
#         pinned SHA-256
#       - only the annualized_adjusted_basic_pay column chunk of every row group (byte
#         ranges re-derived by column name from the footer and checked against the pins)
#     The 25-76 MB parquet files are never fetched whole (~62 MB of ranges in total).
#     HEAD returns 404 on this API, so every request is a ranged GET; each response
#     must carry the pinned object size (Content-Range total) and the pinned
#     Content-Disposition filename. Each snapshot is then fully decoded and validated
#     (scripts/opm_pay.py check-file: footer statistics null_count, token grammar,
#     uint32 range, non-degenerate) before it is marked complete; the chunk SHA-256s are
#     recorded in <snapshot>/check.json. Re-runs skip completed snapshots.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opm_fwd_employment_annualized_adjusted_basic_pay_usd_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
API="https://data.opm.gov/api/v1/files/employment"
UA="openzl-public-datasets-opm-fwd/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/opm_pay.py"

mkdir -p "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "ERROR: the zstd command-line tool is required"; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/selftest_opmpq.py"

# ---- evidence and listing (small files) ---------------------------------------------
fetch_small() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
EV="$DOWNLOAD_DIR/evidence"
fetch_small "https://data.opm.gov/get-data/data-downloads" "$EV/data-downloads.html"
fetch_small "https://data.opm.gov/get-data/api-access" "$EV/api-access.html"
fetch_small "https://data.opm.gov/FWD%20Data%20Dictionary.xlsx" "$EV/fwd_data_dictionary.xlsx"
$PY check-evidence "$EV/data-downloads.html" "$EV/api-access.html" "$EV/fwd_data_dictionary.xlsx"
fetch_small "$API" "$DOWNLOAD_DIR/employment_listing.json"
$PY check-listing "$RESOURCES_TSV" "$DOWNLOAD_DIR/employment_listing.json"

# ---- ranged GET with object-size and filename pinning --------------------------------
range_get() {  # url range dest expected_len object_size filename
  local url="$1" rng="$2" dest="$3" len="$4" osize="$5" fname="$6" hdr="$3.hdr"
  rm -f "$dest.part" "$hdr"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((len + 1)) \
    --range "$rng" --user-agent "$UA" --dump-header "$hdr" --output "$dest.part" "$url"
  local got_total got_len got_name
  got_total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1 | sed 's#.*/##')"
  got_name="$(tr -d '\r' < "$hdr" | grep -i '^content-disposition:' | tail -n 1 | sed -n 's/.*filename="\([^"]*\)".*/\1/p')"
  got_len="$(wc -c < "$dest.part")"
  rm -f "$hdr"
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_name" != "$fname.parquet" ]; then
    echo "ERROR: $url served '$got_name', expected '$fname.parquet'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- per-snapshot footer + pay column chunks -----------------------------------------
files=0
bytes=0
while IFS=$'\t' read -r year month version filename pdate size flen fsha nrows nrg chunks nulls; do
  case "$year" in ''|'#'*) continue ;; esac
  files=$((files + 1))
  fdir="$DOWNLOAD_DIR/$filename"
  mark="$fdir/.complete"
  stamp="$filename $pdate $size $fsha $chunks"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$fdir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ] && [ -f "$fdir/check.json" ]; then
    echo "cache_hit $filename"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$fdir"
  url="$API/$year/$month/$version/download"
  footer="$fdir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$size" "$filename"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $filename footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  plan="$($PY plan "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$filename")"
  n=0
  while IFS=$'\t' read -r name start end len; do
    dest="$fdir/$name"
    bytes=$((bytes + len))
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" = "$len" ]; then continue; fi
    range_get "$url" "$start-$end" "$dest" "$len" "$size" "$filename"
    n=$((n + 1))
  done <<< "$plan"
  if ! $PY check-file "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$filename"; then
    echo "ERROR: $filename failed decode validation; removing its column chunks"
    find "$fdir" -name 'pay_rg*.bin' -delete
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] snapshot=$filename fetched_chunks=$n"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID snapshots=$files chunk_bytes_checked_this_run=$bytes"
