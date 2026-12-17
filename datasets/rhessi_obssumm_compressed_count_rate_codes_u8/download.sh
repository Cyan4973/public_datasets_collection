#!/usr/bin/env bash
# Fetch the pinned 256 KiB prefix (bytes 0-262143) of 1,934 RHESSI daily
# observing-summary FITS files (every 3rd day, 2002-02-12..2017-12-31).
# The prefix holds the primary header, ID/info tables, HSI_OBSSUMMRATEINFO and
# the complete HSI_OBSSUMMRATEDATA table (ends at byte ~228,960); the
# mod-variance, ephemeris and flag extensions that follow are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rhessi_obssumm_compressed_count_rate_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
# Official RHESSI data mirrors carrying the identical hessidata tree. HESPERIA
# (GSFC) began answering every request with an empty reply (curl 52) during the
# first driver run, so the UC Berkeley SSL mirror is tried first (plain HTTP:
# its HTTPS endpoint refuses TLS through the proxy) and HESPERIA second.
# Integrity does not rest on the transport: every prefix is FITS-validated and,
# once pinned, checked against pinned_ranges.sha256. Prefixes fetched from both
# mirrors were compared byte-for-byte during the build-phase repair.
MIRRORS=(
  "http://hessi.ssl.berkeley.edu/hessidata/metadata/catalog"
  "https://hesperia.gsfc.nasa.gov/hessidata/metadata/catalog"
)
FILES_TSV="$RECIPE_DIR/files.tsv"
FILES_TSV_SHA256="ae46a147b6869df3ddead446738b68d707b5938d387541cd5cd9db8c04c3caf9"
EXPECTED_FILES=1934
RANGE_END=262143
RANGE_BYTES=262144
POLITE_DELAY="${POLITE_DELAY:-0.5}"
UA="openzl-public-datasets-rhessi-obssumm/1.0"

mkdir -p "$RANGE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

printf '%s  %s\n' "$FILES_TSV_SHA256" "$FILES_TSV" | sha256sum --check --status || {
  echo "FATAL: files.tsv does not match its pinned SHA-256" >&2; exit 1; }
[ "$(wc -l < "$FILES_TSV" | tr -d ' ')" = "$EXPECTED_FILES" ] || { echo "FATAL: files.tsv row count" >&2; exit 1; }

# 1. Catalog listing (~4.3 MB): confirm every pinned file name is still published.
listing="$DOWNLOAD_DIR/catalog_listing.html"
if [ ! -s "$listing" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  got=0
  for base in "${MIRRORS[@]}"; do
    if curl --fail --silent --show-error --location --retry 4 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --max-time 900 --user-agent "$UA" \
        --output "$listing.part" "$base/"; then got=1; echo "listing from $base"; break; fi
    echo "WARN listing fetch failed from $base"
  done
  [ "$got" = 1 ] || { echo "FATAL: catalog listing unavailable from all mirrors" >&2; exit 1; }
  mv "$listing.part" "$listing"
fi
python3 -I - "$listing" "$FILES_TSV" <<'PY'
import re, sys
listing = open(sys.argv[1], encoding="utf-8", errors="replace").read()
listed = set(re.findall(r'href="(hsi_obssumm_\d{8}_\d{3}\.fits)"', listing))
if len(listed) < 6000:
    raise SystemExit(f"catalog listing looks wrong: only {len(listed)} hsi_obssumm files")
pinned = [line.split("\t")[1] for line in open(sys.argv[2], encoding="utf-8") if line.strip()]
missing = [name for name in pinned if name not in listed]
if missing:
    raise SystemExit(f"{len(missing)} pinned files no longer listed, e.g. {missing[:5]}")
print(f"listing_validation=ok listed={len(listed)} pinned={len(pinned)}")
PY

# 2. Byte-range prefixes, sequential with a polite delay.
meta="$DOWNLOAD_DIR/range_headers.tsv"
touch "$meta"
fetched=0; cached=0
exec 3< "$FILES_TSV"
while IFS=$'\t' read -r -u 3 day name version; do
  out="$RANGE_DIR/$name.r0-$RANGE_END"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$RANGE_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    cached=$((cached + 1)); continue
  fi
  rm -f "$out.part" "$out.hdr"
  ok=0
  for attempt in 1 2 3 4; do
    for base in "${MIRRORS[@]}"; do
      rm -f "$out.part" "$out.hdr"
      if curl --fail --silent --show-error --location \
          --retry 2 --retry-delay 3 --retry-all-errors \
          --connect-timeout 20 --max-time 120 --user-agent "$UA" \
          --range "0-$RANGE_END" --dump-header "$out.hdr" --output "$out.part" "$base/$name"; then
        status="$(grep -E '^HTTP/' "$out.hdr" | tail -1 | awk '{print $2}')"
        crange="$(grep -i '^Content-Range:' "$out.hdr" | tail -1 | tr -d '\r' | awk '{print $3}')"
        size="$(stat -c %s "$out.part")"
        total="${crange#*/}"
        if [ "$status" = "206" ] && [ "${crange%/*}" = "0-$RANGE_END" ] && [ "$size" = "$RANGE_BYTES" ] \
           && [ "$total" -gt "$RANGE_BYTES" ] 2>/dev/null; then
          lastmod="$(grep -i '^Last-Modified:' "$out.hdr" | tail -1 | tr -d '\r' | cut -d' ' -f2-)"
          printf '%s\t%s\t%s\t%s\n' "$name" "$total" "$lastmod" "${base%%/hessidata*}" >> "$meta"
          mv "$out.part" "$out"; rm -f "$out.hdr"; ok=1; break 2
        fi
        echo "WARN $name: $base status=$status content_range=$crange size=$size (attempt $attempt)"
      else
        echo "WARN $name: curl failed from $base (attempt $attempt)"
      fi
    done
    rm -f "$out.part" "$out.hdr"
    sleep $((attempt * 20))
  done
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch $name" >&2; exit 1; }
  fetched=$((fetched + 1))
  if [ $((fetched % 100)) = 0 ]; then echo "[$(date -Is)] progress fetched=$fetched cached=$cached"; fi
  sleep "$POLITE_DELAY"
done
exec 3<&-
echo "ranges fetched=$fetched cached=$cached"

# 3. Semantic validation of every prefix (FITS walk, RATEINFO/RATEDATA checks).
#    Invalid prefixes are deleted so a re-run refetches them.
python3 -I "$RECIPE_DIR/scripts/rhessi_obssumm.py" validate --files "$FILES_TSV" \
  --downloads "$DOWNLOAD_DIR" --sha-out "$DOWNLOAD_DIR/ranges.sha256" --delete-invalid

# 4. Pinned range checksums (recorded from the first complete driver run).
if [ -f "$RECIPE_DIR/pinned_ranges.sha256" ]; then
  (cd "$RANGE_DIR" && sha256sum --check --quiet "$RECIPE_DIR/pinned_ranges.sha256") || {
    echo "FATAL: range bytes differ from pinned_ranges.sha256" >&2; exit 1; }
  echo "pinned_range_checksums=ok"
else
  echo "pinned_ranges.sha256 absent; recorded $DOWNLOAD_DIR/ranges.sha256 for pinning"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
