#!/usr/bin/env bash
# MAVEN ROSE TNF (PDS PPI maven-rose-raw): fetch, for each of the 584 products
# pinned in sources.tsv, the PDS4 .xml label and ONLY the byte range of the
# "Carrier Frequency Observable (Data Type 16)" Table_Binary that this label
# declares (HTTP Range GET), plus the collection inventory and bundle evidence.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LABEL_DIR="$DOWNLOAD_DIR/labels"
TABLE_DIR="$DOWNLOAD_DIR/dt16"
EVID_DIR="$DOWNLOAD_DIR/evidence"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
ROOT_URL="https://pds-ppi.igpp.ucla.edu/data/maven-rose-raw"
BASE="$ROOT_URL/data/tnf"
UA="openzl-public-datasets-maven-rose-tnf/1.0"
EXPECTED_PRODUCTS=584
FETCHED_TSV="$DOWNLOAD_DIR/dt16_tables.tsv"

mkdir -p "$LABEL_DIR" "$TABLE_DIR" "$EVID_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

md5_of() { md5sum "$1" | cut -d' ' -f1; }
size_of() { stat -c %s "$1"; }

# fetch_small <url> <target> <size> <md5|->: small whole file pinned by size (and MD5).
fetch_small() {
  local url="$1" target="$2" size="$3" md5="$4"
  if [[ -s "$target" && "$(size_of "$target")" == "$size" ]] && [[ "$md5" == "-" || "$(md5_of "$target")" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target.part"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize 5000000 \
    --user-agent "$UA" --output "$target.part" "$url"
  if [[ "$(size_of "$target.part")" != "$size" ]]; then
    echo "FATAL size mismatch for $url (expected $size, got $(size_of "$target.part"))" >&2
    rm -f "$target.part"; exit 1
  fi
  if [[ "$md5" != "-" && "$(md5_of "$target.part")" != "$md5" ]]; then
    echo "FATAL MD5 mismatch for $url (expected $md5, got $(md5_of "$target.part"))" >&2
    rm -f "$target.part"; exit 1
  fi
  mv "$target.part" "$target"
}

# fetch_range <url> <offset> <length> <target>: resumable Range GET of exactly
# bytes [offset, offset+length) into <target>. Each attempt requests the
# missing tail only, must be answered 206, and appends whatever arrived (a
# prefix of the requested range). Stall-based limits, no --max-time.
fetch_range() {
  local url="$1" off="$2" len="$3" target="$4"
  local part="$target.part" chunk="$target.chunk" tries=0 have a b code got
  [[ -s "$target" && "$(size_of "$target")" == "$len" ]] && return 0
  rm -f "$target" "$chunk"
  touch "$part"
  if (( $(size_of "$part") > len )); then : > "$part"; fi
  while (( $(size_of "$part") < len )); do
    have="$(size_of "$part")"
    a=$((off + have)); b=$((off + len - 1))
    code="$(curl --silent --show-error --location --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --range "$a-$b" --output "$chunk" --write-out '%{http_code}' "$url" || true)"
    got=0; [[ -f "$chunk" ]] && got="$(size_of "$chunk")"
    if [[ "$code" == "206" ]] && (( got > 0 && got <= len - have )); then
      cat "$chunk" >> "$part"
    elif [[ "$code" == "200" ]]; then
      echo "FATAL server ignored Range for $url" >&2; rm -f "$chunk" "$part"; exit 1
    fi
    rm -f "$chunk"
    if (( $(size_of "$part") < len )); then
      tries=$((tries + 1))
      if (( tries > 30 )); then
        echo "FATAL range fetch did not complete for $url ($(size_of "$part")/$len bytes, last http=$code)" >&2
        exit 1
      fi
      echo "range_retry url=$url have=$(size_of "$part")/$len http=$code try=$tries"
      sleep $(( tries < 6 ? tries * 5 : 30 ))
    fi
  done
}

# --- Liveness: one-byte range GET on the first pinned label -----------------
first_stem="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_stem.xml"
echo "liveness_ok url=$BASE/$first_stem.xml"

# --- Evidence: collection inventory and bundle label/readme (MD5-pinned 2026-11-30)
fetch_small "$BASE/collection_maven_rose_raw_data_l0_tnf_1.33.csv" \
  "$EVID_DIR/collection_maven_rose_raw_data_l0_tnf_1.33.csv" 88692 45b1665e179685922d8e635f2e49776f
fetch_small "$BASE/collection_maven_rose_raw_data_l0_tnf_1.33.xml" \
  "$EVID_DIR/collection_maven_rose_raw_data_l0_tnf_1.33.xml" 5495 241d4635888dda44d221356958a00eb6
fetch_small "$ROOT_URL/bundle_maven_rose_raw_1.36.xml" \
  "$EVID_DIR/bundle_maven_rose_raw_1.36.xml" 21099 263dc1a7c72c396221f82d373ec02552
fetch_small "$ROOT_URL/readme_maven_rose_raw_1.36.txt" \
  "$EVID_DIR/readme_maven_rose_raw_1.36.txt" 13242 9727aff9d4fe615048c9810cd6c6668f
python3 -I "$CHECK" evidence "$EVID_DIR/readme_maven_rose_raw_1.36.txt" "$EVID_DIR/bundle_maven_rose_raw_1.36.xml"
python3 -I "$CHECK" inventory "$EVID_DIR/collection_maven_rose_raw_data_l0_tnf_1.33.csv" "$SOURCES"

# --- Per product: label, then the DT16 byte range it declares ----------------
printf 'product_id\tstem\tdt16_offset\tdt16_bytes\tdt16_records\tsha256\n' > "$FETCHED_TSV.tmp"
count=0; table_bytes=0; label_bytes=0; fetched=0
while IFS=$'\t' read -r pid stem xml_bytes dat_bytes; do
  name="$(basename "$stem")"
  lbl="$LABEL_DIR/$name.xml"
  tab="$TABLE_DIR/$name.dt16.bin"
  fetch_small "$BASE/$stem.xml" "$lbl" "$xml_bytes" -
  if ! read -r off len nrec < <(python3 -I "$CHECK" label "$lbl" "$pid" "$dat_bytes"); then
    echo "FATAL label validation failed product=$pid" >&2; exit 1
  fi
  [[ -n "${len:-}" ]] || { echo "FATAL label validation failed product=$pid" >&2; exit 1; }
  if [[ ! -s "$tab" || "$(size_of "$tab")" != "$len" ]]; then
    fetch_range "$BASE/$stem.dat" "$off" "$len" "$tab"
    if ! python3 -I "$CHECK" table "$tab.part" "$lbl"; then
      echo "FATAL DT16 table validation failed product=$pid (removing partial)" >&2
      rm -f "$tab.part"; exit 1
    fi
    mv "$tab.part" "$tab"
    fetched=$((fetched + 1))
    echo "fetched product=$pid dt16_offset=$off dt16_bytes=$len records=$nrec"
  fi
  sha="$(sha256sum "$tab" | cut -d' ' -f1)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$pid" "$name" "$off" "$len" "$nrec" "$sha" >> "$FETCHED_TSV.tmp"
  count=$((count + 1))
  table_bytes=$((table_bytes + len))
  label_bytes=$((label_bytes + xml_bytes))
done < <(awk -F'\t' 'NR > 1 {print $1 "\t" $2 "\t" $3 "\t" $4}' "$SOURCES")

if [[ "$count" != "$EXPECTED_PRODUCTS" ]]; then
  echo "FATAL processed $count products, expected $EXPECTED_PRODUCTS" >&2; exit 1
fi
mv "$FETCHED_TSV.tmp" "$FETCHED_TSV"
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$count dt16_bytes=$table_bytes label_bytes=$label_bytes fetched_now=$fetched"
