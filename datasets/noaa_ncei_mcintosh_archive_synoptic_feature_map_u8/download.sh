#!/usr/bin/env bash
# Fetch the 50 pinned McIntosh Archive classic Level-3 FITS maps (sources.tsv:
# every 12th Carrington rotation CR1487..CR2075) from NOAA NCEI, plus the
# rights / legend evidence, and reject semantically invalid payloads:
#   - exact pinned byte size (HEAD Content-Length at discovery)
#   - full gzip decode with CRC check; primary HDU SIMPLE=T, BITPIX=8, NAXIS=2,
#     CTYPE Longitude/Latitude, no BZERO/BSCALE/BLANK, NAXIS1 x NAXIS2 equal to
#     the pinned shape, CAR_ROT equal to the file's rotation
#   - every primary pixel code in {0,2..13} (patmapcolortable.pro choice 0)
#   - pinned SHA-256 when sources.tsv carries one; otherwise the SHA-256 of
#     every validated file is recorded in downloads/<id>/sha256.tsv
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ncei_mcintosh_archive_synoptic_feature_map_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/mcintosh_fits.py"
BASE="https://www.ngdc.noaa.gov/stp/space-weather/solar-data/solar-imagery/composites/synoptic-maps/mc-intosh"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.stp.solar_imagery:Composites_Synoptic_Maps_McIntosh/xml"
DATAGOV_URL="https://catalog.data.gov/dataset/synoptic-maps-composites-observed-from-mcintosh"
COLORTABLE_URL="$BASE/documentation/software/patmapcolortable.pro"
COLORTABLE_SHA256="94a562aebc1ce9dd0e19e465f0d7a586de7e9fea1544c10aecf65408de5908fc"
HOWTO_URL="$BASE/How_to_use_this_dataset_2024.pdf"
UA="openzl-public-datasets-mcintosh/1.0"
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

# --- rights and legend evidence -------------------------------------------
small_get "$ISO_URL" "$DOWNLOAD_DIR/evidence/ncei_iso_Composites_Synoptic_Maps_McIntosh.xml"
small_get "$DATAGOV_URL" "$DOWNLOAD_DIR/evidence/datagov_synoptic-maps-composites-observed-from-mcintosh.html"
small_get "$COLORTABLE_URL" "$DOWNLOAD_DIR/evidence/patmapcolortable.pro"
small_get "$HOWTO_URL" "$DOWNLOAD_DIR/evidence/How_to_use_this_dataset_2024.pdf"
python3 -I - "$DOWNLOAD_DIR/evidence" "$COLORTABLE_SHA256" <<'EOF'
import hashlib, os, re, sys
ev, ct_sha = sys.argv[1], sys.argv[2]
def text(name):
    raw = open(os.path.join(ev, name), encoding="utf-8", errors="replace").read()
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw))
iso = text("ncei_iso_Composites_Synoptic_Maps_McIntosh.xml")
for needle in ["Synoptic Maps Composites Observed from McIntosh", "doi:10.7289/V5765CCQ",
               "Cite As: Patrick S. McIntosh, NOAA Space Environment Laboratory", "Distribution liability"]:
    if needle not in iso:
        sys.exit(f"FATAL: NCEI ISO record lacks {needle!r}")
dg = text("datagov_synoptic-maps-composites-observed-from-mcintosh.html")
for needle in ["Synoptic Maps Composites Observed from McIntosh", "creativecommons.org/publicdomain/zero/1.0"]:
    if needle not in dg:
        sys.exit(f"FATAL: data.gov catalog record lacks {needle!r}")
ct = open(os.path.join(ev, "patmapcolortable.pro"), "rb").read()
if hashlib.sha256(ct).hexdigest() != ct_sha:
    sys.exit("FATAL: patmapcolortable.pro changed (legend must be re-reviewed)")
pdf = open(os.path.join(ev, "How_to_use_this_dataset_2024.pdf"), "rb").read(8)
if not pdf.startswith(b"%PDF"):
    sys.exit("FATAL: How_to_use_this_dataset_2024.pdf is not a PDF")
print("evidence ok: NCEI ISO record (title, DOI, citation request, liability disclaimer); "
      "data.gov record declares CC0 1.0; patmapcolortable.pro sha256 pinned; how-to PDF present")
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

SHA_TSV="$DOWNLOAD_DIR/sha256.tsv"
: > "$SHA_TSV.tmp"
count=0
while IFS=$'\t' read -r cr filename url size lm naxis1 naxis2 datatyp mapper mediasrc sha; do
  [ "$cr" = "cr" ] && continue
  [ "$sha" = "-" ] && sha=""
  [ -n "$cr" ] || continue
  case "$filename" in
    ptmc_compo_sm_[0-9]*_[0-9]*_cr"$cr"_l3.fits.gz) ;;
    *) echo "FATAL: $filename is not a classic suffix-less map of CR$cr" >&2; exit 1 ;;
  esac
  [ "$url" = "$BASE/ARCHIVE/LEVEL3FITS/$filename" ] || { echo "FATAL: unexpected URL $url" >&2; exit 1; }
  out="$DOWNLOAD_DIR/fits/$filename"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" -eq "$size" ]; then
    echo "cache_hit $filename"
  else
    rm -f "$out"
    fetch_file "$url" "$out" "$size"
  fi
  if ! line="$(python3 -I "$HELPER" validate --file "$out" --cr "$cr" --naxis1 "$naxis1" --naxis2 "$naxis2" --sha256 "$sha")"; then
    echo "FATAL: $filename failed validation; removing it so a rerun refetches" >&2
    rm -f "$out"
    exit 1
  fi
  echo "ok $line"
  printf '%s\t%s\n' "$(printf '%s' "$line" | cut -f1)" "$filename" >> "$SHA_TSV.tmp"
  count=$((count + 1))
done < "$SOURCES"

expected="$(($(grep -c . "$SOURCES") - 1))"
if [ "$count" -ne "$expected" ]; then
  echo "FATAL: validated $count files, expected $expected" >&2
  exit 1
fi
mv "$SHA_TSV.tmp" "$SHA_TSV"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count"
