#!/usr/bin/env bash
# Regenerate moorings.tsv (pinned selection) from small metadata requests only:
# the Solr listing of non-obsoleted uls*draft.zip objects, a 128 KiB head and a
# 64 KiB tail range of each selected ZIP (local header + first deflate block,
# central directory), the Solr record of each package EML, and the current
# DOI EMLs (license evidence). No full ZIP is downloaded.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/uls.py"
WORK="$(mktemp -d /tmp/bgep_uls_discover.XXXXXX)"
mkdir -p "$WORK/probe/eml"
fetch_plan() {
  while IFS=$'\t' read -r name url range; do
    if [ "$range" = "-" ]; then
      curl -fsS -L --retry 5 --retry-delay 5 --max-time 300 -o "$WORK/probe/$name" "$url"
    else
      curl -fsS -L --retry 5 --retry-delay 5 --max-time 300 -r "$range" -o "$WORK/probe/$name" "$url"
    fi
  done
}
python3 -I "$HELPER" discover-urls --stage listing | fetch_plan
python3 -I "$HELPER" discover-urls --stage probes --listing "$WORK/probe/listing.json" | fetch_plan
python3 -I "$HELPER" discover-urls --stage emls --listing "$WORK/probe/listing.json" \
  --eml-listing "$WORK/probe/eml_listing.json" | fetch_plan
python3 -I "$HELPER" discover --listing "$WORK/probe/listing.json" \
  --eml-listing "$WORK/probe/eml_listing.json" --probe-dir "$WORK/probe" \
  --eml-dir "$WORK/probe/eml" --out "$RECIPE_DIR/moorings.tsv"
echo "discover scratch: $WORK"
