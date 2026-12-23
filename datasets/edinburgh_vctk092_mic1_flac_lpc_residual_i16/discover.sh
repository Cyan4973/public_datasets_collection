#!/usr/bin/env bash
# One-time resolution of sources.tsv (already committed with the recipe; not
# part of the download/build/verify path).
#
# 1. Tail range of VCTK-Corpus-0.92.zip (12,911,844 bytes from the central
#    directory offset to EOF): ZIP64 locator + end record + 133,135-entry
#    central directory, parsed with ZIP64 extra fields.
# 2. Deterministic selection: per speaker (110, sorted by id), 6 mic1 files
#    from wav48_silence_trimmed, evenly spaced over the name-sorted mic1 list.
# 3. For each selected member, a 4 KiB range at its local-header offset gives
#    the real local extra-field length (it differs from the central directory)
#    and, after a partial inflate, the FLAC STREAMINFO / VORBIS_COMMENT, which
#    must be the pinned libFLAC 1.3.1 profile. total_samples and the
#    STREAMINFO MD5 are pinned in sources.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-/tmp/autocollect/edinburgh_vctk092_mic1_flac_lpc_residual_i16/discover}"
ARCHIVE_URL="https://datashare.ed.ac.uk/server/api/core/bitstreams/535f4286-e54c-4038-838c-a02285e32cb2/content"
ARCHIVE_BYTES=11747302977
CD_OFFSET=11734391133
PER_SPEAKER=6
UA="openzl-public-datasets-vctk-residual/1.0"
HELPER="$RECIPE_DIR/scripts/vctk_zip.py"
mkdir -p "$WORK/heads"

curl -fsS -L --retry 8 --retry-delay 5 --retry-all-errors -A "$UA" \
  -r "$CD_OFFSET-$((ARCHIVE_BYTES - 1))" -o "$WORK/zip_tail.bin" "$ARCHIVE_URL"
python3 -I "$HELPER" centraldir --tail "$WORK/zip_tail.bin" --out "$WORK/central_directory.tsv"
python3 -I "$HELPER" select --cd "$WORK/central_directory.tsv" --per-speaker "$PER_SPEAKER" --out "$WORK/selection.tsv"

export ARCHIVE_URL UA WORK
awk -F'\t' 'NR > 1 { print $2 "\t" $3 }' "$WORK/selection.tsv" \
  | xargs -P 8 -L 1 -d '\n' bash -c '
      IFS=$'"'"'\t'"'"' read -r member lho <<< "$1"
      out="$WORK/heads/${member##*/}.head"
      [ -s "$out" ] && exit 0
      curl -fsS -L --retry 8 --retry-delay 5 --retry-all-errors -A "$UA" \
        -r "$lho-$((lho + 4095))" -o "$out.part" "$ARCHIVE_URL" && mv "$out.part" "$out"' _

python3 -I "$HELPER" pin --selection "$WORK/selection.tsv" --heads-dir "$WORK/heads" --out "$RECIPE_DIR/sources.tsv"
