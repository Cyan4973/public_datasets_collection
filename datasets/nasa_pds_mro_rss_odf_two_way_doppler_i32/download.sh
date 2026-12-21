#!/usr/bin/env bash
# MRO RSS Mars gravity raw data archive (PDS Geosciences MRO-M-RSS-1-MAGR-V1.0,
# volume mrors_0xxx): fetch the 590 DSN Orbit Data Files pinned in sources.tsv
# (.odf + PDS3 .lbl, each pinned by size and by the MD5 of the official volume
# manifest mrors_0xxx_261202.md5), plus that manifest and aareadme.txt as
# evidence. Every ODF is structurally validated (label pointers, FILE_RECORDS,
# group headers, format id, track decode) before it is accepted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_mro_rss_odf_two_way_doppler_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ODF_DIR="$DOWNLOAD_DIR/odf"
EVID_DIR="$DOWNLOAD_DIR/evidence"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
ODF_PY="$RECIPE_DIR/scripts/odf.py"
VOL="https://pds-geosciences.wustl.edu/mro/mro-m-rss-1-magr-v1"
BASE="$VOL/mrors_0xxx/odf"
UA="openzl-public-datasets-mro-rss-odf/1.0"
EXPECTED_FILES=590

mkdir -p "$ODF_DIR" "$EVID_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

md5_of() { md5sum "$1" | cut -d' ' -f1; }
size_of() { stat -c %s "$1"; }

# fetch <url> <target> <size> <md5>: resumable curl into <target>.part with
# stall-based limits (no --max-time), then exact size + MD5 check and rename.
fetch() {
  local url="$1" target="$2" size="$3" md5="$4" try
  if [[ -f "$target" && "$(size_of "$target")" == "$size" && "$(md5_of "$target")" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target"
  for try in 1 2 3; do
    if [[ -f "$target.part" ]] && (( $(size_of "$target.part") >= size )); then
      [[ "$(size_of "$target.part")" == "$size" && "$(md5_of "$target.part")" == "$md5" ]] || rm -f "$target.part"
    fi
    if [[ ! -f "$target.part" || "$(size_of "$target.part")" != "$size" ]]; then
      curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" && "$(size_of "$target.part")" == "$size" && "$(md5_of "$target.part")" == "$md5" ]]; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "retry url=$url have=$( [[ -f "$target.part" ]] && size_of "$target.part" || echo 0)/$size try=$try"
    # A wrong-size or wrong-MD5 complete payload (e.g. an IIS HTML error page)
    # must not be resumed.
    if [[ -f "$target.part" ]] && (( $(size_of "$target.part") >= size )); then rm -f "$target.part"; fi
    sleep $((try * 10))
  done
  echo "FATAL could not fetch $url with size $size and MD5 $md5" >&2
  exit 1
}

# --- Liveness: one-byte range GET on the first pinned ODF -------------------
first_stem="$(awk -F'\t' 'NR==2 {print $1}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_stem.odf"
echo "liveness_ok url=$BASE/$first_stem.odf"

# --- Evidence: volume MD5 manifest (release 79, 2026-12-02) and aareadme.txt --
fetch "$VOL/mrors_0xxx_261202.md5" "$EVID_DIR/mrors_0xxx_261202.md5" 6260324 60ab7330d1673feef1eb7f21479e95f7
fetch "$VOL/mrors_0xxx/aareadme.txt" "$EVID_DIR/aareadme.txt" 16148 dc4a6ec28acf9d13da938a300e4cce56
grep -q 'MRO-M-RSS-1-MAGR-V1.0' "$EVID_DIR/aareadme.txt" || { echo "FATAL aareadme.txt lacks data set id" >&2; exit 1; }
# Every pinned (file, MD5) pair must appear in the official volume manifest.
awk -F'\t' 'NR > 1 {print toupper($3) "  mrors_0xxx\\odf\\" $1 ".odf"; print toupper($5) "  mrors_0xxx\\odf\\" $1 ".lbl"}' \
  "$SOURCES" | sort > "$DOWNLOAD_DIR/pinned_md5.txt"
tr -d '\r' < "$EVID_DIR/mrors_0xxx_261202.md5" | sort > "$DOWNLOAD_DIR/manifest_sorted.txt"
missing="$(comm -23 "$DOWNLOAD_DIR/pinned_md5.txt" "$DOWNLOAD_DIR/manifest_sorted.txt" | wc -l)"
if [[ "$missing" != "0" ]]; then
  echo "FATAL $missing pinned MD5 lines not found in mrors_0xxx_261202.md5" >&2
  comm -23 "$DOWNLOAD_DIR/pinned_md5.txt" "$DOWNLOAD_DIR/manifest_sorted.txt" | head >&2
  exit 1
fi
rm -f "$DOWNLOAD_DIR/manifest_sorted.txt"
echo "md5_manifest_ok pinned_lines=$(wc -l < "$DOWNLOAD_DIR/pinned_md5.txt")"

# --- Per ODF: label + data file, validated -----------------------------------
printf 'stem\todf_bytes\todf_md5\tlbl_bytes\tlbl_md5\tcheck\n' > "$DOWNLOAD_DIR/download_inventory.tsv.tmp"
count=0; bytes=0
while IFS=$'\t' read -r stem odf_bytes odf_md5 lbl_bytes lbl_md5; do
  fetch "$BASE/$stem.lbl" "$ODF_DIR/$stem.lbl" "$lbl_bytes" "$lbl_md5"
  fetch "$BASE/$stem.odf" "$ODF_DIR/$stem.odf" "$odf_bytes" "$odf_md5"
  if ! chk="$(python3 -I "$ODF_PY" check "$ODF_DIR/$stem.lbl" "$ODF_DIR/$stem.odf" "$stem")"; then
    echo "FATAL structural check failed for $stem" >&2; exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$stem" "$odf_bytes" "$odf_md5" "$lbl_bytes" "$lbl_md5" "$chk" \
    >> "$DOWNLOAD_DIR/download_inventory.tsv.tmp"
  count=$((count + 1)); bytes=$((bytes + odf_bytes + lbl_bytes))
  if (( count % 25 == 0 )); then echo "[$(date -Is)] progress files=$count bytes=$bytes last=$chk"; fi
done < <(awk -F'\t' 'NR > 1 {print $1 "\t" $2 "\t" $3 "\t" $4 "\t" $5}' "$SOURCES")

if [[ "$count" != "$EXPECTED_FILES" ]]; then
  echo "FATAL processed $count files, expected $EXPECTED_FILES" >&2; exit 1
fi
mv "$DOWNLOAD_DIR/download_inventory.tsv.tmp" "$DOWNLOAD_DIR/download_inventory.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
