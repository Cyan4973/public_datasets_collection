#!/usr/bin/env bash
# Documents how sources.tsv was resolved (not part of the download path).
# Fetches the CELLxGENE curation-API record of the Kuppe et al. 2022 collection,
# selects the Visium V1 sections with x_approximate_distribution == NORMAL, and
# pins each file's S3 ETag from a one-byte range GET.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/cellxgene_kuppe_mi_visium_lognorm_expression_f32/discover}"
API="https://api.cellxgene.cziscience.com/curation/v1/collections/8191c283-0816-424b-9b61-c3e1d6258a77"
mkdir -p "$WORK"
curl -fsSL --retry 3 --max-time 120 -o "$WORK/collection.json" "$API"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/collection.json" > "$WORK/sources.base.tsv"
{
  head -n 1 "$WORK/sources.base.tsv" | sed 's/$/\tetag/'
  tail -n +2 "$WORK/sources.base.tsv" | while IFS=$'\t' read -r sec zone did dvid url size rest; do
    hdr="$(curl -sS -L -r 0-0 -D - -o /dev/null --max-time 60 "$url" | tr -d '\r')"
    total="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n1 | cut -d/ -f2)"
    etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n1 | tr -d '"')"
    [ "$total" = "$size" ] || { echo "size mismatch for $sec: $total != $size" >&2; exit 1; }
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$sec" "$zone" "$did" "$dvid" "$url" "$size" "$rest" "$etag"
  done
} > "$RECIPE_DIR/sources.tsv"
echo "sections=$(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1))"
