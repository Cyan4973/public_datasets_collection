#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata requests only; NOT part of
# the download/build/verify contract and not needed to reproduce the samples).
#
#   1. candidates.tsv = the 77 datasets selected by the accepted recipe
#      exomol_state_energy_levels_f64 (one dataset per molecule: the first in
#      exomol.all master order with 1,000-5,000,000 states), with their
#      .def.json URLs and citation notes copied from its sources.tsv.
#   2. fetch those 77 .def.json files; keep datasets that declare exactly one
#      transition file and 10,000-5,000,000 transitions (46 datasets).
#   3. fetch each kept dataset's ExoMol HTML page and collect its .trans.bz2
#      links. One link -> that is the pinned transition file (one file,
#      AsH3 CYT18, carries a __00000-07000 wavenumber-range suffix). More than
#      one link (LaO BDL lists A-X and B-X files although its .def.json declares
#      one) -> metadata inconsistent, pinned as exclude:trans_file_count and
#      not downloaded.
#   4. HEAD every transition file for Content-Length and Last-Modified.
# Output: $DATA_DIR/discover/exomol_trans_einstein_a_f32/sources.tsv, which is
# then reviewed and copied into the recipe. SHA-256 of the .trans.bz2 files
# needs the full payload, so trans_sha256 and expected_status are filled in
# after the first download/build run.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="exomol_trans_einstein_a_f32"
WORK="$DATA_ROOT/discover/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/exomol_trans.py"
UA="openzl-public-datasets-exomol-trans/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK/defjson" "$WORK/pages" "$WORK/heads"
small() { curl --fail --silent --show-error --location --retry 5 --retry-delay 2 \
  --max-time 120 --user-agent "$UA" --output "$2" "$1"; }

tail -n +2 "$RECIPE_DIR/candidates.tsv" | cut -f6 | while read -r url; do
  out="$WORK/defjson/$(basename "$url")"
  [ -s "$out" ] || small "$url" "$out"
done

python3 "$HELPER" select --candidates "$RECIPE_DIR/candidates.tsv" \
  --defjson "$WORK/defjson" --out "$WORK/selected.tsv"

tail -n +2 "$WORK/selected.tsv" | while IFS=$'\t' read -r order formula iso ds mol rest; do
  key="${iso}__${ds}"
  [ -s "$WORK/pages/$key.html" ] || small "https://www.exomol.com/data/molecules/$mol/$iso/$ds/" "$WORK/pages/$key.html"
  mapfile -t links < <(grep -o 'href="/db/[^"]*\.trans\.bz2"' "$WORK/pages/$key.html" | sed 's/^href="//; s/"$//' | sort -u)
  if [ "${#links[@]}" = 1 ]; then
    curl --fail --silent --show-error --location --head --max-time 60 --user-agent "$UA" \
      "https://www.exomol.com${links[0]}" > "$WORK/heads/$key.head"
  fi
done

python3 "$HELPER" sources --selected "$WORK/selected.tsv" --pages "$WORK/pages" \
  --heads "$WORK/heads" --defjson "$WORK/defjson" --out "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
