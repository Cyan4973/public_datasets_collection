#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-12-20). Metadata only:
# walks the Apache listings of the six OOI Coastal Endurance surface moorings
#   /files/<SITE>/D000NN/[cg_data/]dclNN/nutnr/
# (deployments D00001-D00006 of CE01ISSM/CE06ISSM keep dcl* directly under the
# deployment; later ones under cg_data/), selects daily logs with
# scripts/select_files.py, and HEADs each selected log for its exact size,
# ETag and Last-Modified. No payloads are fetched.
# Usage: bash discover.sh > sources.tsv
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://rawdata.oceanobservatories.org/files"
UA="openzl-public-datasets-ooi-nutnr-discover/1.0"
SITES=(CE01ISSM CE02SHSM CE04OSSM CE06ISSM CE07SHSM CE09OSSM)
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/dep" "$TMP/cg" "$TMP/nl" "$TMP/hdr"
get() { curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$1"; }

# 1. deployment directories (D = telemetered DCL logs; R = recovered copies, not used)
for s in "${SITES[@]}"; do
  get "$BASE/$s/" | grep -o 'href="D[0-9]\{5\}/"' | sed "s|href=\"|$s/|; s|/\"||"
done > "$TMP/deployments.txt"
echo "deployments: $(wc -l < "$TMP/deployments.txt")" >&2

# 2. dclNN directories, in either layout
: > "$TMP/dcl_bases.txt"
while read -r d; do
  if page="$(get "$BASE/$d/cg_data/" 2>/dev/null)" && grep -q 'href="dcl' <<<"$page"; then
    grep -o 'href="dcl[0-9]*/"' <<<"$page" | sed "s|href=\"|$d/cg_data/|; s|/\"||" >> "$TMP/dcl_bases.txt"
  else
    get "$BASE/$d/" | grep -o 'href="dcl[0-9]*/"' | sed "s|href=\"|$d/|; s|/\"||" >> "$TMP/dcl_bases.txt"
  fi
done < "$TMP/deployments.txt"
echo "dcl directories: $(wc -l < "$TMP/dcl_bases.txt")" >&2

# 3. nutnr/ listings (most dcl directories have none; 404s are expected)
while read -r b; do
  printf 'url = "%s/%s/nutnr/"\noutput = "%s/nl/%s.html"\n' "$BASE" "$b" "$TMP" "$(tr / '~' <<<"$b")"
done < "$TMP/dcl_bases.txt" > "$TMP/nl.cfg"
curl --silent --parallel --parallel-max 8 --max-time 60 --retry 3 --user-agent "$UA" -K "$TMP/nl.cfg" || true
echo "nutnr listings: $(grep -l 'nutnr\.log' "$TMP"/nl/*.html | wc -l)" >&2

python3 -I "$RECIPE_DIR/scripts/select_files.py" "$TMP/nl" > "$TMP/selection.tsv"
echo "selected files: $(wc -l < "$TMP/selection.tsv")" >&2

# 4. HEAD every selected log
while IFS=$'\t' read -r site dep path name; do
  printf 'url = "%s/%s/%s"\noutput = "%s/hdr/%s_%s_%s.hdr"\n' "$BASE" "$path" "$name" "$TMP" "$site" "$dep" "$name"
done < "$TMP/selection.tsv" > "$TMP/head.cfg"
curl --silent --show-error --fail --head --parallel --parallel-max 8 --max-time 60 --retry 5 \
  --retry-delay 5 --user-agent "$UA" -K "$TMP/head.cfg"

printf 'site\tdeployment\tfilename\tsize_bytes\tetag\tlast_modified\turl\n'
while IFS=$'\t' read -r site dep path name; do
  h="$TMP/hdr/${site}_${dep}_${name}.hdr"
  [[ -s "$h" ]] || { echo "missing HEAD for $path/$name" >&2; exit 1; }
  # The proxy prepends a "200 Connection established" block; keep the last response.
  size="$(tr -d '\r' < "$h" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  etag="$(tr -d '\r' < "$h" | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); v=$2} END{print v}')"
  lm="$(tr -d '\r' < "$h" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  [[ -n "$size" && -n "$etag" ]] || { echo "incomplete HEAD for $path/$name" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$site" "$dep" "$name" "$size" "$etag" "$lm" "$BASE/$path/$name"
done < "$TMP/selection.tsv"
