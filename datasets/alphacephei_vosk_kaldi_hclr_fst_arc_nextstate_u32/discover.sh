#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-24). Not part of the
# download/build path; re-run only to re-pin. Writes into a scratch directory.
#   1. fetch https://alphacephei.com/vosk/models and list every row with a zip
#      link and its licence cell;
#   2. keep rows whose licence cell is "Apache 2.0", "MIT" or "MIT license";
#      drop vosk-model-spk-* (speaker embedding) and vosk-recasepunc-* (text
#      models), which are not ASR decoding graphs;
#   3. for each kept zip: HEAD for the size, range-GET the last 256 KiB, parse
#      the central directory, and keep the zip only if it has
#      <model>/graph/HCLr.fst or <model>/HCLr.fst (big server models and some
#      others ship HCLG.fst instead and are skipped);
#   4. write one row per kept model with the HCLr and README member entries.
#   fst_numstates / fst_numarcs were then read from the inner ConstFst header by
#   inflating the first 64 KiB of each member (range GET) and appended.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/vosk_hclr_discover}"
mkdir -p "$WORK/tails"
curl -fsSL --max-time 120 -o "$WORK/models.html" https://alphacephei.com/vosk/models
python3 -I "$RECIPE_DIR/scripts/vosk_zip.py" models-page "$WORK/models.html" > "$WORK/rows.tsv"
: > "$WORK/probe.tsv"
while IFS=$'\t' read -r name lic url; do
  case "$lic" in "Apache 2.0"|MIT|"MIT license") ;; *) continue ;; esac
  case "$name" in vosk-model-spk*|vosk-recasepunc*) continue ;; esac
  size=$(curl -fsSIL --max-time 60 "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')
  curl -fsS --max-time 120 -r -262144 -o "$WORK/tails/$name.tail" "$url"
  printf '%s\t%s\t%s\t%s\n' "$name" "$lic" "$url" "$size" >> "$WORK/probe.tsv"
done < "$WORK/rows.tsv"
python3 -I "$RECIPE_DIR/scripts/vosk_zip.py" sources-table "$WORK/probe.tsv" "$WORK/tails" > "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv (without fst_numstates/fst_numarcs columns)"
