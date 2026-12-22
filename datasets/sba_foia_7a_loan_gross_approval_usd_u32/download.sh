#!/usr/bin/env bash
# Fetch the four SBA 7(a) FOIA loan CSVs (FY1991-FY1999, FY2000-FY2009,
# FY2010-FY2019, FY2020-Present) from data.sba.gov and validate each one.
#
# The files are renamed every quarter (..._asof_YYMMDD.csv). The current names
# are resolved from the dataset page; all four must share one as-of suffix.
# For the pinned release asof_260930 (as of 2026-09-30, closes FY2026) the
# exact Content-Length is enforced. Another release is accepted with a loud
# warning; build/verify then rely on the manifest totals to flag drift.
# The 504 files listed on the same page are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sba_foia_7a_loan_gross_approval_usd_u32"
PAGE_URL="https://data.sba.gov/dataset/7a-504-foia"
BASE_URL="https://data.sba.gov/sites/default/files/uploaded_resources"
PINNED_ASOF="260930"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# slot  first_fy  last_fy  pinned_size(asof_260930)
SLOTS=(
  "FY1991_FY1999 1991 1999 146535485"
  "FY2000_FY2009 2000 2009 318696252"
  "FY2010_FY2019 2010 2019 255300948"
  "FY2020_Present 2020 2026 188484797"
)

# Resolve the current as-of suffix from the dataset page (small HTML page).
page="$DOWNLOAD_DIR/.dataset_page.html"
curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
  --output "$page" "$PAGE_URL"
grep -q "U.S. Government Works" "$page" || { echo "FATAL: license text 'U.S. Government Works' not found on $PAGE_URL" >&2; exit 1; }
asofs="$(grep -oE 'FOIA_7a_FY[0-9]{4}_(FY[0-9]{4}|Present)_asof_[0-9]{6}\.csv' "$page" | sed -E 's/.*_asof_([0-9]{6})\.csv/\1/' | sort -u)"
n_asof="$(printf '%s\n' "$asofs" | grep -c . || true)"
if [ "$n_asof" != "1" ]; then
  echo "FATAL: expected one as-of suffix for the 7(a) files on $PAGE_URL, found: $(echo $asofs)" >&2
  exit 1
fi
ASOF="$asofs"
if [ "$ASOF" != "$PINNED_ASOF" ]; then
  echo "WARNING: upstream release is asof_$ASOF, recipe pinned asof_$PINNED_ASOF; sizes are not enforced and the manifest totals will need an update"
fi
echo "resolved as-of suffix: $ASOF"

# Liveness: one-byte range GET.
curl --fail --silent --show-error --location --max-time 60 --range 0-0 --output /dev/null \
  "$BASE_URL/FOIA_7a_FY2020_Present_asof_$ASOF.csv"

head_field() {  # head_field <headers-file> <lowercase-name> -> value from the last response block
  tr -d '\r' < "$1" | awk -v k="$2" 'tolower($1)==k":" {sub(/^[^:]*:[ ]*/,""); v=$0} END{print v}'
}

resolved="$DOWNLOAD_DIR/resolved_files.tsv.tmp"
observed="$DOWNLOAD_DIR/observed_resources.tsv.tmp"
printf 'slot\tfile\n' > "$resolved"
printf 'file\tsize_bytes\tsha256\tetag\tlast_modified\n' > "$observed"

for spec in "${SLOTS[@]}"; do
  read -r slot first_fy last_fy pinned_size <<< "$spec"
  name="FOIA_7a_${slot}_asof_${ASOF}.csv"
  url="$BASE_URL/$name"
  dest="$DOWNLOAD_DIR/$name"
  marker="$DOWNLOAD_DIR/.$name.validated"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$dest" "$dest.part" "$dest.part.etag" "$marker"; fi
  if [ -s "$dest" ] && [ -s "$marker" ] && [ "$(cut -f2 "$marker")" = "$(wc -c < "$dest" | tr -d ' ')" ]; then
    echo "cache_hit $(cat "$marker")"
  else
    if [ ! -s "$dest" ]; then
      hdr="$DOWNLOAD_DIR/.$name.headers"
      curl --fail --silent --show-error --location --head --max-time 60 \
        --retry 5 --retry-delay 5 --retry-all-errors --output /dev/null --dump-header "$hdr" "$url"
      etag="$(head_field "$hdr" etag)"
      length="$(head_field "$hdr" content-length)"
      lastmod="$(head_field "$hdr" last-modified)"
      rm -f "$hdr"
      case "$length" in ''|*[!0-9]*) echo "FATAL: no Content-Length for $url" >&2; exit 1 ;; esac
      if [ "$ASOF" = "$PINNED_ASOF" ] && [ "$length" != "$pinned_size" ]; then
        echo "FATAL: $name Content-Length $length != pinned $pinned_size" >&2
        exit 1
      fi
      # Never resume a partial file from a different upstream object.
      if [ -s "$dest.part" ] && [ "$(cat "$dest.part.etag" 2>/dev/null)" != "$etag" ]; then
        echo "upstream ETag changed for $name; discarding partial file"
        rm -f "$dest.part"
      fi
      printf '%s' "$etag" > "$dest.part.etag"
      echo "downloading $name expected_bytes=$length etag=$etag last_modified=$lastmod"
      curl --fail --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --silent --show-error \
        --output "$dest.part" "$url"
      got="$(wc -c < "$dest.part" | tr -d ' ')"
      if [ "$got" != "$length" ]; then
        echo "FATAL: $name size $got != announced Content-Length $length" >&2
        exit 1
      fi
      mv "$dest.part" "$dest"
      rm -f "$dest.part.etag"
      printf '%s\t%s\n' "$etag" "$lastmod" > "$DOWNLOAD_DIR/.$name.etag"
    fi
    # Semantic validation: exact 42-column header, 42 fields per record,
    # Program '7A', ApprovalFY inside the slot range, every FY present,
    # GrossApproval parseable, >= 100,000 rows.
    if ! python3 -I "$RECIPE_DIR/scripts/sba.py" validate --file "$dest" --first-fy "$first_fy" --last-fy "$last_fy"; then
      mv -f "$dest" "$dest.rejected"
      rm -f "$DOWNLOAD_DIR/.$name.etag"
      echo "FATAL: $name failed validation (moved to $name.rejected)" >&2
      exit 1
    fi
    size="$(wc -c < "$dest" | tr -d ' ')"
    sha="$(sha256sum "$dest" | cut -d' ' -f1)"
    meta="$(cat "$DOWNLOAD_DIR/.$name.etag" 2>/dev/null || printf 'unknown\tunknown')"
    printf '%s\t%s\t%s\t%s\n' "$name" "$size" "$sha" "$meta" > "$marker"
    echo "observed $(cat "$marker")"
  fi
  printf '%s\t%s\n' "$slot" "$name" >> "$resolved"
  cat "$marker" >> "$observed"
done

mv "$resolved" "$DOWNLOAD_DIR/resolved_files.tsv"
mv "$observed" "$DOWNLOAD_DIR/observed_resources.tsv"
total="$(awk -F'\t' 'NR>1{s+=$2} END{print s}' "$DOWNLOAD_DIR/observed_resources.tsv")"
echo "[$(date -Is)] download done dataset=$DATASET_ID asof=$ASOF files=${#SLOTS[@]} bytes=$total"
