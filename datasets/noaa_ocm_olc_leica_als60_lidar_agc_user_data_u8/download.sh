#!/usr/bin/env bash
# Fetch, for each of the 72 pinned NOAA OCM COPC tiles listed in sources.tsv
# (36 from Digital Coast dataset 8788, 2011 USFS/EPA Blue River; 18 each from
# dataset 6311 Delivery_1 and Delivery_2, 2013 DOGAMI/OLC Clackamol; both
# flown by Watershed Sciences with a Leica ALS60 Phase II):
#   prefixes/<id>.copc.laz.prefix  bytes 0 .. prefix_bytes-1 (LAS header, VLRs,
#                                  chunk table pointer, the leading whole COPC
#                                  chunks holding >= 1,250,000 points)
#   tails/<id>.copc.laz.tail       bytes table_offset .. end (LASzip chunk table
#                                  + EVLRs)
# plus the two project ISO metadata XML files (sensor lineage).
# Before fetching, an HTTP HEAD must return the pinned Content-Length and
# S3 ETag (object identity). Range GETs only (206 required); prefixes resume
# from the bytes already on disk, stall-bounded (no --max-time). Each tile is
# validated structurally (scripts/check_payload.py light), then every prefix
# is fully decoded in parallel and its User Data bytes must look like Leica
# AGC codes (scripts/check_payload.py decode: all codes 100..220, <= 64
# distinct), so a zero/255-filled flightline, a 0/1 flag byte or a beamlet ID
# cannot slip in.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ocm_olc_leica_als60_lidar_agc_user_data_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-noaa-ocm-als60-agc/1.0"
BUCKET="https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com"
EXPECTED_TILES=72
EXPECTED_PREFIX_BYTES=653007875
EXPECTED_TAIL_BYTES=1656820
JOBS="${JOBS:-0}"
if [[ "$JOBS" = "0" ]]; then
  JOBS="$(nproc 2>/dev/null || echo 4)"
  (( JOBS > 72 )) && JOBS=72
fi

mkdir -p "$DOWNLOAD_DIR/prefixes" "$DOWNLOAD_DIR/tails" "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# fetch_range URL START END TARGET: bytes START..END (inclusive) into TARGET,
# resuming from TARGET.part. Each attempt asks for the missing remainder and
# appends what arrived; a non-206 answer (server ignoring Range) aborts.
fetch_range() {
  local url="$1" start="$2" end="$3" target="$4"
  local need=$((end - start + 1)) part="$target.part" have code attempt
  for attempt in $(seq 1 20); do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > need )); then rm -f "$part"; have=0; fi
    if (( have == need )); then mv "$part" "$target"; return 0; fi
    rm -f "$part.seg"
    code="$(curl --globoff --silent --show-error --location \
      --range "$((start + have))-$end" --max-filesize "$((need - have + 4096))" \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --write-out '%{http_code}' --output "$part.seg" "$url" || true)"
    if [[ "$code" = "206" && -f "$part.seg" ]]; then
      cat "$part.seg" >> "$part"
    elif [[ "$code" = "200" ]]; then
      echo "server ignored the Range header for $url; refusing a full download" >&2
      rm -f "$part.seg"
      return 1
    fi
    rm -f "$part.seg"
    have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
    if (( have == need )); then mv "$part" "$target"; return 0; fi
    echo "retry $attempt for $(basename "$target"): http=$code have=$have need=$need" >&2
    sleep 5
  done
  echo "giving up on $url" >&2
  return 1
}

# Project ISO 19115 metadata: pinned size + SHA-256, and the sensor lineage
# statement must name the Leica ALS60 (and, for 8788, its AGC).
fetch_meta() {
  local key="$1" size="$2" sha="$3" must1="$4" must2="$5"
  local out="$DOWNLOAD_DIR/metadata/$(basename "$key")"
  if [[ ! -s "$out" || "$(sha256sum "$out" | cut -d' ' -f1)" != "$sha" ]]; then
    rm -f "$out"
    curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5 \
      --connect-timeout 60 --user-agent "$UA" --output "$out.part" "$BUCKET/$key"
    mv "$out.part" "$out"
  fi
  [[ "$(stat -c %s "$out")" = "$size" ]] || { echo "metadata $key size changed" >&2; exit 1; }
  [[ "$(sha256sum "$out" | cut -d' ' -f1)" = "$sha" ]] || { echo "metadata $key SHA-256 changed" >&2; exit 1; }
  grep -q "$must1" "$out" || { echo "metadata $key lacks '$must1'" >&2; exit 1; }
  grep -q "$must2" "$out" || { echo "metadata $key lacks '$must2'" >&2; exit 1; }
  echo "metadata ok $key"
}
fetch_meta laz/geoid18/8788/metadata_or2011_blue_river.xml 70689 \
  ab8dce5d37b332e1d015c8fcb845eea08a74defdde2162c7077a37b9db379f2b \
  "Leica ALS60 Phase II sensor" "Automatic Gain Control (AGC)"
fetch_meta laz/geoid18/6311/metadata_or2013_clackamol.xml 51165 \
  2acdf79f793c61885ad0e337f8176f24ea234d1fe6b949f8bfa8bfda265da905 \
  "utilizing a Leica ALS60 mounted in a Cessna Caravan 208B" "WSI"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'sample_id\tprefix_file\tprefix_bytes\ttail_file\ttail_bytes\tsource_size_bytes\tetag\tprefix_sha256\turl\n' > "$plan.tmp"
count=0
pbytes=0
tbytes=0
while IFS=$'\t' read -r sid _project _group _key url size etag _lm _pf _rl _pc _otp table_offset \
    _evlr _nch _pch _ppts prefix_bytes _hsha tail_bytes _tsha _gen; do
  [[ "$sid" != "sample_id" ]] || continue
  pre="$DOWNLOAD_DIR/prefixes/$sid.copc.laz.prefix"
  tl="$DOWNLOAD_DIR/tails/$sid.copc.laz.tail"
  hdrs="$(curl --globoff --fail --silent --show-error --head --retry 10 --retry-delay 5 \
    --connect-timeout 60 --user-agent "$UA" "$url" | tr -d '\r')"
  len="$(awk -F': ' 'tolower($1)=="content-length"{print $2}' <<<"$hdrs" | tail -1)"
  got_etag="$(awk -F': ' 'tolower($1)=="etag"{print $2}' <<<"$hdrs" | tail -1 | tr -d '"')"
  if [[ "$len" != "$size" || "$got_etag" != "$etag" ]]; then
    echo "object changed upstream: $url size=$len etag=$got_etag (pinned $size $etag)" >&2
    exit 1
  fi
  if [[ -s "$pre" && "$(stat -c %s "$pre")" = "$prefix_bytes" ]]; then
    echo "cache_hit prefix $sid bytes=$prefix_bytes"
  else
    rm -f "$pre"
    echo "fetch prefix $sid bytes=$prefix_bytes"
    fetch_range "$url" 0 "$((prefix_bytes - 1))" "$pre"
  fi
  if [[ ! -s "$tl" || "$(stat -c %s "$tl")" != "$tail_bytes" ]]; then
    rm -f "$tl" "$tl.part"
    fetch_range "$url" "$table_offset" "$((size - 1))" "$tl"
  fi
  if ! sha="$(python3 -I "$RECIPE_DIR/scripts/check_payload.py" light "$RECIPE_DIR/sources.tsv" \
      "$sid" "$pre" "$tl" "$REPO_ROOT/tools/laz")"; then
    echo "invalid payload $sid; moved aside so a re-run refetches" >&2
    mv "$pre" "$pre.invalid"
    mv "$tl" "$tl.invalid"
    exit 1
  fi
  echo "ok $sid prefix_bytes=$prefix_bytes tail_bytes=$tail_bytes sha256=$sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$sid" "prefixes/$sid.copc.laz.prefix" \
    "$prefix_bytes" "tails/$sid.copc.laz.tail" "$tail_bytes" "$size" "$etag" "$sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  pbytes=$((pbytes + prefix_bytes))
  tbytes=$((tbytes + tail_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$pbytes" = "$EXPECTED_PREFIX_BYTES" ]] || { echo "unexpected prefix bytes $pbytes" >&2; exit 1; }
[[ "$tbytes" = "$EXPECTED_TAIL_BYTES" ]] || { echo "unexpected tail bytes $tbytes" >&2; exit 1; }

echo "[$(date -Is)] decoding every prefix to check the User Data field (jobs=$JOBS)"
python3 -I "$RECIPE_DIR/scripts/check_payload.py" decode "$RECIPE_DIR/sources.tsv" \
  "$DOWNLOAD_DIR" "$REPO_ROOT/tools/laz" "$JOBS"

mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count prefix_bytes=$pbytes tail_bytes=$tbytes"
