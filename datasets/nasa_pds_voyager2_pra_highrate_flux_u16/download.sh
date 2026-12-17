#!/usr/bin/env bash
# Fetch the 153 pinned Voyager 2 PRA high-rate 60-ms frames (C*.DAT + detached
# .LBL) of the Neptune encounter listed in sources.tsv from the NASA PDS PPI
# Node (UCLA), data set VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0, plus volume
# evidence files. Every file is pinned by exact size and the upstream MD5 from
# the volume's CHECKSUMS.TXT (itself pinned by size + MD5). Every label and
# every DAT (header frequencies, time, value range) is validated before the
# file is accepted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_voyager2_pra_highrate_flux_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BASE="https://pds-ppi.igpp.ucla.edu/data/VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0"
BASE_U="https://pds-ppi.igpp.ucla.edu/data/VG2-U-PRA-2-RDR-HIGHRATE-60MS-V1.0"
UA="openzl-public-datasets-voyager-pra/1.0"
EXPECTED_FRAMES=153
EXPECTED_DAT_BYTES=195844284
EXPECTED_LBL_BYTES=4614480

mkdir -p "$DOWNLOAD_DIR/evidence" "$DOWNLOAD_DIR/frames" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

md5_of() { md5sum "$1" | cut -c1-32; }

# fetch_pinned <url> <target> <size> <md5>: resumable, size + MD5 pinned.
fetch_pinned() {
  local url="$1" target="$2" size="$3" md5="$4"
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" == "$size" && "$(md5_of "$target")" == "$md5" ]]; then
      return 0
    fi
    echo "stale_cache $target; refetching"
    rm -f "$target"
  fi
  if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") >= size )); then
    rm -f "$target.part"
  fi
  curl --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1)) \
    --user-agent "$UA" --output "$target.part" "$url"
  local actual
  actual="$(stat -c %s "$target.part")"
  if [[ "$actual" != "$size" ]]; then
    echo "FATAL size mismatch for $url (expected $size, got $actual)" >&2
    rm -f "$target.part"
    exit 1
  fi
  if [[ "$(md5_of "$target.part")" != "$md5" ]]; then
    echo "FATAL MD5 mismatch for $url (expected $md5)" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
}

# Liveness: one-byte range GET on the first pinned frame.
first_stem="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_stem.DAT"
echo "liveness_ok url=$BASE/$first_stem.DAT"

# Evidence (size + MD5 pinned; all but CHECKSUMS.TXT match the MD5s it lists).
EV="$DOWNLOAD_DIR/evidence"
fetch_pinned "$BASE/CHECKSUMS.TXT" "$EV/CHECKSUMS.TXT" 22688 de61dac2ba64f2aa8c596defff28aeca
fetch_pinned "$BASE/AAREADME.TXT" "$EV/AAREADME.TXT" 15563 276fe6d18df7dd9e55c09058a6579a55
fetch_pinned "$BASE/ERRATA.TXT" "$EV/ERRATA.TXT" 6162 03a391566b9d026a01bf5bce34527056
fetch_pinned "$BASE/CATALOG/VG2_PRA_NEP_HRATE_DS.CAT" "$EV/VG2_PRA_NEP_HRATE_DS.CAT" 11600 fd4cb9079cbec1dc65d0b3c2e40a5e62
fetch_pinned "$BASE/INDEX/INDEX.TAB" "$EV/INDEX.TAB" 29484 1d5652e80b49ba949279204c7426c01a
# One Uranus-volume label: documents why the Uranus frames are excluded.
fetch_pinned "$BASE_U/DATA/C53XXXXX/C5318959.LBL" "$EV/URANUS_C5318959.LBL" 31120 2af96a226fdbbe4fc8e9ae78aede1ea9
grep -q '^276fe6d18df7dd9e55c09058a6579a55  ./AAREADME.TXT$' "$EV/CHECKSUMS.TXT"
grep -q '^fd4cb9079cbec1dc65d0b3c2e40a5e62  ./CATALOG/VG2_PRA_NEP_HRATE_DS.CAT$' "$EV/CHECKSUMS.TXT"
grep -q '^1d5652e80b49ba949279204c7426c01a  ./INDEX/INDEX.TAB$' "$EV/CHECKSUMS.TXT"
grep -q 'assume no liability' "$EV/AAREADME.TXT"
grep -q 'DATA_SET_ID                      = "VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0"' "$EV/VG2_PRA_NEP_HRATE_DS.CAT"
grep -q 'with 0' "$EV/VG2_PRA_NEP_HRATE_DS.CAT"
grep -q 'indicating unavailable data' "$EV/VG2_PRA_NEP_HRATE_DS.CAT"
grep -q 'calibrated measurements of the wave' "$EV/VG2_PRA_NEP_HRATE_DS.CAT"
grep -q '16 bit numbers, most significant byte first' "$EV/VG2_PRA_NEP_HRATE_DS.CAT"
grep -q 'real-time commands were issued' "$EV/URANUS_C5318959.LBL"
[[ "$(awk -F',' '$2 ~ /\/DATA\//' "$EV/INDEX.TAB" | wc -l)" == "$EXPECTED_FRAMES" ]]
echo "evidence_ok"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'product_id\tpath_stem\tstart_time\tzeros_f1\tzeros_f2\tzeros_f3\tzeros_f4\tout_of_valid_range\n' > "$plan.part"
count=0
dat_bytes=0
lbl_bytes=0
while IFS='|' read -r product stem start dat_size dat_md5 lbl_size lbl_md5; do
  grep -q "^$dat_md5  ./$stem.DAT\$" "$EV/CHECKSUMS.TXT" \
    || { echo "FATAL $stem.DAT MD5 not in CHECKSUMS.TXT" >&2; exit 1; }
  grep -q "^$lbl_md5  ./$stem.LBL\$" "$EV/CHECKSUMS.TXT" \
    || { echo "FATAL $stem.LBL MD5 not in CHECKSUMS.TXT" >&2; exit 1; }
  grep -q "\"/$stem.LBL *\"" "$EV/INDEX.TAB" \
    || { echo "FATAL $stem not listed in INDEX.TAB" >&2; exit 1; }
  dat="$DOWNLOAD_DIR/frames/$product.DAT"
  lbl="$DOWNLOAD_DIR/frames/$product.LBL"
  fetch_pinned "$BASE/$stem.LBL" "$lbl" "$lbl_size" "$lbl_md5"
  python3 -I "$CHECK" label "$lbl" "$product" "$start"
  new=0
  [[ -s "$dat" ]] || new=1
  fetch_pinned "$BASE/$stem.DAT" "$dat" "$dat_size" "$dat_md5"
  if ! result="$(python3 -I "$CHECK" dat "$dat" "$product" "$start")"; then
    echo "FATAL semantic validation failed product=$product" >&2
    rm -f "$dat"
    exit 1
  fi
  read -r z1 z2 z3 z4 oor <<< "$result"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$product" "$stem" "$start" "$z1" "$z2" "$z3" "$z4" "$oor" >> "$plan.part"
  if (( new )); then echo "fetched product=$product start=$start zeros=$z1/$z2/$z3/$z4 out_of_range=$oor"; fi
  count=$((count + 1))
  dat_bytes=$((dat_bytes + dat_size))
  lbl_bytes=$((lbl_bytes + lbl_size))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $3 "|" $6 "|" $7 "|" $8 "|" $9}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_FRAMES" || "$dat_bytes" != "$EXPECTED_DAT_BYTES" || "$lbl_bytes" != "$EXPECTED_LBL_BYTES" ]]; then
  echo "FATAL unexpected selection totals frames=$count dat_bytes=$dat_bytes lbl_bytes=$lbl_bytes" \
    "(expected $EXPECTED_FRAMES / $EXPECTED_DAT_BYTES / $EXPECTED_LBL_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID frames=$count dat_bytes=$dat_bytes lbl_bytes=$lbl_bytes"
