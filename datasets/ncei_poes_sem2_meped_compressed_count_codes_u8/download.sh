#!/usr/bin/env bash
# Download the pinned NOAA POES/MetOp SEM-2 Level-0b day files (one
# satellite-day per SEM-2 satellite per calendar quarter, sources.tsv) from
# NCEI, plus the license evidence, and validate every payload (exact size,
# 2544-byte record framing, >= 2600 records, frame/minor-frame/pad-flag
# structure, satellite id and date, optional pinned SHA-256).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_poes_sem2_meped_compressed_count_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://www.ncei.noaa.gov/data/poes-metop-space-environment-monitor/access/l0b/v01r00/"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncei:952891654707466/xml"
UNPACKER_URL="https://www.ncei.noaa.gov/data/poes-metop-space-environment-monitor/doc/src/SoftwareNOAA15+/unpackSem2_v2.c"
SOURCES_SHA256="545e1c3b36f12945dda7eaf41ef79fddb252efb2e3a0d046c878aee150657990"
USER_AGENT="openzl-public-datasets-poes-sem2/1.0"

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/doc" "$DOWNLOAD_DIR/bin" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/sem2.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || die "sources.tsv differs from the pinned list"

# 1. License evidence: NCEI ISO 19115 record of the collection 'POES Space
#    Environment Monitor, Energetic Particles' (doi:10.7289/V5JS9NC6), and the
#    official SEM-2 archive unpacker that documents the record layout.
fetch_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
fetch_small "$ISO_URL" "$DOWNLOAD_DIR/license/ncei_iso_952891654707466.xml"
fetch_small "$UNPACKER_URL" "$DOWNLOAD_DIR/doc/unpackSem2_v2.c"
for pat in "Use Constraints: None" "Access Constraints: No Constraints" \
           "POES Space Environment Monitor, Energetic Particles" "10.7289/V5JS9NC6" "SEM-2"; do
  grep -qF "$pat" "$DOWNLOAD_DIR/license/ncei_iso_952891654707466.xml" \
    || die "ISO record no longer contains '$pat'"
done
for pat in "rec.mep0[jj][k] = cnvrt[arc[mp0+1032]]" "rec.mep90[jj][k] = cnvrt[arc[mp90+1068]]" \
           "arc[n+40*i+260]" "arc[mp0+1184]" "arc[mp0+1336]" "arc[mp0+1488]" "fread(arc, sizeof(unsigned char),2544,fp)"; do
  grep -qF "$pat" "$DOWNLOAD_DIR/doc/unpackSem2_v2.c" || die "unpackSem2_v2.c no longer contains '$pat'"
done
echo "license evidence ok"

# 2. Liveness: one-byte range GET of the first pinned file.
first_path="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f7)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$BASE$first_path" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $BASE$first_path returned HTTP $code"

# 3. Whole day files, resumable; size and structure checked before rename.
OBS="$DOWNLOAD_DIR/sha256_observed.tsv"
: > "$OBS.tmp"
total=$(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1))
n=0
while IFS=$'\t' read -r sat _code _year _q date file path size _lm sha; do
  [ "$sat" = "satellite" ] && continue
  n=$((n + 1))
  mkdir -p "$DOWNLOAD_DIR/bin/$sat"
  out="$DOWNLOAD_DIR/bin/$sat/$file"
  ymd="${date//-/}"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "[$n/$total] have $sat/$file"
  else
    part="$out.part"
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
      curl --fail --silent --show-error --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --user-agent "$USER_AGENT" --output "$part" "$BASE$path" < /dev/null
    fi
    [ "$(stat -c %s "$part")" = "$size" ] || { rm -f "$part"; die "$path: size $(stat -c %s "$part") != pinned $size"; }
    "${TOOL[@]}" validate "$part" --date "$ymd" < /dev/null > /dev/null || { rm -f "$part"; die "$path: structural validation failed"; }
    mv "$part" "$out"
    echo "[$n/$total] got $sat/$file ($size bytes)"
  fi
  got="$("${TOOL[@]}" sha256 "$out" < /dev/null)"
  if [ -n "$sha" ] && [ "$sha" != "-" ] && [ "$got" != "$sha" ]; then
    die "$path: sha256 $got != pinned $sha (delete the file and re-run)"
  fi
  printf '%s\t%s\n' "$path" "$got" >> "$OBS.tmp"
done < "$RECIPE_DIR/sources.tsv"
[ "$n" = "$total" ] && [ "$n" -ge 50 ] || die "sources.tsv listed $n files"
mv "$OBS.tmp" "$OBS"

# 4. Semantic validation of every file plus cross-file satellite-id checks.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
