#!/usr/bin/env bash
# Documents (and can reproduce) how scripts/pinned_files.tsv was resolved:
# fetch the IA item metadata, apply the selection rule (every third track
# starting at 03: 3, 6, ..., 30 of the 31 original 24-bit FLACs), read the first 8 KiB of each
# selected FLAC with a range request and parse its STREAMINFO.
# Usage: bash scripts/discover.sh WORK_DIR > pinned_files.candidate.tsv
# Metadata-sized probes only (10 x 8 KiB); not part of the download contract.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:?usage: discover.sh WORK_DIR}"
mkdir -p "$WORK/headers"
curl -fsSL --retry 5 --retry-all-errors --max-time 120 -o "$WORK/meta.json" \
  "https://archive.org/metadata/OpenGoldbergVariations"
python3 -I "$HERE/goldberg.py" discover --meta "$WORK/meta.json" --list-urls |
  while IFS=$'\t' read -r md5 url; do
    [ -s "$WORK/headers/$md5.bin" ] && continue
    curl -fsSL --retry 5 --retry-all-errors --max-time 60 -r 0-8191 -o "$WORK/headers/$md5.bin" "$url" </dev/null
  done
python3 -I "$HERE/goldberg.py" discover --meta "$WORK/meta.json" --headers-dir "$WORK/headers"
