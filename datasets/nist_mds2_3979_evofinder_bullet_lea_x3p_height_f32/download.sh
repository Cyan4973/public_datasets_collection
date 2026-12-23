#!/usr/bin/env bash
# Download the 140 pinned <bullet>_Evo1.x3p members (ScannBI Evofinder
# 6.7.1.148 land-engraved-area scans, land index 1) from NIST mds2-3979 by
# exact ZIP byte ranges, without fetching the 1.6-3.1 GB GroupA..GroupL.zip
# outer archives (about 333 MB transferred in total).
#
# 1. Fetch the NERDm RMM record; require ark id, DOI, NIST licence URL,
#    accessLevel public, version 1.0.0, and the pinned size + SHA-256 of all
#    12 group archives (zip_archives.tsv).
# 2. Fetch each published GroupX.zip.sha256 (64 B) and require the pin. The
#    multi-GB archives are never hashed; members are pinned by CRC-32 + size
#    from the central directory instead.
# 3. For each archive: 64 KiB tail, classic EOCD (ZIP64 refused), exact
#    central directory; every 206 Content-Range total must equal the size.
# 4. Re-derive the selection and the 148-bullet roster and require them to
#    equal the pinned selection.tsv / bullet_roster.tsv / zip_archives.tsv
#    (incl. central-directory SHA-256).
# 5. For each selected member, range-GET [local header, next local header),
#    inflate, check the exact DEFLATE boundary, size, CRC-32 and data
#    descriptor, then the inner X3P: member set, md5checksum.hex, main.xml
#    regime (ScannBI Evofinder 6.7.1.148, DataType F on X/Y/Z, increment
#    3.57142857142857e-006, SizeZ 1), len(data.bin)==SizeX*SizeY*4 and its
#    MD5, canonical-NaN-only non-finite values, NaN fraction <= 0.6,
#    >= 10,000 distinct finite values. Deviating members are fatal.
# Re-runs skip members whose cached .x3p matches size + CRC-32; cached files
# not in the pinned selection are deleted. FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/zip_directory"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
X3P_DIR="$DOWNLOAD_DIR/x3p"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/evo_tool.py"
PINNED_ARCHIVES="$RECIPE_DIR/zip_archives.tsv"
PINNED_SELECTION="$RECIPE_DIR/selection.tsv"
PINNED_ROSTER="$RECIPE_DIR/bullet_roster.tsv"
EXPECTED_MEMBERS=140
# shellcheck source=scripts/fetch_lib.sh
source "$RECIPE_DIR/scripts/fetch_lib.sh"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$META_DIR" "$RANGE_DIR" "$X3P_DIR" "$DOWNLOAD_DIR/record.json"
fi
mkdir -p "$META_DIR" "$RANGE_DIR" "$X3P_DIR"

# 1. Record identity, licence and archive inventory.
evo_curl_get "$EVO_RMM_URL" "$DOWNLOAD_DIR/record.json" 5000000
python3 "$TOOL" check-record --record "$DOWNLOAD_DIR/record.json" --archives "$PINNED_ARCHIVES"

# 2. Published per-archive SHA-256 files.
cut -f1-3 "$PINNED_ARCHIVES" > "$META_DIR/inventory.tsv"
while IFS=$'\t' read -r archive _size sha; do
  evo_curl_get "$(evo_url "$archive.sha256")" "$META_DIR/$archive.sha256" 4096
  python3 "$TOOL" check-sha256 --file "$META_DIR/$archive.sha256" --expect "$sha"
done < <(tail -n +2 "$META_DIR/inventory.tsv")

# 3. Archive tails and exact central directories.
while IFS=$'\t' read -r archive size _sha; do
  evo_fetch_directory "$TOOL" "$META_DIR" "$archive" "$size"
done < <(tail -n +2 "$META_DIR/inventory.tsv")

# 4. Deterministic selection must equal the pinned tables.
python3 "$TOOL" derive --meta-dir "$META_DIR" --inventory "$META_DIR/inventory.tsv" \
  --archives-out "$META_DIR/derived_zip_archives.tsv" --selection-out "$META_DIR/derived_selection.tsv" \
  --roster-out "$META_DIR/derived_bullet_roster.tsv"
python3 "$TOOL" compare \
  --derived-archives "$META_DIR/derived_zip_archives.tsv" --pinned-archives "$PINNED_ARCHIVES" \
  --derived-selection "$META_DIR/derived_selection.tsv" --pinned-selection "$PINNED_SELECTION" \
  --derived-roster "$META_DIR/derived_bullet_roster.tsv" --pinned-roster "$PINNED_ROSTER"

declare -A ARCHIVE_SIZE
while IFS=$'\t' read -r archive size _sha; do
  ARCHIVE_SIZE["$archive"]="$size"
done < <(tail -n +2 "$META_DIR/inventory.tsv")

# 5. Exact member ranges -> validated .x3p files.
python3 "$TOOL" final-check --prune --selection "$PINNED_SELECTION" --x3p-dir "$X3P_DIR"
fetched=0
cached=0
while IFS=$'\t' read -r group bullet member lho range_end _csize usize _crc; do
  out="$X3P_DIR/${bullet}_Evo1.x3p"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$usize" ]; then
    cached=$((cached + 1))
    continue
  fi
  evo_curl_range "$(evo_url "$group.zip")" "$lho" "$range_end" \
    "$RANGE_DIR/$bullet.range" "$RANGE_DIR/$bullet.headers"
  python3 "$TOOL" extract --selection "$PINNED_SELECTION" --member "$member" \
    --headers "$RANGE_DIR/$bullet.headers" --range-file "$RANGE_DIR/$bullet.range" \
    --total "${ARCHIVE_SIZE[$group.zip]}" --out "$out"
  rm -f "$RANGE_DIR/$bullet.range" "$RANGE_DIR/$bullet.headers"
  fetched=$((fetched + 1))
done < <(tail -n +2 "$PINNED_SELECTION")
rmdir "$RANGE_DIR" 2>/dev/null || true
echo "members fetched=$fetched cached=$cached"

python3 "$TOOL" final-check --selection "$PINNED_SELECTION" --x3p-dir "$X3P_DIR"
count="$(find "$X3P_DIR" -maxdepth 1 -name '*.x3p' | wc -l | tr -d ' ')"
if [ "$count" != "$EXPECTED_MEMBERS" ]; then
  echo "FATAL: expected $EXPECTED_MEMBERS .x3p members, found $count" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
