#!/usr/bin/env bash
# Fetch the SUVI L2 thematic maps pinned in sources.tsv (GOES-16/18/19, one map
# per satellite and selection day, see discover.sh) from the anonymous NOAA NCEI
# Satellite Space Weather archive bucket, plus rights/documentation evidence,
# and reject semantically invalid payloads:
#   - exact pinned size (1,653,120 bytes) and MD5 equal to the pinned S3 ETag
#   - primary HDU SIMPLE=T, BITPIX=8, NAXIS=2, 1280x1280, no BZERO/BSCALE/BLANK,
#     TITLE 'SUVI Level 2 Thematic Map Image', DATE-BEG and INST_ID matching the
#     file name and satellite, FITS DATASUM of image and label table recomputed
#   - BINTABLE label table identical to the pinned NCEI code table
#   - every pixel code in {0,1,3,4,5,6,7,8,9}
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_goesr_suvi_l2_thematic_map_feature_class_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/suvi_fits.py"
BUCKET="https://archive.data.noaa.gov/satellite-spaceweather"
ISO_URL="https://www.ncei.noaa.gov/access/metadata/landing-page/bin/iso?id=gov.noaa.ncei.swx:suvi-l2-goesr&view=xml"
README_URL="$BUCKET/GOES-R/docs/SUVI/GOES-R_SUVI_L2_Full_Maturity_ReadMe.pdf"
README_MD5="c791c1695d5a975cf4ab3588baa6978c"
UA="openzl-public-datasets-suvi-thmap/1.0"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-10}"

mkdir -p "$DOWNLOAD_DIR/fits" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

small_get() {  # small evidence documents only
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --connect-timeout 30 --max-time 300 --max-filesize 5000000 \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# --- rights and documentation evidence -------------------------------------
small_get "$ISO_URL" "$DOWNLOAD_DIR/evidence/ncei_iso_suvi-l2-goesr.xml"
small_get "$README_URL" "$DOWNLOAD_DIR/evidence/GOES-R_SUVI_L2_Full_Maturity_ReadMe.pdf"
python3 -I - "$DOWNLOAD_DIR/evidence" "$README_MD5" <<'EOF'
import hashlib, os, re, sys
ev, readme_md5 = sys.argv[1], sys.argv[2]
raw = open(os.path.join(ev, "ncei_iso_suvi-l2-goesr.xml"), encoding="utf-8", errors="replace").read()
iso = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw))
for needle in ["gov.noaa.ncei.swx:suvi-l2-goesr", "10.25921/D60Q-G238",
               "Cite this when SUVI L2 data is used as a source: Darnel, Jonathan; Seaton, Daniel; Hsu, Vicki (2018)",
               "Distribution liability: NOAA and NCEI make no warranty"]:
    if needle not in iso:
        sys.exit(f"FATAL: NCEI ISO record lacks {needle!r}")
pdf = open(os.path.join(ev, "GOES-R_SUVI_L2_Full_Maturity_ReadMe.pdf"), "rb").read()
if not pdf.startswith(b"%PDF"):
    sys.exit("FATAL: SUVI L2 ReadMe is not a PDF")
if hashlib.md5(pdf).hexdigest() != readme_md5:
    sys.exit("FATAL: SUVI L2 ReadMe changed since review (data use policy must be re-read)")
print("evidence ok: NCEI ISO record (id, DOI, citation request, liability disclaimer); SUVI L2 ReadMe (Nov 2026) md5 pinned")
EOF

# --- map files --------------------------------------------------------------
# fetch_file URL OUT SIZE: resumable whole-file download into OUT.part; stalls
# abort via --speed-limit/--speed-time and the next attempt resumes with -C -.
fetch_file() {
  local url="$1" out="$2" size="$3" part="$2.part" attempt=0 have rc
  while :; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" -eq "$size" ] && break
    if [ "$have" -gt "$size" ]; then
      echo "partial $part larger than $size bytes; restarting"
      rm -f "$part"
      have=0
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: $(basename "$out") incomplete after $MAX_ATTEMPTS attempts ($have/$size bytes)" >&2
      return 1
    fi
    [ "$attempt" -gt 1 ] && echo "fetch attempt=$attempt have=$have/$size $(basename "$out")"
    set +e
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((size + 65536))" \
      --user-agent "$UA" --output "$part" "$url"
    rc=$?
    set -e
    if [ "$rc" -ne 0 ]; then
      echo "curl exit $rc for $(basename "$out"); retrying"
      sleep $((attempt * 5 < 60 ? attempt * 5 : 60))
    fi
  done
  mv "$part" "$out"
}

count=0
while IFS=$'\t' read -r sat day start prefix version filename key url size etag lm inst orb src examined; do
  [ "$sat" = "satellite" ] && continue
  [ -n "$sat" ] || continue
  case "$filename" in
    "${prefix}_suvi-l2-thmap_g${sat}_s${start}Z_e"*"Z_v${version}.fits") ;;
    *) echo "FATAL: $filename does not match satellite/start/prefix/version columns" >&2; exit 1 ;;
  esac
  [ "$url" = "$BUCKET/$key" ] && [ "${key##*/}" = "$filename" ] || { echo "FATAL: unexpected URL $url" >&2; exit 1; }
  out="$DOWNLOAD_DIR/fits/$filename"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" -eq "$size" ]; then
    echo "cache_hit $filename"
  else
    rm -f "$out"
    fetch_file "$url" "$out" "$size"
  fi
  if ! line="$(python3 -I "$HELPER" validate --file "$out" --size "$size" --md5 "$etag" --satellite "$sat" --start "$start")"; then
    echo "FATAL: $filename failed validation; removing it so a rerun refetches" >&2
    rm -f "$out"
    exit 1
  fi
  echo "ok $filename $line"
  count=$((count + 1))
done < "$SOURCES"

expected="$(($(grep -c . "$SOURCES") - 1))"
if [ "$count" -ne "$expected" ]; then
  echo "FATAL: validated $count files, expected $expected" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count"
