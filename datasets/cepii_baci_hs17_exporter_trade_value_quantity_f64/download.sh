#!/usr/bin/env bash
# Range-extract three pinned members of the CEPII BACI HS17 V202601 release
# zip (Etalab 2.0) without downloading the whole 794.6 MB archive:
#   BACI_HS17_Y2019_V202601.csv  (100,037,104 B deflate / 365,060,090 B CSV)
#   BACI_HS17_Y2023_V202601.csv  (104,272,449 B deflate / 382,952,885 B CSV)
#   country_codes_V202601.csv    (3,121 B deflate; exporter ISO3 labels only)
#
# 1. HEAD: require the pinned size 794,583,540 and ETag "c77a9b19d68bdc1:0"
#    (a new BACI release replaces the file; the recipe then fails loudly).
# 2. Range-GET the last 64 KiB, parse the EOCD (classic or ZIP64), fetch the
#    central directory if it is not inside the tail, require its SHA-256 and
#    the pinned member table (members.tsv: offsets, sizes, CRC-32).
# 3. Per member: range-GET 1 KiB at the local header offset, parse the real
#    name/extra lengths, then range-GET exactly the compressed bytes into
#    <member>.deflate.part with manual resume (each attempt continues from
#    the bytes already on disk; every 206 response must carry the pinned ETag
#    and the exact Content-Range). Stall-based limits, no --max-time.
# 4. Stream-inflate each member (raw DEFLATE): exact boundary, CRC-32,
#    uncompressed size and first CSV line must match, then rename to
#    <member>.deflate and write a <member>.ok marker. Re-runs skip validated
#    members; FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cepii_baci_hs17_exporter_trade_value_quantity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/zip_directory"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/baci_zip.py"
PINNED="$RECIPE_DIR/members.tsv"

ZIP_URL="https://www.cepii.fr/DATA_DOWNLOAD/baci/data/BACI_HS17_V202601.zip"
ZIP_SIZE=794583540
ZIP_ETAG='"c77a9b19d68bdc1:0"'
CD_ENTRIES=11
CD_SHA256="1699f02a3d9f37e86d3a807ce8d357f821c85317ade31acdfb924856d876c82e"
TAIL_BYTES=65536
UA="openzl-public-datasets-baci/1.0"
MAX_ATTEMPTS=40

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR"
  mkdir -p "$DOWNLOAD_DIR"
fi
mkdir -p "$META_DIR"

curl_common=(--silent --show-error --location --connect-timeout 30
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# small_range START END OUT : exact small range with header validation.
small_range() {
  local start="$1" end="$2" out="$3" try
  for try in 1 2 3 4 5 6 7 8; do
    rm -f "$out.part" "$out.headers"
    if curl "${curl_common[@]}" --fail --range "$start-$end" \
        --dump-header "$out.headers" --output "$out.part" "$ZIP_URL" \
      && python3 -I "$TOOL" check-response --headers "$out.headers" --etag "$ZIP_ETAG" \
        --total "$ZIP_SIZE" --start "$start" --end "$end" >/dev/null \
      && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$((end - start + 1))" ]; then
      mv "$out.part" "$out"
      rm -f "$out.headers"
      return 0
    fi
    echo "retry small range $start-$end attempt=$try"
    sleep $((try * 5))
  done
  python3 -I "$TOOL" check-response --headers "$out.headers" --etag "$ZIP_ETAG" \
    --total "$ZIP_SIZE" --start "$start" --end "$end" || true
  echo "FATAL: range $start-$end failed" >&2
  exit 1
}

# big_range START END OUT : resumable exact range into OUT (via OUT.part).
big_range() {
  local start="$1" end="$2" out="$3" total have attempt rc
  total=$((end - start + 1))
  attempt=0
  while :; do
    have=0
    [ -f "$out.part" ] && have="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$have" -eq "$total" ]; then
      break
    fi
    if [ "$have" -gt "$total" ]; then
      echo "FATAL: $out.part has $have bytes > expected $total" >&2
      rm -f "$out.part"
      exit 1
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: $out incomplete after $MAX_ATTEMPTS attempts ($have/$total bytes)" >&2
      exit 1
    fi
    echo "[$(date -Is)] range $((start + have))-$end of $(basename "$out") have=$have/$total attempt=$attempt"
    rm -f "$out.chunk" "$out.chunk.headers"
    rc=0
    curl "${curl_common[@]}" --fail --range "$((start + have))-$end" \
      --dump-header "$out.chunk.headers" --output "$out.chunk" "$ZIP_URL" || rc=$?
    # Keep whatever arrived (even on a stall) once the 206 headers prove it is
    # the requested range of the pinned object.
    if [ -s "$out.chunk" ] && python3 -I "$TOOL" check-response --headers "$out.chunk.headers" \
        --etag "$ZIP_ETAG" --total "$ZIP_SIZE" --start "$((start + have))" --end "$end" >/dev/null; then
      cat "$out.chunk" >> "$out.part"
    elif [ -s "$out.chunk.headers" ]; then
      python3 -I "$TOOL" check-response --headers "$out.chunk.headers" \
        --etag "$ZIP_ETAG" --total "$ZIP_SIZE" --start "$((start + have))" --end "$end" || true
    fi
    rm -f "$out.chunk" "$out.chunk.headers"
    if [ "$rc" -ne 0 ]; then
      echo "curl exit $rc; retrying"
      sleep $((attempt < 12 ? attempt * 5 : 60))
    fi
  done
  mv "$out.part" "$out"
}

# 1. Identity of the release object.
rm -f "$META_DIR/head.headers"
curl "${curl_common[@]}" --fail --head --dump-header "$META_DIR/head.headers" \
  --output /dev/null --retry 8 --retry-all-errors "$ZIP_URL"
python3 -I "$TOOL" check-response --headers "$META_DIR/head.headers" --etag "$ZIP_ETAG" --total "$ZIP_SIZE"

# 2. EOCD and central directory.
TAIL_START=$((ZIP_SIZE - TAIL_BYTES))
[ -s "$META_DIR/tail.bin" ] || small_range "$TAIL_START" "$((ZIP_SIZE - 1))" "$META_DIR/tail.bin"
read -r CD_START CD_END CD_N < <(python3 -I "$TOOL" locate --tail "$META_DIR/tail.bin" \
  --tail-start "$TAIL_START" --size "$ZIP_SIZE")
if [ "$CD_N" != "$CD_ENTRIES" ]; then
  echo "FATAL: EOCD lists $CD_N entries, expected $CD_ENTRIES" >&2
  exit 1
fi
if [ "$CD_START" -ge "$TAIL_START" ]; then
  python3 -I -c 'import sys
d = open(sys.argv[1], "rb").read()
s, n = int(sys.argv[2]), int(sys.argv[3])
open(sys.argv[4], "wb").write(d[s:s + n])' "$META_DIR/tail.bin" "$((CD_START - TAIL_START))" \
    "$((CD_END - CD_START + 1))" "$META_DIR/cd.bin"
else
  small_range "$CD_START" "$CD_END" "$META_DIR/cd.bin"
fi
python3 -I "$TOOL" members --cd "$META_DIR/cd.bin" --n "$CD_ENTRIES" --cd-sha256 "$CD_SHA256" --pinned "$PINNED"

# 3-4. Members.
fetched=0
cached=0
while IFS=$'\t' read -r member lho csize usize crc; do
  out="$DOWNLOAD_DIR/$member.deflate"
  case "$member" in
    BACI_*) first_line="t,i,j,k,v,q" ;;
    country_codes_*) first_line="country_code,country_name,country_iso2,country_iso3" ;;
    *) echo "FATAL: unexpected member $member" >&2; exit 1 ;;
  esac
  if [ -s "$out" ] && [ -f "$out.ok" ] && [ "$(cat "$out.ok")" = "$csize $usize $crc" ] \
     && [ "$(wc -c < "$out" | tr -d ' ')" = "$csize" ]; then
    echo "cache_hit $member"
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out" "$out.ok"
  small_range "$lho" "$((lho + 1023))" "$META_DIR/$member.lfh"
  data_start="$(python3 -I "$TOOL" local-header --file "$META_DIR/$member.lfh" --name "$member" --lho "$lho")"
  data_end=$((data_start + csize - 1))
  echo "member $member data_range=$data_start-$data_end"
  big_range "$data_start" "$data_end" "$out"
  if ! python3 -I "$TOOL" inflate-check --deflate "$out" --csize "$csize" --usize "$usize" \
      --crc "$crc" --first-line "$first_line"; then
    rm -f "$out"
    echo "FATAL: $member failed validation; deleted, re-run to fetch again" >&2
    exit 1
  fi
  echo "$csize $usize $crc" > "$out.ok"
  fetched=$((fetched + 1))
done < <(tail -n +2 "$PINNED")
echo "members fetched=$fetched cached=$cached"

du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
