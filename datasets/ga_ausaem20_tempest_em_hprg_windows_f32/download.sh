#!/usr/bin/env bash
# Download the two TEMPEST EM located-data members (ASEG-GDF2 .dat) and their
# .dfn/.des companions from Geoscience Australia eCat 144621 (CC-BY-4.0) by
# exact ZIP byte ranges, without fetching the 4.5 GB outer archive.
#
# 1. Fetch the eCat ISO-19115 record and require the CC-BY 4.0 licence text
#    and the exact archive URL.
# 2. Fetch the archive tail (zip64 end records + central directory, 260,714 B)
#    and require HTTP 206, the exact Content-Range total, the pinned SHA-256,
#    and every pinned member (name, CRC-32, sizes, local-header offset).
# 3. For each member: fetch a 1 KiB probe at the local header, re-read the
#    name and extra-field lengths (offsets are never trusted blindly), then
#    range-GET local header + deflate stream into <short>.zipentry with
#    chunked, resumable 206-validated requests.
# 4. Inflate each entry (zlib raw deflate): deflate EOF exactly at the
#    compressed size, CRC-32 and uncompressed size equal to the pinned values;
#    .dat members must be whole 1218-byte CRLF records with 114 tokens in the
#    first record. The small .dfn/.des members are written out as text.
# Re-runs keep validated entries (marker files) and resume partial ones.
# FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ga_ausaem20_tempest_em_hprg_windows_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/aem_zip.py"
MEMBERS="$RECIPE_DIR/members.tsv"

ZIP_URL="https://d28rz98at9flks.cloudfront.net/144621/144621_00_0.zip"
ECAT_URL="https://ecat.ga.gov.au/geonetwork/srv/api/records/e0c85080-a1ab-4841-8bec-c0b060ca5809/formatters/xml"
ZIP_TOTAL=4537897542
CD_OFFSET=4537636828
CD_TAIL_SHA256="7c68ad91fb6c8e4edf520a62df854d48112ce8a2719bb97547a16d36f6e69c9c"
CHUNK="${AEM_RANGE_CHUNK:-$((64 * 1024 * 1024))}"
MAX_FAILURES=40
UA="openzl-public-datasets-ausaem/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR"
  mkdir -p "$DOWNLOAD_DIR"
fi
cd "$DOWNLOAD_DIR"

curl_common=(--fail --silent --show-error --location --connect-timeout 30
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# small_range START END OUT : exact small range with header validation.
small_range() {
  local start="$1" end="$2" out="$3"
  rm -f "$out.part" "$out.headers"
  curl "${curl_common[@]}" --retry 10 --retry-delay 5 --retry-all-errors \
    --max-filesize "$((end - start + 1 + 4096))" \
    --range "$start-$end" --dump-header "$out.headers" --output "$out.part" "$ZIP_URL"
  python3 "$TOOL" check-range --headers "$out.headers" --file "$out.part" --full-length \
    --start "$start" --end "$end" --total "$ZIP_TOTAL" >/dev/null
  mv "$out.part" "$out"
}

# resumable_range START END OUT : append-only chunked range download. Each
# attempt asks for the next missing bytes; a chunk is appended only after its
# headers prove HTTP 206 with exactly the requested Content-Range, so partial
# chunks from a dropped connection are still a valid prefix.
resumable_range() {
  local start="$1" end="$2" out="$3"
  local need=$((end - start + 1)) have=0 failures=0 s e rc got
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$need" ]; then
    echo "cache_hit $out"
    return 0
  fi
  rm -f "$out"
  [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
  if [ "$have" -gt "$need" ]; then rm -f "$out.part"; have=0; fi
  while [ "$have" -lt "$need" ]; do
    s=$((start + have))
    e=$((s + CHUNK - 1))
    [ "$e" -gt "$end" ] && e="$end"
    rm -f "$out.chunk" "$out.chunk.headers"
    rc=0
    curl "${curl_common[@]}" --max-filesize "$((e - s + 1 + 4096))" \
      --range "$s-$e" --dump-header "$out.chunk.headers" --output "$out.chunk" "$ZIP_URL" || rc=$?
    if [ -s "$out.chunk" ] && python3 "$TOOL" check-range --headers "$out.chunk.headers" \
        --file "$out.chunk" --start "$s" --end "$e" --total "$ZIP_TOTAL" >/dev/null; then
      cat "$out.chunk" >> "$out.part"
    fi
    rm -f "$out.chunk" "$out.chunk.headers"
    got="$(stat -c %s "$out.part" 2>/dev/null || echo 0)"
    if [ "$rc" -ne 0 ] || [ "$got" -ne "$((have + e - s + 1))" ]; then
      failures=$((failures + 1))
      echo "range attempt failed rc=$rc file=$(basename "$out") have=$got/$need failures=$failures"
      if [ "$failures" -ge "$MAX_FAILURES" ]; then
        echo "FATAL: too many failed range attempts for $out" >&2
        exit 1
      fi
      sleep $((failures < 12 ? 5 * failures : 60))
    fi
    have="$got"
    echo "progress $(basename "$out") $have/$need"
  done
  mv "$out.part" "$out"
}

# 1. License evidence.
rm -f ecat_144621.xml.part
curl "${curl_common[@]}" --retry 8 --retry-delay 5 --max-time 300 --max-filesize 5000000 \
  --output ecat_144621.xml.part "$ECAT_URL"
grep -q "Creative Commons Attribution 4.0 International Licence" ecat_144621.xml.part \
  || { echo "FATAL: eCat record lacks the CC-BY 4.0 licence title" >&2; exit 1; }
grep -q "$ZIP_URL" ecat_144621.xml.part \
  || { echo "FATAL: eCat record does not link $ZIP_URL" >&2; exit 1; }
grep -q "e0c85080-a1ab-4841-8bec-c0b060ca5809" ecat_144621.xml.part \
  || { echo "FATAL: eCat record UUID mismatch" >&2; exit 1; }
mv ecat_144621.xml.part ecat_144621.xml
echo "license_ok CC-BY-4.0 (eCat 144621 ISO record)"

# 2. Central directory.
if [ ! -s zip_tail.bin ] || ! python3 "$TOOL" check-cd --cd zip_tail.bin --sha256 "$CD_TAIL_SHA256" \
    --cd-offset "$CD_OFFSET" --total "$ZIP_TOTAL" --members "$MEMBERS" >/dev/null 2>&1; then
  small_range "$CD_OFFSET" "$((ZIP_TOTAL - 1))" zip_tail.bin
fi
python3 "$TOOL" check-cd --cd zip_tail.bin --sha256 "$CD_TAIL_SHA256" \
  --cd-offset "$CD_OFFSET" --total "$ZIP_TOTAL" --members "$MEMBERS"

# 3-4. Members.
tail -n +2 "$MEMBERS" | while IFS=$'\t' read -r short _name crc _cs _us lho; do
  entry="$short.zipentry"
  marker="$short.ok"
  if [ -f "$marker" ] && [ -f "$entry" ] && [ "$(cat "$marker")" = "$crc $(stat -c %s "$entry")" ]; then
    echo "cache_hit validated $short"
    continue
  fi
  rm -f "$marker"
  small_range "$lho" "$((lho + 1023))" "$short.lhprobe"
  rng="$(python3 "$TOOL" local-range --probe "$short.lhprobe" --member "$short" --members "$MEMBERS")"
  r_start="${rng%% *}"
  r_end="${rng##* }"
  rm -f "$short.lhprobe" "$short.lhprobe.headers"
  echo "member $short range=$r_start-$r_end bytes=$((r_end - r_start + 1))"
  resumable_range "$r_start" "$r_end" "$entry"
  case "$short" in
    *_dat)
      if ! python3 "$TOOL" check-entry --entry "$entry" --member "$short" --members "$MEMBERS" --dat; then
        rm -f "$entry"
        echo "FATAL: $short failed validation; entry removed" >&2
        exit 1
      fi ;;
    *)
      python3 "$TOOL" check-entry --entry "$entry" --member "$short" --members "$MEMBERS" \
        --text-out "$short.txt" ;;
  esac
  echo "$crc $(stat -c %s "$entry")" > "$marker"
done
rm -f -- *.headers

grep -q "^COMM TRAVERSE LINE NUMBERS: .*2017001 - 2043001" eg_em_des.txt \
  || { echo "FATAL: Eastern Goldfields .des line numbering changed" >&2; exit 1; }
grep -q "^COMM TRAVERSE LINE NUMBERS: .*1001001 - 1043002" ey_em_des.txt \
  || { echo "FATAL: East Yilgarn .des line numbering changed" >&2; exit 1; }
grep -q "EMZ_HPRG:15f12.6:UNIT=fT:NULL=-999.999999" eg_em_dfn.txt \
  || { echo "FATAL: .dfn lacks EMZ_HPRG definition" >&2; exit 1; }
cmp -s eg_em_dfn.txt ey_em_dfn.txt || { echo "FATAL: the two .dfn files differ" >&2; exit 1; }

du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
