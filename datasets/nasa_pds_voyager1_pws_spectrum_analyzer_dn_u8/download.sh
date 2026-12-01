#!/usr/bin/env bash
# Fetch the 927 pinned Voyager 1 PWS spectrum-analyzer day files (TYYMMDD.DAT +
# detached .LBL) listed in sources.tsv from the NASA PDS PPI Node (UCLA),
# data set VG1-J/S/SS-PWS-2-RDR-SAFULL-V1.0, plus volume evidence files.
# Every file is pinned by exact size and the upstream MD5 from the volume's
# CHECKSUMS.TXT (itself pinned by size + MD5). Every label and every record
# of every DAT is validated before the file is accepted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_voyager1_pws_spectrum_analyzer_dn_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BASE="https://pds-ppi.igpp.ucla.edu/data/VG1-J_S_SS-PWS-2-RDR-SAFULL-V1.0"
UA="openzl-public-datasets-voyager-pws-sa/1.0"
EXPECTED_DAYS=927
EXPECTED_DAT_BYTES=492748992
EXPECTED_LBL_BYTES=952019

mkdir -p "$DOWNLOAD_DIR/evidence" "$DOWNLOAD_DIR/days" "$LOG_DIR"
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

# Liveness: one-byte range GET on the first pinned day file.
first_stem="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/DATA/FULL1/$first_stem.DAT"
echo "liveness_ok url=$BASE/DATA/FULL1/$first_stem.DAT"

# Evidence (size + MD5 pinned; MD5s of the first four match CHECKSUMS.TXT).
EV="$DOWNLOAD_DIR/evidence"
fetch_pinned "$BASE/CHECKSUMS.TXT" "$EV/CHECKSUMS.TXT" 2405005 ca82e55db2a2911462e172e6284e5742
fetch_pinned "$BASE/AAREADME.TXT" "$EV/AAREADME.TXT" 15089 4a7abe42dcc1d75d011274445ac8b082
fetch_pinned "$BASE/ERRATA.TXT" "$EV/ERRATA.TXT" 5608 b426f23f09ab7946d1ca20679e2049cb
fetch_pinned "$BASE/CATALOG/VG1_PWS_FULL_RDR_DS.CAT" "$EV/VG1_PWS_FULL_RDR_DS.CAT" 39358 89f9b41317da4643a9c20de4864a2e20
fetch_pinned "$BASE/DATA/FULL1/T7709_12/VGRPWSEL.FMT" "$EV/VGRPWSEL.FMT" 3817 0bacc3fa2d76bbfb8a77af13c0a168b1
grep -q '^4a7abe42dcc1d75d011274445ac8b082  ./AAREADME.TXT$' "$EV/CHECKSUMS.TXT"
grep -q '^89f9b41317da4643a9c20de4864a2e20  ./CATALOG/VG1_PWS_FULL_RDR_DS.CAT$' "$EV/CHECKSUMS.TXT"
grep -q 'assume no liability' "$EV/AAREADME.TXT"
grep -q 'redelivered' "$EV/ERRATA.TXT"
grep -q 'DATA_SET_ID             = "VG1-J/S/SS-PWS-2-RDR-SAFULL-V1.0"' "$EV/VG1_PWS_FULL_RDR_DS.CAT"
grep -q 'Zero values indicate' "$EV/VG1_PWS_FULL_RDR_DS.CAT"
grep -q 'remain in the data set as negative numbers' "$EV/VG1_PWS_FULL_RDR_DS.CAT"
grep -q '10-bit sums are downlinked' "$EV/VG1_PWS_FULL_RDR_DS.CAT"
[[ "$(grep -c 'SAME AS GS-3' "$EV/VG1_PWS_FULL_RDR_DS.CAT")" == 7 ]]
grep -q 'NAME                    = TELEMETRY_MODE' "$EV/VGRPWSEL.FMT"
echo "evidence_ok"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'product_id\tpath_stem\tdat_size\trecords\trecords_4s_modes\toff_day_records\ttime_anomaly_records\n' > "$plan.part"
count=0
dat_bytes=0
lbl_bytes=0
while IFS='|' read -r product stem start phase nrec dat_size dat_md5 lbl_size lbl_md5; do
  grep -q "^$dat_md5  ./DATA/FULL1/$stem.DAT\$" "$EV/CHECKSUMS.TXT" \
    || { echo "FATAL $stem.DAT MD5 not in CHECKSUMS.TXT" >&2; exit 1; }
  grep -q "^$lbl_md5  ./DATA/FULL1/$stem.LBL\$" "$EV/CHECKSUMS.TXT" \
    || { echo "FATAL $stem.LBL MD5 not in CHECKSUMS.TXT" >&2; exit 1; }
  mkdir -p "$DOWNLOAD_DIR/days/$(dirname "$stem")"
  dat="$DOWNLOAD_DIR/days/$stem.DAT"
  lbl="$DOWNLOAD_DIR/days/$stem.LBL"
  fetch_pinned "$BASE/DATA/FULL1/$stem.LBL" "$lbl" "$lbl_size" "$lbl_md5"
  python3 -I "$CHECK" label "$lbl" "$product" "$nrec" "$start" "$phase"
  new=0
  [[ -s "$dat" ]] || new=1
  fetch_pinned "$BASE/DATA/FULL1/$stem.DAT" "$dat" "$dat_size" "$dat_md5"
  if ! result="$(python3 -I "$CHECK" dat "$dat" "$product" "$nrec")"; then
    echo "FATAL semantic validation failed product=$product" >&2
    rm -f "$dat"
    exit 1
  fi
  read -r recs four offday tanom <<< "$result"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$product" "$stem" "$dat_size" "$recs" "$four" "$offday" "$tanom" >> "$plan.part"
  if (( new )); then echo "fetched product=$product bytes=$dat_size records=$recs records_4s=$four off_day=$offday time_anomalies=$tanom"; fi
  count=$((count + 1))
  dat_bytes=$((dat_bytes + dat_size))
  lbl_bytes=$((lbl_bytes + lbl_size))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $3 "|" $5 "|" $6 "|" $7 "|" $8 "|" $9 "|" $10}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_DAYS" || "$dat_bytes" != "$EXPECTED_DAT_BYTES" || "$lbl_bytes" != "$EXPECTED_LBL_BYTES" ]]; then
  echo "FATAL unexpected selection totals days=$count dat_bytes=$dat_bytes lbl_bytes=$lbl_bytes" \
    "(expected $EXPECTED_DAYS / $EXPECTED_DAT_BYTES / $EXPECTED_LBL_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$count dat_bytes=$dat_bytes lbl_bytes=$lbl_bytes"
