#!/usr/bin/env bash
# Fetch the pinned Cassini CIRS IFGM products listed in sources.tsv from the
# NASA PDS Atmospheres Node (atmos.nmsu.edu): for each product the detached
# .LBL and the .DAT index (size + MD5 pinned; the DAT MD5 is also the label's
# "MD5 checksum of table"), then only the FP1 full-resolution interferogram
# records of the .VAR file via multi-range HTTP GETs (<= 80 byte ranges per
# request). Every multipart/byteranges response is parsed strictly (status 206,
# boundary framing, every part's Content-Range against the request and the
# pinned VAR size) and every VAX record's leading and trailing length words
# must equal 2*NPTS. Plus three size/MD5-pinned volume documents as evidence.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_cassini_cirs_fp1_interferogram_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CIRS="$RECIPE_DIR/scripts/cirs.py"
BASE="https://atmos.nmsu.edu/PDS/data"
EVID_VOL="cocirs_1311"
UA="openzl-public-datasets-cassini-cirs/1.0"
EXPECTED_PRODUCTS=158
EXPECTED_KEPT_VALUES=93532295

mkdir -p "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$CIRS" selftest

# fetch_small <url> <target> <size> <md5>: small file pinned by exact size and MD5.
fetch_small() {
  local url="$1" target="$2" size="$3" md5="$4"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]] \
    && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target" "$target.part"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-time 600 --max-filesize 2000000 \
    --user-agent "$UA" --output "$target.part" "$url"
  local got_size got_md5
  got_size="$(stat -c %s "$target.part")"
  got_md5="$(md5sum "$target.part" | cut -d' ' -f1)"
  if [[ "$got_size" != "$size" || "$got_md5" != "$md5" ]]; then
    echo "FATAL pin mismatch for $url (expected $size/$md5, got $got_size/$got_md5)" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
}

# Liveness: one-byte range GET on the first pinned DAT.
first="$(awk -F'\t' 'NR==2 {print $1 "/DATA/TSDR/UNCALIBR/" $2 ".DAT"}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first"
echo "liveness_ok url=$BASE/$first"

# Evidence: volume README, TSDR directory description, IFGM table format.
fetch_small "$BASE/$EVID_VOL/AAREADME.TXT" "$DOWNLOAD_DIR/evidence/AAREADME.TXT" 16255 69e3d58359c973f5a7644fd35f4785d2
fetch_small "$BASE/$EVID_VOL/DATA/TSDR/TSDRINFO.TXT" "$DOWNLOAD_DIR/evidence/TSDRINFO.TXT" 4807 f656b29cfbe7159b727908af0f20b74e
fetch_small "$BASE/$EVID_VOL/DATA/TSDR/UNCALIBR/IFGM.FMT" "$DOWNLOAD_DIR/evidence/IFGM.FMT" 1322 16a8bf9e69fb210f96476163490d3ffe
grep -q 'IFGM   binary data records for raw interferogram data' "$DOWNLOAD_DIR/evidence/TSDRINFO.TXT"
grep -q 'CO-S-CIRS-2/3/4-TSDR-V4.0' "$DOWNLOAD_DIR/evidence/TSDRINFO.TXT"
grep -q 'VAR_RECORD_TYPE     = VAX_VARIABLE_LENGTH' "$DOWNLOAD_DIR/evidence/IFGM.FMT"
grep -q 'VAR_ITEM_BYTES      = 2' "$DOWNLOAD_DIR/evidence/IFGM.FMT"
grep -q 'ROW_BYTES               = 11' "$DOWNLOAD_DIR/evidence/IFGM.FMT"
grep -q 'Both the uncalibrated data (interferograms) and calibrated spectra' "$DOWNLOAD_DIR/evidence/AAREADME.TXT"
echo "evidence_ok"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'volume\tproduct\tdat_size\tdat_md5\tfp1var_size\tfp1var_sha256\tkept_rows\tkept_values\n' > "$plan.part"
count=0
total_values=0
fetched=0
while IFS='|' read -r volume product dat_size dat_md5 lbl_size lbl_md5 var_size var_etag kept_rows kept_values; do
  dir="$DOWNLOAD_DIR/$volume"
  mkdir -p "$dir"
  url_base="$BASE/$volume/DATA/TSDR/UNCALIBR/$product"
  dat="$dir/$product.DAT"
  lbl="$dir/$product.LBL"
  fp1="$dir/$product.FP1VAR"

  fetch_small "$url_base.LBL" "$lbl" "$lbl_size" "$lbl_md5"
  fetch_small "$url_base.DAT" "$dat" "$dat_size" "$dat_md5"
  grep -Eq "MD5 checksum of table +=  *$dat_md5" "$lbl"
  grep -Eq '^DATA_SET_ID +=  *"CO-S-CIRS-2/3/4-TSDR-V4.0"' "$lbl"
  grep -Eq '^ *\^STRUCTURE +=  *"IFGM.FMT"' "$lbl"

  result=""
  if [[ -s "$fp1" ]]; then
    if ! result="$(python3 -I "$CIRS" checkfp1 "$dat" "$fp1")"; then
      echo "invalid_cached_fp1 product=$product; refetching"
      rm -f "$fp1"
      result=""
    fi
  fi
  if [[ ! -s "$fp1" ]]; then
    python3 -I "$CIRS" plan "$dat" "$var_size" > "$dir/$product.plan"
    chunks=()
    while read -r idx spec; do
      chunk="$dir/$product.c$idx.bin"
      chunks+=("$chunk")
      [[ -s "$chunk" ]] && continue
      ok=0
      for attempt in 1 2 3 4 5; do
        rm -f "$chunk.hdr" "$chunk.body"
        if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
             --speed-limit 1024 --speed-time 120 --max-time 900 --max-filesize 3000000 \
             --user-agent "$UA" --dump-header "$chunk.hdr" --output "$chunk.body" \
             --range "$spec" "$url_base.VAR" \
           && python3 -I "$CIRS" extract "$chunk.hdr" "$chunk.body" "$dat" "$var_size" "$idx" "$chunk.part"; then
          etag="$(tr -d '\r' < "$chunk.hdr" | awk -F': ' 'tolower($1)=="etag" {gsub(/"/, "", $2); e=$2} END {print e}')"
          if [[ -n "$var_etag" && "$etag" != "$var_etag" ]]; then
            echo "WARN etag changed product=$product pinned=$var_etag seen=$etag (size and record framing still validated)"
          fi
          mv "$chunk.part" "$chunk"
          ok=1
          break
        fi
        echo "retry product=$product chunk=$idx attempt=$attempt"
        sleep $((attempt * 10))
      done
      rm -f "$chunk.hdr" "$chunk.body" "$chunk.part"
      if [[ "$ok" != 1 ]]; then
        echo "FATAL could not fetch a valid chunk product=$product chunk=$idx" >&2
        exit 1
      fi
    done < "$dir/$product.plan"
    result="$(python3 -I "$CIRS" assemble "$dat" "$var_size" "$fp1.part" "${chunks[@]}")"
    mv "$fp1.part" "$fp1"
    rm -f "${chunks[@]}" "$dir/$product.plan"
    fetched=$((fetched + 1))
  fi
  read -r sha n values <<< "$result"
  if [[ "$n" != "$kept_rows" || "$values" != "$kept_values" ]]; then
    echo "FATAL kept FP1 rows/values for $product: got $n/$values, pinned $kept_rows/$kept_values" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$volume" "$product" "$dat_size" "$dat_md5" \
    "$(stat -c %s "$fp1")" "$sha" "$n" "$values" >> "$plan.part"
  count=$((count + 1))
  total_values=$((total_values + values))
  echo "ok product=$volume/$product kept_rows=$n kept_values=$values"
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $6 "|" $7 "|" $8 "|" $9 "|" $10 "|" $11 "|" $13 "|" $14}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_PRODUCTS" || "$total_values" != "$EXPECTED_KEPT_VALUES" ]]; then
  echo "FATAL unexpected totals products=$count kept_values=$total_values" \
    "(expected $EXPECTED_PRODUCTS / $EXPECTED_KEPT_VALUES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$count kept_values=$total_values fetched_now=$fetched"
