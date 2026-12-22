#!/usr/bin/env bash
# Documents (and can regenerate) the pinned shard table shards.tsv.
#
# Reads the live PubChem Compound CURRENT-Full/SDF directory listing, picks
# N_PICK shards spread evenly over the sorted list (index round(i*(n-1)/(N_PICK-1))),
# and records for each one the exact Content-Length and Last-Modified (HEAD)
# plus the published MD5 (<shard>.md5). Metadata only: no shard bytes are read.
#
# CURRENT-Full is a "running" dump regenerated when records change (all 359
# shards were rewritten on 2026-12-20 when this recipe was written). When
# download.sh reports an identity mismatch, re-run this script, then delete
# the old downloads and re-run download.sh.
#
# Usage: bash discover.sh [output_tsv]   (default: shards.tsv next to this script)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/shards.tsv}"
BASE_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/CURRENT-Full/SDF"
N_PICK=40
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

curl -sS -f -L --retry 5 --retry-delay 3 --max-time 120 -A "$UA" -o "$TMP/listing.html" "$BASE_URL/"
grep -o 'href="Compound_[0-9]\{9\}_[0-9]\{9\}\.sdf\.gz"' "$TMP/listing.html" \
  | sed 's/^href="//; s/"$//' | sort -u > "$TMP/all.txt"
n="$(wc -l < "$TMP/all.txt" | tr -d ' ')"
echo "live_shards=$n" >&2
[ "$n" -ge "$N_PICK" ] || { echo "FATAL: only $n shards listed" >&2; exit 1; }

{
  echo "# shard	size_bytes	last_modified	md5   (PubChem Compound CURRENT-Full/SDF, $n live shards, picked round(i*($n-1)/$((N_PICK-1))) for i=0..$((N_PICK-1)); resolved $(date -u +%Y-%m-%dT%H:%MZ) by discover.sh)"
  for i in $(seq 0 $((N_PICK - 1))); do
    idx=$(( (2 * i * (n - 1) + (N_PICK - 1)) / (2 * (N_PICK - 1)) ))   # round half up
    name="$(sed -n "$((idx + 1))p" "$TMP/all.txt")"
    head_out="$(curl -sS -I -L --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$BASE_URL/$name" | tr -d '\r')"
    size="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{l=$2} END{print l}')"
    lm="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); l=$0} END{print l}')"
    md5="$(curl -sS -f -L --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$BASE_URL/$name.md5" | awk -v f="$name" '$2==f{print $1}')"
    [ -n "$size" ] && [ -n "$lm" ] && [ "${#md5}" = 32 ] || { echo "FATAL: incomplete metadata for $name" >&2; exit 1; }
    printf '%s\t%s\t%s\t%s\n' "$name" "$size" "$lm" "$md5"
  done
} > "$OUT.tmp"
mv "$OUT.tmp" "$OUT"
echo "wrote $OUT" >&2
