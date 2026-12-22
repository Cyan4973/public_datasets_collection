#!/usr/bin/env bash
# Authoring aid (not part of download/build/verify): re-derive the shard
# selection from the live listing and print size + Last-Modified for each
# pick, in the shards.tsv column order. Writes only under /tmp.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_URL="https://ftp.ncbi.nlm.nih.gov/pubchem/Compound_3D/01_conf_per_cmpd/SDF"
WORK="${TMPDIR:-/tmp}/pubchem3d_discover.$$"
mkdir -p "$WORK"
curl -fsS --retry 3 --max-time 120 -o "$WORK/listing.html" "$BASE_URL/"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/listing.html" > "$WORK/picks.txt"
while read -r name; do
  curl -fsS -I -L --max-time 30 "$BASE_URL/$name" | tr -d '\r' \
    | awk -v n="$name" 'tolower($1)=="content-length:"{l=$2} tolower($1)=="last-modified:"{$1=""; sub(/^ /,""); m=$0} END{print n "\t" l "\t" m}'
done < "$WORK/picks.txt"
rm -rf "$WORK"
