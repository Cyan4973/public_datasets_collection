#!/usr/bin/env bash
# Author-time discovery (NOT part of download/build/verify). Documents how
# scripts/header_probe.tsv and scripts/pinned_files.tsv were produced on
# 2026-12-21:
#   1. fetch GSE36133 suppl/filelist.txt (917 GSMxxxxxx.CEL.gz + RAW.tar)
#   2. range-GET the first 4096 bytes of every per-GSM CEL.gz
#   3. scripts/make_pins.py decompresses each gzip prefix, classifies the
#      format (GCOS CEL v4 binary vs Calvin/AGCC vs text v3), checks the v4
#      header invariants, and selects 80 v4 GSMs evenly spaced across the
#      ascending v4 GSM list.
# Usage: bash discover.sh <scratch_dir>   (writes only into <scratch_dir>)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRATCH="${1:?usage: discover.sh <scratch_dir>}"
GEO="https://ftp.ncbi.nlm.nih.gov/geo"
mkdir -p "$SCRATCH/heads"
curl -sS -fL --max-time 120 -o "$SCRATCH/filelist.txt" \
  "$GEO/series/GSE36nnn/GSE36133/suppl/filelist.txt"
awk -F'\t' '$1=="File"{sub(/\.CEL\.gz$/,"",$2); print $2}' "$SCRATCH/filelist.txt" > "$SCRATCH/gsms.txt"
xargs -P 12 -I{} sh -c 'g={}; d=${g%???}nnn; [ -s "$0/heads/$g.bin" ] || curl -sS -fL --max-time 60 --retry 3 -r 0-4095 -o "$0/heads/$g.bin" "$1/samples/$d/$g/suppl/$g.CEL.gz"' \
  "$SCRATCH" "$GEO" < "$SCRATCH/gsms.txt"
python3 -I "$RECIPE_DIR/scripts/make_pins.py" --filelist "$SCRATCH/filelist.txt" \
  --heads "$SCRATCH/heads" --probe-out "$RECIPE_DIR/scripts/header_probe.tsv" \
  --pins-out "$RECIPE_DIR/scripts/pinned_files.tsv" --count 80
