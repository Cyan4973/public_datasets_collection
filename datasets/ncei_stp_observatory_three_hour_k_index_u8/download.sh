#!/usr/bin/env bash
# Fetch the 24 pinned long-span observatory K-index files of the NOAA NCEI
# (formerly NGDC) K_INDICES directory (scripts/pinned_files.tsv, 6,109,146
# bytes), the format notes indices.doc and readme.txt, the directory listing,
# and the NCEI ISO record G00590 that carries the rights text.
#
# A data file is accepted only when its size and SHA-256 equal the pins and
# it parses completely under the build rules (scripts/kindex.py validate:
# fixed 34-char spaced lines or 20-char packed Nagycenk lines, >= 1000 K
# values). Anything else is deleted and the run fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_stp_observatory_three_hour_k_index_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/scripts/pinned_files.tsv"
HELPER="$RECIPE_DIR/scripts/kindex.py"
BASE="https://www.ngdc.noaa.gov/stp/space-weather/geomagnetic-data/INDICES/RELATED_INDICES"
UA="openzl-public-datasets-ncei-kindex/1.0"

mkdir -p "$DOWNLOAD_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() { # url out maxbytes
  curl --fail --silent --show-error --location --retry 8 --retry-delay 5 \
    --connect-timeout 30 --max-time 600 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# Rights evidence: NCEI ISO 19115-2 record for the K-index collection.
small_get "https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.stp.indices:G00590/xml" \
  "$DOWNLOAD_DIR/docs/ncei_iso_G00590.xml" 5000000
python3 -I - "$DOWNLOAD_DIR/docs/ncei_iso_G00590.xml" <<'EOF'
import re, sys
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read()))
needles = ["gov.noaa.ngdc.stp.indices:G00590",
           "K Indices of Magnetic Activity Relative to an assumed Quiet-day",
           "Use Constraints: None", "Access Constraints: No Constraints"]
missing = [n for n in needles if n not in text]
if missing:
    sys.exit(f"FATAL: NCEI ISO record G00590 lacks expected rights/scope text: {missing}")
print("license evidence ok (G00590): 'Use Constraints: None', 'Access Constraints: No Constraints'")
EOF

# Format documentation.
small_get "$BASE/K_INDICES/indices.doc" "$DOWNLOAD_DIR/docs/indices.doc" 100000
grep -q "OBS YYMMDD K1 K2 K3 K4 K5 K6 K7 K8 SUM AK" "$DOWNLOAD_DIR/docs/indices.doc" \
  || { echo "FATAL: indices.doc lacks the documented record layout"; exit 1; }
small_get "$BASE/readme.txt" "$DOWNLOAD_DIR/docs/readme.txt" 100000

# Directory listing: every pinned file must still be listed.
small_get "$BASE/K_INDICES/" "$DOWNLOAD_DIR/docs/K_INDICES_listing.html" 2000000
missing=0
while IFS=$'\t' read -r name _rest; do
  [ "$name" = "filename" ] && continue
  if ! grep -q "href=\"$name\"" "$DOWNLOAD_DIR/docs/K_INDICES_listing.html"; then
    echo "FATAL: pinned file $name is no longer listed"
    missing=$((missing + 1))
  fi
done < "$PINS"
[ "$missing" -eq 0 ] || exit 1

expected=0
ok=0
bytes=0
while IFS=$'\t' read -r name size sha fmt codes obs sample; do
  [ "$name" = "filename" ] && continue
  expected=$((expected + 1))
  out="$DOWNLOAD_DIR/$name"
  if [ -f "$out" ] && python3 -I "$HELPER" validate --pins "$PINS" --filename "$name" --file "$out" > /dev/null 2>&1; then
    echo "have $name ($size bytes)"
  else
    rm -f "$out"
    attempt=0
    while :; do
      attempt=$((attempt + 1))
      set +e
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize "$((size + 65536))" \
        --user-agent "$UA" --output "$out.part" "$BASE/K_INDICES/$name"
      rc=$?
      set -e
      have=0
      [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
      if [ "$rc" -eq 0 ] && [ "$have" -eq "$size" ]; then
        break
      fi
      if [ "$have" -gt "$size" ] || [ "$rc" -eq 0 ]; then
        rm -f "$out.part"
      fi
      if [ "$attempt" -ge 6 ]; then
        echo "FATAL: $name incomplete after $attempt attempts (curl $rc, $have/$size bytes)"
        exit 1
      fi
      sleep $((attempt * 5))
    done
    mv "$out.part" "$out"
    if ! python3 -I "$HELPER" validate --pins "$PINS" --filename "$name" --file "$out"; then
      echo "FATAL: $name failed size/sha256/parse validation; removed"
      rm -f "$out"
      exit 1
    fi
  fi
  ok=$((ok + 1))
  bytes=$((bytes + size))
done < "$PINS"

echo "validated files: $ok/$expected ($bytes bytes)"
[ "$ok" -eq "$expected" ] || { echo "FATAL: incomplete"; exit 1; }
( cd "$DOWNLOAD_DIR" && sha256sum docs/* ) > "$LOG_DIR/docs_sha256.txt"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$ok"
