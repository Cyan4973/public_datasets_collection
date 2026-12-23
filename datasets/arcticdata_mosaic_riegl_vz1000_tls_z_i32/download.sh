#!/usr/bin/env bash
# Download the pinned bounded prefixes of 42 MOSAiC Riegl VZ-1000 single-scan
# LAS files (Arctic Data Center doi:10.18739/A20863712, CC0): the highest
# ScanPos of every multi-scan RiSCAN project (see discover.sh, sources.tsv).
#
# 1. Fetch the dataset EML (metacat) and check it still carries the CC0
#    dedication and names the Riegl VZ1000.
# 2. Assert that no pinned URL is a source of the accepted reflectance recipe
#    (datasets/arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16/sources.tsv).
# 3. For every sources.tsv row, fetch bytes 0..(1060 + 1,000,000*34 - 1) of
#    the LAS (header, VLRs and the first 1,000,000 34-byte point records) with
#    HTTP range requests into a .part file (curl --retry 10 --speed-limit 1024
#    --speed-time 120, no --max-time). Resume is done by appending the next
#    sub-range (curl's -C - cannot be combined with an explicit end offset);
#    every response must be a 206 whose Content-Range starts at the requested
#    offset and names the pinned total file size, carry the pinned ETag, and
#    (when curl exits 0) deliver exactly the requested byte count.
# 4. Validate each completed prefix before keeping it (scripts/mosaic_tls_z.py
#    check-prefix): LASF, LAS 1.4, PDRF 1, 34-byte records, offset 1060,
#    X/Y/Z scale 0.00025, >= 1,000,000 points, rdbconvert 1.4.1 / EXTRACTION,
#    no EVLRs, RIEGL extra bytes Amplitude/Reflectance/Deviation, pinned point
#    count, creation date and header sha256, sane GPS time / return bytes,
#    every Z code inside the header Z bounds, pinned prefix sha256 when
#    present. Digests go to downloads/<id>/meta/sha256.tsv.
# Re-runs skip prefixes that already validate and resume partial .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_mosaic_riegl_vz1000_tls_z_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/mosaic_tls_z.py"
EML_URL="https://arcticdata.io/metacat/d1/mn/v2/object/doi:10.18739%2FA20863712"
EXPECTED_SCANS=42
EXPECTED_PREFIX_BYTES=1428044520
PARALLEL="${PARALLEL:-3}"
OUTER_ATTEMPTS=10
UA="openzl-public-datasets-mosaic-tls-z/1.0"
CURL_COMMON=(--silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$DOWNLOAD_DIR/meta/sha" "$DOWNLOAD_DIR/las" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL"

python3 -I "$TOOL" self-test

# 1. EML metadata (about 330 KB; bounded with --max-time).
EML="$DOWNLOAD_DIR/meta/eml.xml"
if [ ! -s "$EML" ]; then
  curl "${CURL_COMMON[@]}" --fail --max-time 600 -o "$EML.part" "$EML_URL"
  mv "$EML.part" "$EML"
fi
python3 -I "$TOOL" check-eml --file "$EML"
echo "eml_sha256=$(sha256sum "$EML" | cut -d' ' -f1) bytes=$(stat -c %s "$EML")"

# Disjointness from the accepted reflectance recipe (no source file reused).
REFL_SOURCES="$REPO_ROOT/datasets/arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16/sources.tsv"
if [ -f "$REFL_SOURCES" ]; then
  overlap="$(comm -12 <(awk -F'\t' 'NR>1{print $7}' "$SOURCES" | sort) <(awk -F'\t' 'NR==1{for(i=1;i<=NF;i++) if($i=="url") c=i; next} {print $c}' "$REFL_SOURCES" | sort) | wc -l)"
  [ "$overlap" = "0" ] || { echo "FATAL: $overlap pinned URL(s) are reflectance-recipe sources" >&2; exit 1; }
  echo "disjoint_from_reflectance_recipe=ok"
fi

# Liveness: one-byte range GET on the first pinned LAS.
first_url="$(awk -F'\t' 'NR==2{print $7}' "$SOURCES")"
live_ok=0
for attempt in 1 2 3 4 5 6; do
  if curl "${CURL_COMMON[@]}" --fail --max-time 120 --range 0-0 --output /dev/null "$first_url"; then
    live_ok=1; break
  fi
  echo "liveness retry attempt=$attempt" >&2
  sleep $((attempt * 10))
done
[ "$live_ok" = "1" ] || { echo "FATAL: arcticdata.io not reachable" >&2; exit 1; }
echo "liveness=ok"

header_field() {  # file name -> value of the last response's header
  tr -d '\r' < "$1" | awk -v k="$2" 'BEGIN{IGNORECASE=1} /^HTTP\//{v=""; s=$2} tolower($1)==tolower(k)":"{ $1=""; sub(/^ /,""); v=$0 } END{print v}'
}
header_status() {
  tr -d '\r' < "$1" | awk '/^HTTP\//{s=$2} END{print s}'
}

fetch_prefix() {  # local_name url size_bytes etag prefix_bytes
  local name="$1" url="$2" size="$3" etag="$4" want="$5"
  local out="$DOWNLOAD_DIR/las/$name" part="$DOWNLOAD_DIR/las/$name.part"
  local chunk="$DOWNLOAD_DIR/las/$name.chunk" hdrs="$DOWNLOAD_DIR/las/$name.headers"
  local shaf="$DOWNLOAD_DIR/meta/sha/$name.sha256" digest attempt cur end rc status crange getag got
  if [ -s "$out" ] && digest="$(python3 -I "$TOOL" check-prefix --sources "$SOURCES" --name "$name" --file "$out" < /dev/null)"; then
    echo "$digest" > "$shaf"
    echo "have $name"
    return 0
  fi
  rm -f "$out"
  for attempt in $(seq 1 "$OUTER_ATTEMPTS"); do
    [ -f "$part" ] || : > "$part"
    cur="$(stat -c %s "$part")"
    if [ "$cur" -gt "$want" ]; then rm -f "$part"; : > "$part"; cur=0; fi
    if [ "$cur" -lt "$want" ]; then
      end=$((want - 1))
      rm -f "$chunk" "$hdrs"
      rc=0
      curl "${CURL_COMMON[@]}" --range "$cur-$end" --dump-header "$hdrs" --output "$chunk" "$url" < /dev/null || rc=$?
      status="$(header_status "$hdrs" 2>/dev/null || true)"
      crange="$(header_field "$hdrs" content-range 2>/dev/null || true)"
      getag="$(header_field "$hdrs" etag 2>/dev/null | tr -d '"' || true)"
      got=0; [ -f "$chunk" ] && got="$(stat -c %s "$chunk")"
      if [ "$status" = "206" ] && [ "$getag" = "$etag" ] \
         && [ "${crange%%/*}" = "bytes $cur-$end" ] && [ "${crange##*/}" = "$size" ]; then
        if [ "$rc" = "0" ] && [ "$got" != "$((end - cur + 1))" ]; then
          echo "short/long body: $name delivered $got bytes for range $cur-$end; discarding chunk" >&2
        else
          cat "$chunk" >> "$part"
        fi
      elif [ -n "$getag" ] && [ "$getag" != "$etag" ]; then
        echo "FATAL: $name ETag '$getag' != pinned '$etag' (upstream file changed)" >&2
        rm -f "$chunk" "$hdrs"
        return 2
      else
        echo "bad response for $name: rc=$rc status='$status' content-range='$crange' etag='$getag'" >&2
      fi
      rm -f "$chunk" "$hdrs"
      cur="$(stat -c %s "$part")"
    fi
    if [ "$cur" = "$want" ]; then
      if digest="$(python3 -I "$TOOL" check-prefix --sources "$SOURCES" --name "$name" --file "$part" < /dev/null)"; then
        mv "$part" "$out"
        echo "$digest" > "$shaf"
        echo "fetched $name bytes=$want"
        return 0
      fi
      echo "invalid payload for $name; discarding" >&2
      rm -f "$part"
    fi
    echo "retry $name attempt=$attempt have=$cur/$want" >&2
    sleep $((attempt * 10))
  done
  echo "FATAL: could not fetch a valid prefix of $name after $OUTER_ATTEMPTS attempts" >&2
  return 1
}

total=$(($(wc -l < "$SOURCES") - 1))
[ "$total" = "$EXPECTED_SCANS" ] || { echo "FATAL: sources.tsv has $total scans, expected $EXPECTED_SCANS" >&2; exit 1; }
sum_bytes=0
pids=()
# Fields are split on \x1f (tab is IFS whitespace and the empty prefix_sha256
# column would otherwise shift fields).
while IFS=$'\x1f' read -r site project _pos _ts _sel file_name url size etag _lm _npts _cy _cd _zs _zo _zmin _zmax _hsha _npre prefix_bytes local_name _psha; do
  [ "$site" = "site" ] && continue
  case "$url" in
    "https://arcticdata.io/data/10.18739/A20863712/mosaic_lidar_archive/$site/"*"/lasfiles/"*.las) ;;
    *) echo "FATAL: malformed sources.tsv row for $project (url='$url')" >&2; exit 1 ;;
  esac
  case "$url" in *" "*) echo "FATAL: unencoded space in $url" >&2; exit 1 ;; esac
  case "$prefix_bytes$size" in ''|*[!0-9]*) echo "FATAL: bad sizes for $local_name" >&2; exit 1 ;; esac
  [ "$prefix_bytes" -le "$size" ] || { echo "FATAL: prefix larger than file for $local_name" >&2; exit 1; }
  sum_bytes=$((sum_bytes + prefix_bytes))
  while [ "$(jobs -rp | wc -l)" -ge "$PARALLEL" ]; do
    wait -n || true
  done
  fetch_prefix "$local_name" "$url" "$size" "$etag" "$prefix_bytes" &
  pids+=("$!")
done < <(tr '\t' '\037' < "$SOURCES")

failed=0
for pid in "${pids[@]}"; do
  wait "$pid" || failed=$((failed + 1))
done
[ "$failed" = "0" ] || { echo "FATAL: $failed prefix download(s) failed; re-run to resume" >&2; exit 1; }
[ "$sum_bytes" = "$EXPECTED_PREFIX_BYTES" ] || { echo "FATAL: pinned prefix bytes $sum_bytes != $EXPECTED_PREFIX_BYTES" >&2; exit 1; }

SHA_FILE="$DOWNLOAD_DIR/meta/sha256.tsv"
: > "$SHA_FILE.tmp"
for f in "$DOWNLOAD_DIR"/meta/sha/*.sha256; do
  printf '%s\t%s\n' "$(basename "$f" .sha256)" "$(cat "$f")" >> "$SHA_FILE.tmp"
done
sort "$SHA_FILE.tmp" > "$SHA_FILE"
rm -f "$SHA_FILE.tmp"
n_ok="$(wc -l < "$SHA_FILE")"
[ "$n_ok" = "$EXPECTED_SCANS" ] || { echo "FATAL: $n_ok validated prefixes, expected $EXPECTED_SCANS" >&2; exit 1; }
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID scans=$n_ok"
