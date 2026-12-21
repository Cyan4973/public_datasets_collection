#!/usr/bin/env bash
# Download the 170 pinned NZ EMI Metered_data/Reactive_power monthly CSVs
# (201210..202611, the all-'N' Flow_Direction era) from the public anonymous
# Azure blob container of the Electricity Authority.
#
# Per file: resumable curl into .part (stall-based abort, no --max-time),
# Content-Length check, ETag check against the pinned container listing
# (when a transfer happens), Content-MD5 check for the 81 files whose listing
# carries one, then a full semantic validation (header, kVArh unit, 'N' flow,
# whole-number TP cells, DST-aware period counts) before the file is accepted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nz_emi_metered_reactive_power_net_kvarh_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PARSER="$RECIPE_DIR/scripts/emi_reactive.py"
UA="openzl-public-datasets-nz-emi-reactive-download/1.0"
EXPECTED_FILES=170
EXPECTED_BYTES=389458951

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'year_month\tfilename\tsize_bytes\tcontent_md5_b64\tetag\tsha256\trow_count\tvalue_count\n' > "$PLAN.tmp"

count=0
bytes=0
# Tab is an IFS *whitespace* character, so `IFS=$'\t' read` would collapse the
# empty content_md5_b64 field (no listing MD5 for 201808.. files) and shift
# every later field. Re-split each line on a non-whitespace separator (0x1F)
# so empty fields are preserved.
while IFS= read -r line; do
  IFS=$'\x1f' read -r ym filename size md5b64 etag last_modified url <<< "${line//$'\t'/$'\x1f'}"
  [[ "$ym" != "year_month" ]] || continue
  if [[ ! "$url" =~ ^https://emidatasets\.blob\.core\.windows\.net/publicdata/.*/${filename}$ || -z "$etag" || ! "$size" =~ ^[0-9]+$ ]]; then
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
  # Size, Content-MD5 (when pinned) and full semantic validation.
  if ! report="$(python3 -I "$PARSER" validate --file "$target" --month "$ym" --size "$size" --content-md5 "$md5b64")"; then
    echo "validation failed for $filename; removing it" >&2
    mv "$target" "$target.rejected"
    exit 1
  fi
  read -r sha rows vals < <(python3 -I -c 'import json,sys; d=json.loads(sys.argv[1]); print(d["sha256"], d["row_count"], d["value_count"])' "$report")
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$ym" "$filename" "$size" "$md5b64" "$etag" "$sha" "$rows" "$vals" >> "$PLAN.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
