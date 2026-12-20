#!/usr/bin/env bash
# Fetch only the 18 pinned electric-mains_electric-combined members (homes
# whose id is a multiple of 13) from the IDEAL household_sensors.zip on
# Edinburgh DataShare, by exact byte ranges. The 15.9 GB archive is never
# fetched whole.
#
# 1. Licence and identity: DSpace item JSON must still carry the CC BY 4.0
#    dc.rights statement; the bundle listing must still report the pinned size
#    and MD5 for household_sensors.zip.
# 2. Tail range (last 256 KiB): ZIP64 end records + 1,595-entry central
#    directory, with the pinned ETag and Content-Range total. The home-id
#    selection is re-derived from it and must equal members.tsv.
# 3. One exact range per member (local header + DEFLATE data). Ranges resume
#    by appending: each attempt requests the missing suffix and must return
#    HTTP 206 with the exact Content-Range and the pinned ETag. A complete
#    range is validated (local header vs central directory, DEFLATE ending
#    exactly at range end, CRC32 + size of the inflated .csv.gz, gzip
#    integrity, first-line shape); an invalid one is discarded and refetched.
# Members are kept compressed as fetched; build.sh decodes them in a stream.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="edinburgh_ideal_household_mains_apparent_power_1hz_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINNED="$RECIPE_DIR/members.tsv"
HELPER="$RECIPE_DIR/scripts/ideal_zip.py"

ITEM_URL="https://datashare.ed.ac.uk/server/api/core/items/15e82917-56ed-4282-99ef-7f211bf87f9d"
BUNDLES_URL="$ITEM_URL/bundles?embed=bitstreams"
ARCHIVE_URL="https://datashare.ed.ac.uk/server/api/core/bitstreams/32316855-78ab-4279-8543-2992b12d322f/content"
ARCHIVE_BYTES=15863138394
ARCHIVE_MD5="11e484d8eca21697c163721cf625c53e"
ARCHIVE_ETAG="\"$ARCHIVE_MD5\""
TAIL_BYTES=262144
MODULUS=13
EXPECTED_MEMBERS=18
EXPECTED_RANGE_BYTES=870182098
UA="openzl-public-datasets-ideal-mains/1.0"

mkdir -p "$DOWNLOAD_DIR" "$MEMBER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # small_get URL OUTPUT MAXBYTES
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 300 \
    --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# check_range_headers HEADERFILE START END: last response must be 206 with the
# exact Content-Range and the pinned ETag.
check_range_headers() {
  python3 -I - "$1" "$2" "$3" "$ARCHIVE_BYTES" "$ARCHIVE_ETAG" <<'PY'
import sys
path, start, end, total, etag = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
blocks = [b for b in open(path, encoding="latin-1").read().replace("\r", "").split("\n\n") if b.strip()]
last = blocks[-1].split("\n")
status = last[0].split()
headers = {}
for line in last[1:]:
    k, _, v = line.partition(":")
    headers[k.strip().lower()] = v.strip()
if len(status) < 2 or status[1] != "206":
    raise SystemExit(f"FATAL: expected HTTP 206, got {last[0]!r}")
want = f"bytes {start}-{end}/{total}"
if headers.get("content-range") != want:
    raise SystemExit(f"FATAL: Content-Range {headers.get('content-range')!r} != {want!r}")
if headers.get("etag") != etag:
    raise SystemExit(f"FATAL: ETag {headers.get('etag')!r} != pinned {etag!r}")
PY
}

# 1. Licence statement and archive identity from the DSpace REST API.
small_get "$ITEM_URL" "$DOWNLOAD_DIR/item.json" 2000000
small_get "$BUNDLES_URL" "$DOWNLOAD_DIR/bundles.json" 2000000
python3 -I - "$DOWNLOAD_DIR/item.json" "$DOWNLOAD_DIR/bundles.json" "$ARCHIVE_BYTES" "$ARCHIVE_MD5" <<'PY'
import json
import sys

item = json.load(open(sys.argv[1], encoding="utf-8"))
bundles = json.load(open(sys.argv[2], encoding="utf-8"))
size, md5 = int(sys.argv[3]), sys.argv[4]
rights = [v["value"] for v in item.get("metadata", {}).get("dc.rights", [])]
needle = "released under the Creative Commons Attribution 4.0 license agreement (also called CC BY 4.0)"
if not any(needle in r for r in rights):
    raise SystemExit(f"FATAL: dc.rights no longer states CC BY 4.0: {rights!r}")
title = [v["value"] for v in item["metadata"].get("dc.title", [])]
if title != ["IDEAL Household Energy Dataset"]:
    raise SystemExit(f"FATAL: unexpected item title {title!r}")
found = []
for bundle in bundles["_embedded"]["bundles"]:
    for bs in bundle["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
        if bs["name"] == "household_sensors.zip":
            found.append((int(bs["sizeBytes"]), bs["checkSum"]["value"], bs["uuid"]))
if found != [(size, md5, "32316855-78ab-4279-8543-2992b12d322f")]:
    raise SystemExit(f"FATAL: household_sensors.zip bitstream changed: {found!r}")
print(f"license=ok rights={rights[0][:110]!r}")
print(f"bitstream=ok size={size} md5={md5}")
PY

# 2. Tail range: central directory; re-derive the selection.
tail_start=$((ARCHIVE_BYTES - TAIL_BYTES))
rm -f "$DOWNLOAD_DIR/zip_tail.bin.part" "$DOWNLOAD_DIR/zip_tail.headers"
curl --fail --silent --show-error --location \
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 300 \
  --max-filesize "$((TAIL_BYTES + 1024))" --user-agent "$UA" \
  --range "$tail_start-$((ARCHIVE_BYTES - 1))" \
  --dump-header "$DOWNLOAD_DIR/zip_tail.headers" --output "$DOWNLOAD_DIR/zip_tail.bin.part" "$ARCHIVE_URL"
check_range_headers "$DOWNLOAD_DIR/zip_tail.headers" "$tail_start" "$((ARCHIVE_BYTES - 1))"
mv "$DOWNLOAD_DIR/zip_tail.bin.part" "$DOWNLOAD_DIR/zip_tail.bin"
python3 -I "$HELPER" centraldir --tail "$DOWNLOAD_DIR/zip_tail.bin" --archive-bytes "$ARCHIVE_BYTES" --out "$DOWNLOAD_DIR/central_directory.tsv"
python3 -I "$HELPER" select --cd "$DOWNLOAD_DIR/central_directory.tsv" --modulus "$MODULUS" --out "$DOWNLOAD_DIR/selection.tsv"
python3 -I "$HELPER" check --selection "$DOWNLOAD_DIR/selection.tsv" --pinned "$PINNED"

member_count=$(($(wc -l < "$PINNED") - 1))
range_total="$(awk -F'\t' 'NR > 1 { s += $9 } END { printf "%d", s }' "$PINNED")"
if [ "$member_count" != "$EXPECTED_MEMBERS" ] || [ "$range_total" != "$EXPECTED_RANGE_BYTES" ]; then
  echo "FATAL: pinned table has $member_count members / $range_total bytes" >&2
  exit 1
fi

# 3. Member ranges, resumable by suffix append.
fetched=0
cached=0
while IFS=$'\t' read -r -u 3 home member lho _csize _usize _crc _data_offset range_end range_bytes; do
  [ "$home" = "home" ] && continue
  out="$MEMBER_DIR/home$home.zipmember"
  if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$HELPER" member --range-file "$out" --home "$home" --pinned "$PINNED"; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached home$home failed validation; refetching"
    rm -f "$out"
  fi
  ok=0
  full_restarts=0
  for attempt in $(seq 1 30); do
    have=0
    [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
    if [ "$have" -gt "$range_bytes" ]; then
      rm -f "$out.part"
      have=0
    fi
    if [ "$have" -lt "$range_bytes" ]; then
      start=$((lho + have))
      rm -f "$out.chunk" "$out.headers"
      echo "home$home: requesting bytes $start-$range_end (have $have of $range_bytes)"
      curl --fail --silent --show-error --location --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --range "$start-$range_end" --dump-header "$out.headers" --output "$out.chunk" "$ARCHIVE_URL" || true
      if [ -s "$out.chunk" ]; then
        if check_range_headers "$out.headers" "$start" "$range_end"; then
          cat "$out.chunk" >> "$out.part"
        else
          echo "home$home: response headers rejected; discarding chunk"
        fi
      fi
      rm -f "$out.chunk"
      have=0
      [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
    fi
    if [ "$have" -eq "$range_bytes" ]; then
      mv "$out.part" "$out"
      if python3 -I "$HELPER" member --range-file "$out" --home "$home" --pinned "$PINNED"; then
        ok=1
        break
      fi
      rm -f "$out"
      full_restarts=$((full_restarts + 1))
      if [ "$full_restarts" -ge 2 ]; then
        break
      fi
      echo "home$home: complete range failed validation; refetching from scratch"
      continue
    fi
    echo "home$home: attempt $attempt incomplete ($have of $range_bytes bytes); retrying"
    sleep $(( attempt < 10 ? attempt * 10 : 120 ))
  done
  rm -f "$out.headers"
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch a valid range for $member" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
done 3< "$PINNED"

python3 -I - "$MEMBER_DIR" "$PINNED" <<'PY'
import csv
import sys
from pathlib import Path

member_dir, pinned = Path(sys.argv[1]), Path(sys.argv[2])
rows = list(csv.DictReader(pinned.open(encoding="utf-8", newline=""), delimiter="\t"))
expected = {f"home{r['home']}.zipmember": int(r["range_bytes"]) for r in rows}
present = {p.name: p.stat().st_size for p in member_dir.glob("*.zipmember")}
if present != expected:
    raise SystemExit(f"FATAL: member set mismatch missing={sorted(set(expected) - set(present))} extra={sorted(set(present) - set(expected))}")
print(f"members=ok count={len(present)} bytes={sum(present.values())}")
PY
echo "fetched=$fetched cached=$cached"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
