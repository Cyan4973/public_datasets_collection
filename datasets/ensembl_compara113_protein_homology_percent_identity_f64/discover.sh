#!/usr/bin/env bash
# Re-derive scripts/pins.tsv (metadata only: directory listing, HEAD requests
# and the small per-species CHECKSUMS files; no TSV payload is fetched).
#
# Rule: every species directory of the Ensembl release-113 Compara homology
# TSV tree that publishes Compara.113.protein_default.homologies.tsv (200 of
# 234 directories in the 2026-12-24 listing; the other 34 are mouse-strain and
# pig-breed directories that only carry protein_murinae / protein_sus .tsv.gz
# collections). Sorted by directory name (C locale).
#
# Output columns: species_dir, full_size (HTTP Content-Length of the whole
# TSV), bsd_sum and bsd_blocks (the species CHECKSUMS entry, BSD `sum -r` over
# the whole file), last_modified (HTTP Last-Modified).
#
# Usage: bash discover.sh [OUT]   (default: scripts/pins.tsv.new)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/scripts/pins.tsv.new}"
BASE="https://ftp.ensembl.org/pub/release-113/tsv/ensembl-compara/homologies"
FILE="Compara.113.protein_default.homologies.tsv"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

curl -fsSL --retry 5 --max-time 120 "$BASE/" -o "$TMP/listing.html"
grep -o 'href="[a-z][a-z0-9_]*/"' "$TMP/listing.html" | sed 's/^href="//; s/\/"$//' \
  | LC_ALL=C sort -u > "$TMP/dirs.txt"
echo "listed directories: $(wc -l < "$TMP/dirs.txt")" >&2

probe_one() {
  local d="$1" hdr ck size lm line
  hdr="$(curl -sSIL --retry 5 --max-time 60 "$BASE/$d/$FILE" | tr -d '\r')"
  # last status line of the (possibly proxied) response chain
  if ! printf '%s\n' "$hdr" | grep -E '^HTTP/' | tail -1 | grep -q ' 200'; then
    return 0
  fi
  size="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); v=$0} END{print v}')"
  ck="$(curl -fsSL --retry 5 --max-time 60 "$BASE/$d/CHECKSUMS")"
  line="$(printf '%s\n' "$ck" | awk -v f="$FILE" '$3==f{printf "%05d\t%d", $1, $2}')"
  [[ -n "$size" && -n "$line" ]] || { echo "incomplete metadata for $d" >&2; return 1; }
  printf '%s\t%s\t%s\t%s\n' "$d" "$size" "$line" "$lm"
}
export -f probe_one
export BASE FILE
xargs -P 12 -I{} bash -c 'probe_one "$@"' _ {} < "$TMP/dirs.txt" > "$TMP/rows.tsv"

{
  printf '# species_dir\tfull_size\tbsd_sum\tbsd_blocks\tlast_modified\n'
  LC_ALL=C sort -t$'\t' -k1,1 "$TMP/rows.tsv"
} > "$OUT"
echo "wrote $OUT: $(grep -vc '^#' "$OUT") species" >&2
