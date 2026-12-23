#!/usr/bin/env bash
# Download the 1,614 pinned raw WIBS-5/NEO HDF5 files (1,766,213,144 bytes) of
# the EPFL LAPI WIBS-5 bioaerosol sensor archived by ACTRIS Cloudnet, listed in
# sources.tsv: all files of every 6th measurement day of the Villum Research
# Station campaign (22 of 130 days, 1,060 files) and of the Mt Helmos
# campaign (12 of 71 days, 554 files).  See discover.sh for the selection.
#
# 1. scripts/wibs.py selftest (synthetic HDF5 round trip and negative cases)
#    and the SHA-256 pin of sources.tsv.
# 2. One GET of the raw-files listing for instrument wibs-5 (about 10.7 MB).
#    Every pinned uuid must still be listed with the same filename, date,
#    size, md5, site and instrument uuid/pid.  This is also the liveness
#    check: the download endpoint ignores HTTP Range (always 200 + full body).
# 3. Each file is fetched whole into a .part file with stall-based limits
#    (no --max-time).  A leftover .part is first offered to curl -C -; since
#    the server ignores Range, curl refuses to append (exit 33) and the .part
#    is deleted and the fetch restarted from byte 0, so a partial file is
#    never glued to a full body.  A file is kept only if its size and the md5
#    from the API listing match the pin; otherwise it is discarded and
#    re-fetched, up to MAX_TRIES times.  Verified files are kept across runs.
# 4. scripts/wibs.py check-files decodes every file completely: HDF5
#    structure, /NEO/ParticleData/Size_um and /Asphericity rank-1
#    H5T_IEEE_F64LE, unfiltered, complete chunk coverage, equal lengths, and
#    every value inside the instrument range (Size_um 0.40-100 um;
#    Asphericity 0-100 or the instrument NaN 0xfff8000000000000).  The only
#    other accepted value is a null particle record: 0x7fffffffffffffff in
#    Size_um, Asphericity and NF_Sizer_Relative_Peak of the same row (248 rows
#    in 58 of the pinned files); anything else is fatal.
# Anonymous HTTPS only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_lapi_wibs5_bioaerosol_particle_size_asphericity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/wibs.py"
LISTING_URL="https://cloudnet.fmi.fi/api/raw-files?instrument=wibs-5"
EXPECTED=1614
MAX_TRIES=4
UA="openzl-public-datasets-cloudnet/1.0"

mkdir -p "$DOWNLOAD_DIR/h5" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$PY" selftest
python3 -I "$PY" check-sources --sources "$SOURCES"
rows="$(tail -n +2 "$SOURCES" | wc -l)"
if [ "$rows" != "$EXPECTED" ]; then
  echo "FATAL: sources.tsv lists $rows files, expected $EXPECTED" >&2
  exit 1
fi

# 2. Listing (re-fetched every run; small).
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 5 --retry-all-errors --connect-timeout 30 --max-time 900 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/meta/listing.json.part" "$LISTING_URL"
mv "$DOWNLOAD_DIR/meta/listing.json.part" "$DOWNLOAD_DIR/meta/listing.json"
python3 -I "$PY" check-listing --sources "$SOURCES" --listing "$DOWNLOAD_DIR/meta/listing.json"

fetch() {  # fetch [curl args...] <url>
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" "$@"
}

valid() {  # valid <file> <size> <md5>
  [ -f "$1" ] && [ "$(stat -c %s "$1")" = "$2" ] && [ "$(md5sum "$1" | cut -d' ' -f1)" = "$3" ]
}

# 3. Whole-file fetches with size + md5 validation.
n=0
fetched=0
while IFS=$'\t' read -r site day uuid filename size md5; do
  n=$((n + 1))
  out="$DOWNLOAD_DIR/h5/$filename"
  if [ -f "$out" ]; then
    if valid "$out" "$size" "$md5"; then
      continue
    fi
    echo "discarding invalid local copy of $filename"
    rm -f "$out"
  fi
  url="https://cloudnet.fmi.fi/api/download/raw/$uuid/$filename"
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    got=0
    if [ -s "$out.part" ]; then
      if fetch -C - --output "$out.part" "$url"; then
        got=1
      else
        echo "  $filename: resume refused or failed (server ignores Range); restarting from byte 0"
      fi
    fi
    if [ "$got" != "1" ]; then
      rm -f "$out.part"
      if fetch --output "$out.part" "$url"; then
        got=1
      fi
    fi
    if [ "$got" = "1" ] && valid "$out.part" "$size" "$md5"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    echo "  $filename ($site $day) attempt $try failed size/md5 check; discarding"
    rm -f "$out.part"
    sleep 10
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $filename after $MAX_TRIES tries" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  if [ $((fetched % 100)) = 0 ]; then
    echo "[$(date -Is)] progress row=$n/$EXPECTED fetched_this_run=$fetched"
  fi
done < <(tail -n +2 "$SOURCES")

count="$(find "$DOWNLOAD_DIR/h5" -maxdepth 1 -name '*.h5' | wc -l)"
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, found $count" >&2
  exit 1
fi

# 4. Full semantic validation of every file.
python3 -I "$PY" check-files --sources "$SOURCES" --dir "$DOWNLOAD_DIR/h5"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
