#!/usr/bin/env bash
# Documents (and reproduces) how scripts/k3_micrographs.tsv was resolved.
# Uses only the Apache listing and small range requests: for each of the 20
# selected micrographs (bin centres of 20 equal bins over the 6,120 name-sorted
# files) it records HEAD Content-Length, the SHA-256 of bytes 0-1023 (the MRC
# header, which must parse as mode 12 5760x4092) and the SHA-256 of the 65,536
# bytes starting at the centre image row 2046 (byte 23,570,944).
# Whole-file SHA-256 values are not published by EMPIAR; they are recorded from
# the first verified download (column file_sha256) and enforced afterwards.
# Usage: bash discover.sh [OUT_TSV]   (default: print to stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$RECIPE_DIR/scripts/k3_micrographs.py"
BASE="https://ftp.ebi.ac.uk/empiar/world_availability/12646/data/micrographs"
UA="openzl-public-datasets-acquisition/1.0"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/empiar12646_discover.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
OUT="${1:-/dev/stdout}"

get() {  # get URL OUT [RANGE]
  local range=()
  [[ -n "${3:-}" ]] && range=(--range "$3")
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --max-time 300 --user-agent "$UA" "${range[@]}" --output "$2" "$1"
}

get "$BASE/" "$WORK/listing.html"
n_listed="$(grep -c '20240314LM_[0-9]\{5\}\.mrc"' "$WORK/listing.html" || true)"
echo "listing: $n_listed micrographs" >&2

read -r FILE_SIZE _HB PROBE_START PROBE_BYTES _COUNT < <(python3 "$PY" constants)
{
  printf 'slot\tlisting_index\tfile_name\tsize_bytes\theader_sha256\tprobe_sha256\tfile_sha256\n'
  while IFS=$'\t' read -r slot _idx name; do
    size="$(curl --fail --silent --show-error --location --head --retry 10 --retry-delay 5 --retry-all-errors \
      --max-time 120 --user-agent "$UA" "$BASE/$name" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    get "$BASE/$name" "$WORK/h.bin" "0-1023"
    get "$BASE/$name" "$WORK/p.bin" "$PROBE_START-$((PROBE_START + PROBE_BYTES - 1))"
    python3 "$PY" pin-row "$slot" "$name" "$size" "$WORK/h.bin" "$WORK/p.bin"
    echo "pinned slot $slot $name" >&2
  done < <(python3 "$PY" select)
} > "$OUT"
