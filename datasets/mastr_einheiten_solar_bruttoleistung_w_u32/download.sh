#!/usr/bin/env bash
# Fetch only the EinheitenSolar_* byte range (66 contiguous members, 1,098,733,261 bytes)
# plus the central-directory tail (46,009 bytes) of the pinned Bundesnetzagentur MaStR
# Gesamtdatenexport of 2026-10-01, and the matching 1.5 MB export documentation (XSD).
# The full 3.2 GB zip is never downloaded and the 22 GB UTF-16 XML is never extracted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mastr_einheiten_solar_bruttoleistung_w_u32"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-mastr-download/1.0"

PAGE_URL="https://www.marktstammdatenregister.de/MaStR/Datendownload"
PINNED_ZIP_URL="https://download.marktstammdatenregister.de/Stichtag/Gesamtdatenexport_20261001_26.1.zip"
ZIP_TOTAL=3218297640
CD_OFFSET=3218251631
CD_SHA256="7f2fa3f2aa8689b0189fed295f0d77ddb12c8c7feadf936a758c54ca05641f2d"
SOLAR_START=673446492
SOLAR_END_INCL=1772179752
SOLAR_LEN=$((SOLAR_END_INCL - SOLAR_START + 1))
CHUNK=$((64 * 1024 * 1024))
DOC_URL="https://download.marktstammdatenregister.de/Stichtag/Dokumentation%20MaStR%20Gesamtdatenexport%2001-10-2026.zip"
DOC_SIZE=1495943
DOC_SHA256="1ee07d343075c0cdc4ae023da5b127849b43ac2bd9ae92d228d916418fdfd26a"

mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL=(curl --globoff --fail --silent --show-error --location --user-agent "$UA"
      --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120)

# 1. Resolve the 2026-10-01 Stichtag export URL from the download page (older Stichtag
#    exports get renamed with a _<hash> suffix); fall back to the pinned name.
ZIP_URL=""
if "${CURL[@]}" --max-time 120 -o "$DL_DIR/datendownload_page.html.part" "$PAGE_URL"; then
  mv "$DL_DIR/datendownload_page.html.part" "$DL_DIR/datendownload_page.html"
  ZIP_URL="$(grep -o 'https://download\.marktstammdatenregister\.de/Stichtag/Gesamtdatenexport_20261001_[A-Za-z0-9._]*\.zip' \
    "$DL_DIR/datendownload_page.html" | sort -u | head -n 1 || true)"
  if grep -q 'Datenlizenz Deutschland' "$DL_DIR/datendownload_page.html"; then
    echo "license_line_present=Datenlizenz Deutschland – Namensnennung – Version 2.0"
  else
    echo "WARNING: licence line not found on download page" >&2
  fi
fi
if [[ -z "$ZIP_URL" ]]; then
  echo "page scrape found no 20261001 Stichtag link; using pinned URL"
  ZIP_URL="$PINNED_ZIP_URL"
fi
echo "zip_url=$ZIP_URL"

# 2. Liveness + total size via a one-byte range GET (Content-Range carries the total).
HDRS="$("${CURL[@]}" --max-time 120 -r 0-0 -D - -o /dev/null "$ZIP_URL")"
TOTAL="$(printf '%s\n' "$HDRS" | tr -d '\r' | awk -F'/' 'tolower($0) ~ /^content-range:/ {print $NF}' | tail -n 1)"
[[ "$TOTAL" == "$ZIP_TOTAL" ]] || { echo "zip total size '$TOTAL' != $ZIP_TOTAL (export changed?)" >&2; exit 1; }
echo "zip_total_bytes=$TOTAL"

# 3. Central-directory tail (EOCD + 440 entries), pinned by SHA-256.
CD_FILE="$DL_DIR/central_directory_tail.bin"
if [[ ! -s "$CD_FILE" ]] || [[ "$(sha256sum "$CD_FILE" | awk '{print $1}')" != "$CD_SHA256" ]]; then
  "${CURL[@]}" --max-time 300 -r "$CD_OFFSET-$((ZIP_TOTAL - 1))" -o "$CD_FILE.part" "$ZIP_URL"
  mv "$CD_FILE.part" "$CD_FILE"
fi
[[ "$(sha256sum "$CD_FILE" | awk '{print $1}')" == "$CD_SHA256" ]] || { echo "central directory SHA-256 mismatch" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/check_download.py" cd "$CD_FILE"

# 4. EinheitenSolar byte range, resumable in 64 MiB pieces appended to a .part file.
RANGE_FILE="$DL_DIR/einheiten_solar_range.bin"
if [[ -s "$RANGE_FILE" && "$(stat -c %s "$RANGE_FILE")" == "$SOLAR_LEN" ]]; then
  echo "cache_hit range bytes=$SOLAR_LEN"
else
  PART="$RANGE_FILE.part"
  PIECE="$DL_DIR/piece.tmp"
  touch "$PART"
  while :; do
    have="$(stat -c %s "$PART")"
    (( have <= SOLAR_LEN )) || { echo "range .part larger than expected; delete it" >&2; exit 1; }
    (( have < SOLAR_LEN )) || break
    a=$((SOLAR_START + have))
    b=$((a + CHUNK - 1)); (( b <= SOLAR_END_INCL )) || b=$SOLAR_END_INCL
    want=$((b - a + 1))
    rm -f "$PIECE"
    code="$("${CURL[@]}" --max-filesize $((CHUNK + 1)) -r "$a-$b" -w '%{http_code}' -o "$PIECE" "$ZIP_URL")"
    got="$(stat -c %s "$PIECE")"
    [[ "$code" == "206" && "$got" == "$want" ]] || { echo "piece $a-$b failed: http=$code bytes=$got" >&2; rm -f "$PIECE"; exit 1; }
    cat "$PIECE" >> "$PART"
    rm -f "$PIECE"
    echo "[$(date -Is)] range progress $((have + want))/$SOLAR_LEN"
  done
  mv "$PART" "$RANGE_FILE"
fi
python3 -I "$RECIPE_DIR/scripts/check_download.py" range "$CD_FILE" "$RANGE_FILE"

# 5. Export documentation (PDF + XSD) for the same Stichtag, pinned by size and SHA-256.
DOC_FILE="$DL_DIR/dokumentation_gesamtdatenexport_2026-10-01.zip"
if [[ ! -s "$DOC_FILE" ]] || [[ "$(sha256sum "$DOC_FILE" | awk '{print $1}')" != "$DOC_SHA256" ]]; then
  "${CURL[@]}" --max-time 600 -o "$DOC_FILE.part" "$DOC_URL"
  mv "$DOC_FILE.part" "$DOC_FILE"
fi
[[ "$(stat -c %s "$DOC_FILE")" == "$DOC_SIZE" ]] || { echo "documentation size mismatch" >&2; exit 1; }
[[ "$(sha256sum "$DOC_FILE" | awk '{print $1}')" == "$DOC_SHA256" ]] || { echo "documentation SHA-256 mismatch" >&2; exit 1; }

printf 'zip_url\t%s\nzip_total_bytes\t%s\ncd_sha256\t%s\nsolar_range\t%s-%s\ndoc_sha256\t%s\n' \
  "$ZIP_URL" "$TOTAL" "$CD_SHA256" "$SOLAR_START" "$SOLAR_END_INCL" "$DOC_SHA256" > "$DL_DIR/download_manifest.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID range_bytes=$SOLAR_LEN"
