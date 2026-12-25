#!/usr/bin/env bash
# Download the 768 pinned NOAA NHC ATCF a-deck storm files (Atlantic "aal" and
# eastern North Pacific "aep", storm numbers 01-49, seasons 2005-2025;
# 565,070,251 bytes of .dat.gz in total) from
# https://ftp.nhc.noaa.gov/atcf/archive/<year>/ into $DATA_DIR/downloads/<id>/.
#
# The file list comes from the per-year directory listings (see discover.sh)
# and is pinned in sources.tsv with the exact Content-Length (and SHA-256 once
# recorded). download.sh re-reads the 21 listings and fails if a pinned file
# has disappeared; new AL/EP files that are not pinned are logged and ignored.
# Every file must match its pinned size (and SHA-256 when pinned), be a valid
# gzip stream, and decompress to an ATCF a-deck whose first record carries the
# file's basin and storm number and a DTG in the file's season, with >= 90 % of
# its lines parsing as a-deck records (scripts/atcf.py check). Anything else is
# rejected and removed. The check is integrity only: VMAX range anomalies inside
# an otherwise valid a-deck (e.g. COAL 860 kt in aal082006) are left to build.sh. Transfers resume (.part + curl -C -) and are bounded by
# a stall timeout, not a total time limit.
#
# Not fetched: invest (90-99), test (80-89) and internal (50-79) numbers
# (aal822005, aal862005, aal502011), b-/e-/f-decks, other basins (CP), and the
# invests/ messages/ tcvitals/ subdirectories.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhc_atcf_adeck_tc_forecast_aid_vmax_knots_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/atcf.py"
BASE="https://ftp.nhc.noaa.gov/atcf/archive"
EXPECTED_FILES=768
EXPECTED_BYTES=565070251
UA="openzl-public-datasets-nhc-atcf-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR/listings"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$CHECKER" selftest

awk -F'\t' 'NF != 5 { print "sources.tsv line " NR ": " NF " fields (want 5)"; bad=1 }
  { for (i = 1; i <= NF; i++) if ($i == "") { print "sources.tsv line " NR ": empty field " i; bad=1 } }
  END { exit bad }' "$SOURCES" >&2 || { echo "malformed sources.tsv" >&2; exit 1; }

# Liveness: one-byte range GET on the first pinned file.
first="$(awk -F'\t' 'NR==2{print $1 "/" $2}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$BASE/$first")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$BASE/$first" >&2; exit 1; }
echo "liveness ok http=$code"

# Per-year listings: every pinned file must still be listed.
for year in $(awk -F'\t' 'NR>1{print $1}' "$SOURCES" | sort -u); do
  lst="$LOG_DIR/listings/$year.html"
  curl --globoff --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
    --user-agent "$UA" --output "$lst" "$BASE/$year/"
  grep -q "Index of /atcf/archive/$year" "$lst" || { echo "unexpected listing for $year" >&2; exit 1; }
  listed="$(grep -oE "href=\"a(al|ep)[0-4][0-9]$year\.dat\.gz\"" "$lst" | sed 's/href="//;s/"//' | sort -u)"
  pinned="$(awk -F'\t' -v y="$year" '$1==y{print $2}' "$SOURCES" | sort -u)"
  missing="$(comm -13 <(echo "$listed") <(echo "$pinned"))"
  [[ -z "$missing" ]] || { echo "pinned files no longer listed for $year: $missing" >&2; exit 1; }
  new="$(comm -23 <(echo "$listed") <(echo "$pinned"))"
  [[ -z "$new" ]] || echo "note: unpinned AL/EP files now listed for $year (ignored): $(echo $new)"
done
echo "listings ok"

valid_local() {  # target name size sha256-or-dash
  local target="$1" name="$2" size="$3" sha="$4"
  [[ -f "$target" ]] || return 1
  [[ "$(stat -c %s "$target")" = "$size" ]] || return 1
  if [[ "$sha" != "-" ]]; then [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]] || return 1; fi
  gzip -t "$target" 2>/dev/null || return 1
  python3 -I "$CHECKER" check "$target" --name "$name" >/dev/null || return 1
  return 0
}

fetch() {  # url target name size sha256-or-dash
  local url="$1" target="$2" name="$3" size="$4" sha="$5"
  local part="$target.part" ok=0 attempt got
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 50000000 \
        --user-agent "$UA" --output "$part" "$url" \
        || { echo "curl failed attempt=$attempt url=$url" >&2; sleep 10; continue; }
    fi
    got="$(stat -c %s "$part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch $url got=$got want=$size" >&2
      (( got > size )) && rm -f "$part"
      continue
    fi
    if [[ "$sha" != "-" ]]; then
      got="$(sha256sum "$part" | awk '{print $1}')"
      if [[ "$got" != "$sha" ]]; then echo "sha256 mismatch $url got=$got want=$sha" >&2; rm -f "$part"; continue; fi
    fi
    if ! gzip -t "$part" 2>/dev/null; then echo "not a valid gzip stream: $url" >&2; rm -f "$part"; continue; fi
    if ! python3 -I "$CHECKER" check "$part" --name "$name" >/dev/null; then
      echo "semantic check failed $url" >&2; rm -f "$part"; continue
    fi
    mv "$part" "$target"
    ok=1
    break
  done
  (( ok == 1 )) || { echo "giving up on $url" >&2; exit 1; }
}

count=0
bytes=0
fetched=0
realized="$LOG_DIR/sha256_realized.tsv"
printf 'year\tfile_name\tsize_bytes\tsha256\n' > "$realized.tmp"
while IFS=$'\t' read -r year name size last_modified sha; do
  [[ "$year" != "year" ]] || continue
  [[ "$size" =~ ^[0-9]+$ ]] || { echo "bad size for $name: $size" >&2; exit 1; }
  [[ "$sha" = "-" || "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "bad sha256 for $name: $sha" >&2; exit 1; }
  target="$DOWNLOAD_DIR/$name"
  if valid_local "$target" "$name" "$size" "$sha"; then
    :
  else
    rm -f "$target"
    echo "fetching $year/$name ($size bytes, last-modified $last_modified)"
    fetch "$BASE/$year/$name" "$target" "$name" "$size" "$sha"
    fetched=$((fetched + 1))
  fi
  got_sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\n' "$year" "$name" "$size" "$got_sha" >> "$realized.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  if (( count % 50 == 0 )); then echo "progress files=$count bytes=$bytes fetched_this_run=$fetched"; fi
done < "$SOURCES"
mv "$realized.tmp" "$realized"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -type f ! -name 'a*.dat.gz' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $DOWNLOAD_DIR" >&2; find "$DOWNLOAD_DIR" -type f ! -name 'a*.dat.gz' >&2; exit 1; }
echo "realized sha256 ledger: $realized"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
