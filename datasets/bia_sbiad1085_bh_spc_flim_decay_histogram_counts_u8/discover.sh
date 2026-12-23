#!/usr/bin/env bash
# Documents how scripts/selection.tsv was resolved (not part of the
# download/build/verify path). Fetches the pinned S-BIAD1085 file list, probes a
# 64 KiB header prefix of every low-magnification in-vivo NADH raw .sdt file
# (166 x 64 KiB, ~10.6 MB), rejects files whose SPC setup / block layout differs
# from the shared regime, and picks K evenly spaced conforming files.
#
# Usage: bash discover.sh [scratch_dir] [K]   (default /tmp/autocollect/<id>/discover, K=14)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="bia_sbiad1085_bh_spc_flim_decay_histogram_counts_u8"
SCRATCH="${1:-/tmp/autocollect/$DATASET_ID/discover}"
K="${2:-14}"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/085/S-BIAD1085/Files"
UA="openzl-public-datasets-bia-sdt/1.0"
mkdir -p "$SCRATCH/head"

get() {  # url out [curl args...]
  local url="$1" out="$2"; shift 2
  local a
  for a in $(seq 1 12); do
    if curl -fsSL --user-agent "$UA" --retry 8 --retry-delay 10 --retry-all-errors --max-time 300 "$@" -o "$out.part" "$url"; then
      mv "$out.part" "$out"; return 0
    fi
    sleep 20
  done
  echo "FATAL: $url" >&2; return 1
}

[ -s "$SCRATCH/submission-file.json" ] || get "$BASE/submission-file.json" "$SCRATCH/submission-file.json"
python3 -I "$RECIPE_DIR/scripts/discover.py" candidates "$SCRATCH/submission-file.json" > "$SCRATCH/population.tsv"
# The front end occasionally answers 206 with a zero-filled body: a prefix is
# accepted only when it parses as an SPC FCS Data File header (else refetched).
head_ok() { python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); from sdt_layout import parse_header; parse_header(open(sys.argv[2], "rb").read())' "$RECIPE_DIR/scripts" "$1" 2>/dev/null; }
while IFS=$'\t' read -r path size; do
  stem="$(basename "$path" .sdt)"
  f="$SCRATCH/head/$stem.head"
  for try in 1 2 3; do
    [ -s "$f" ] && head_ok "$f" && break
    rm -f "$f"
    get "$BASE/$path" "$f" --range 0-65535
  done
  # nadh_sdt_a101.sdt genuinely starts with zeros upstream (same ETag on every
  # read); such files are kept here and rejected by 'discover.py select'.
  head_ok "$f" || echo "WARN: no valid SPC header for $path after retries (will be rejected)" >&2
done < "$SCRATCH/population.tsv"
python3 -I "$RECIPE_DIR/scripts/discover.py" select "$SCRATCH/submission-file.json" "$SCRATCH/head" "$K" \
  "$RECIPE_DIR/scripts/selection.tsv"
