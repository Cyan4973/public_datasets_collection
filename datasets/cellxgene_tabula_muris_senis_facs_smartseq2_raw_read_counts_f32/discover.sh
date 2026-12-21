#!/usr/bin/env bash
# Documents how sources.tsv was resolved (not part of the download path).
# Fetches the CELLxGENE curation-API record of the Tabula Muris Senis
# collection, selects the per-tissue FACS Smart-seq2 datasets (by assay, not
# title), applies the documented size cap, and pins each file's S3 ETag from a
# one-byte range GET.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/cellxgene_tabula_muris_senis_facs_smartseq2_raw_read_counts_f32/discover}"
API="https://api.cellxgene.cziscience.com/curation/v1/collections/0b9d8a04-bb9d-44da-aa27-705bb65b54eb"
mkdir -p "$WORK"
curl -fsSL --retry 3 --max-time 120 -o "$WORK/collection.json" "$API"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/collection.json" > "$WORK/sources.base.tsv"
{
  head -n 1 "$WORK/sources.base.tsv" | sed 's/$/\tetag/'
  tail -n +2 "$WORK/sources.base.tsv" | while IFS=$'\t' read -r tissue did dvid url size rest; do
    hdr="$(curl -sS -L -r 0-0 -D - -o /dev/null --max-time 60 "$url" | tr -d '\r')"
    total="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n1 | cut -d/ -f2)"
    etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n1 | tr -d '"')"
    [ "$total" = "$size" ] || { echo "size mismatch for $tissue: $total != $size" >&2; exit 1; }
    [ -n "$etag" ] || { echo "no ETag for $tissue" >&2; exit 1; }
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$tissue" "$did" "$dvid" "$url" "$size" "$rest" "$etag"
  done
} > "$WORK/sources.tsv"
cp "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"
echo "tissues=$(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1))"
