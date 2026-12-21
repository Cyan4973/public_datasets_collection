#!/usr/bin/env bash
# Juno FGM calibrated L3 (PDS PPI JNO-J-3-FGM-CAL-V1.0): fetch the 82
# "PC 1 SECOND" perijove products (*_pjNN_r1s_v02.lbl/.sts) pinned in
# sources.tsv, plus two small volume documents as provenance evidence.
# Never fetches the ~64 Hz full-rate *_pjNN_v0? files or the daily products.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pds_ppi_juno_fgm_perijove_1s_planetocentric_bx_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PROD_DIR="$DOWNLOAD_DIR/products"
EVID_DIR="$DOWNLOAD_DIR/evidence"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
FGM="$RECIPE_DIR/scripts/fgm.py"
BASE="https://pds-ppi.igpp.ucla.edu/data/JNO-J-3-FGM-CAL-V1.0"
UA="openzl-public-datasets-juno-fgm/1.0"
EXPECTED_PRODUCTS=82
EXPECTED_STS_BYTES=405524064

mkdir -p "$PROD_DIR" "$EVID_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

md5_of() { md5sum "$1" | cut -d' ' -f1; }
size_of() { stat -c %s "$1"; }

# fetch <url> <target> <size|-> <md5|->: resumable GET into <target>.part,
# stall-based limits (no --max-time), size and MD5 checked before rename.
fetch() {
  local url="$1" target="$2" size="$3" md5="$4"
  if [[ -s "$target" ]] && [[ "$size" == "-" || "$(size_of "$target")" == "$size" ]] && [[ "$md5" == "-" || "$(md5_of "$target")" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target"
  if [[ -f "$target.part" && "$size" != "-" ]] && (( $(size_of "$target.part") > size )); then
    rm -f "$target.part"
  fi
  if [[ "$size" == "-" ]]; then rm -f "$target.part"; fi
  if [[ -f "$target.part" && "$size" != "-" && "$(size_of "$target.part")" == "$size" ]]; then
    :  # complete partial from an interrupted run; checked below
  else
    curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
    --user-agent "$UA" --output "$target.part" "$url"
  fi
  if [[ "$size" != "-" && "$(size_of "$target.part")" != "$size" ]]; then
    echo "FATAL size mismatch for $url (expected $size, got $(size_of "$target.part"))" >&2
    rm -f "$target.part"; exit 1
  fi
  if [[ "$md5" != "-" && "$(md5_of "$target.part")" != "$md5" ]]; then
    echo "FATAL MD5 mismatch for $url (expected $md5, got $(md5_of "$target.part"))" >&2
    rm -f "$target.part"; exit 1
  fi
  mv "$target.part" "$target"
}

# --- Liveness: one-byte range GET on the first pinned product ---------------
first_stem="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_stem.sts"
echo "liveness_ok url=$BASE/$first_stem.sts"

# --- Evidence: volume readme and data set catalog (citation, DOI) -----------
# Not MD5-pinned: JNO_FGM_J_DS.CAT is re-released with every perijove delivery.
fetch "$BASE/AAREADME.TXT" "$EVID_DIR/AAREADME.TXT" - -
fetch "$BASE/CATALOG/JNO_FGM_J_DS.CAT" "$EVID_DIR/JNO_FGM_J_DS.CAT" - -
grep -q "Juno Magnetometer Calibrated (L-3) Jupiter Archive" "$EVID_DIR/AAREADME.TXT" \
  || { echo "FATAL AAREADME.TXT is not the JNOFGM_1001 volume readme" >&2; exit 1; }
grep -q '"JNO-J-3-FGM-CAL-V1.0"' "$EVID_DIR/JNO_FGM_J_DS.CAT" && grep -q "10.17189/1519711" "$EVID_DIR/JNO_FGM_J_DS.CAT" \
  || { echo "FATAL JNO_FGM_J_DS.CAT lacks the data set id / DOI" >&2; exit 1; }

# --- Products: label (MD5 from INDEX.TAB), then .sts (MD5 from the label) ----
count=0; sts_total=0; fetched=0
while IFS=$'\t' read -r pj stem lmd5 lbytes sbytes smd5 off rows; do
  name="$(basename "$stem")"
  lbl="$PROD_DIR/$name.lbl"
  sts="$PROD_DIR/$name.sts"
  fetch "$BASE/$stem.lbl" "$lbl" "$lbytes" "$lmd5"
  if ! expect="$(python3 -I "$FGM" label "$lbl" "$stem" "$pj" "$smd5" "$off" "$rows")"; then
    echo "FATAL label validation failed $name" >&2; exit 1
  fi
  if [[ "$expect" != "$sbytes" ]]; then
    echo "FATAL label geometry gives $expect bytes, sources.tsv pins $sbytes for $name" >&2; exit 1
  fi
  if [[ ! -s "$sts" ]]; then
    fetch "$BASE/$stem.sts" "$sts" "$sbytes" "$smd5"
    if ! python3 -I "$FGM" table "$sts" "$lbl" "$stem" "$pj"; then
      echo "FATAL table decode failed $name (removing)" >&2
      rm -f "$sts"; exit 1
    fi
    fetched=$((fetched + 1))
    echo "fetched perijove=$pj product=$name bytes=$sbytes"
  else
    fetch "$BASE/$stem.sts" "$sts" "$sbytes" "$smd5"
  fi
  count=$((count + 1))
  sts_total=$((sts_total + sbytes))
done < <(awk -F'\t' 'NR > 1' "$SOURCES")

if [[ "$count" != "$EXPECTED_PRODUCTS" || "$sts_total" != "$EXPECTED_STS_BYTES" ]]; then
  echo "FATAL processed $count products / $sts_total bytes, expected $EXPECTED_PRODUCTS / $EXPECTED_STS_BYTES" >&2; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$count sts_bytes=$sts_total fetched_now=$fetched"
