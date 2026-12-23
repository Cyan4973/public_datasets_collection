#!/usr/bin/env bash
# Metadata-only reproduction of selection.tsv and files.tsv (never fetches
# .tdat signal data):
#   1. list every object under ds004696/ (S3 ListObjectsV2, paginated);
#   2. fetch the 8 *_channels.tsv files and every 16 KB .tmet of the
#      SEEG / status=good channels (~1,389 files, ~22 MB);
#   3. apply the deterministic selection rule (scripts/discover.py select);
#   4. pin S3 versionId / size / MD5 of each selected channel's
#      .tdat/.tidx/.tmet and of the description/channels files.
# Output goes to $DATA_DIR/logs/<id>/discover/ for diffing against the
# committed selection.tsv and files.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds004696_mayo_ccep_seeg_mef3_counts_i32"
OUT="$DATA_ROOT/logs/$DATASET_ID/discover"
BUCKET="https://s3.amazonaws.com/openneuro.org"
TOOL="$RECIPE_DIR/scripts/discover.py"
CURL=(curl -fsS --max-time 120 --retry 5 --retry-delay 5 --retry-all-errors)
mkdir -p "$OUT/listing" "$OUT/meta" "$OUT/tmet" "$OUT/versions"

# 1. Listing.
rm -f "$OUT"/listing/page_*.xml
cont=""
page=0
while :; do
  url="$BUCKET?list-type=2&prefix=ds004696/"
  if [[ -n "$cont" ]]; then
    url="$url&continuation-token=$(python3 -I "$TOOL" urlquote "$cont")"
  fi
  "${CURL[@]}" "$url" -o "$OUT/listing/page_$page.xml"
  cont="$(python3 -I "$TOOL" next-token "$OUT/listing/page_$page.xml")"
  page=$((page + 1))
  [[ -z "$cont" ]] && break
done
python3 -I "$TOOL" parse-listing "$OUT/listing" > "$OUT/keys.tsv"

# 2. channels.tsv and tmet of every SEEG/good channel.
for s in 01 02 03 04 05 06 07 08; do
  key="ds004696/sub-$s/ses-ieeg01/ieeg/sub-${s}_ses-ieeg01_task-ccep_run-01_channels.tsv"
  "${CURL[@]}" "$BUCKET/$key" -o "$OUT/meta/sub-$s.channels.tsv"
done
python3 -I "$TOOL" tmet-list --meta "$OUT/meta" --keys "$OUT/keys.tsv" > "$OUT/tmet_list.tsv"
while IFS=$'\t' read -r tag key; do
  [[ -s "$OUT/tmet/$tag.tmet" ]] || "${CURL[@]}" "$BUCKET/$key" -o "$OUT/tmet/$tag.tmet"
done < "$OUT/tmet_list.tsv"

# 3. Selection.
python3 -I "$TOOL" select --meta "$OUT/meta" --tmet "$OUT/tmet" > "$OUT/selection.discovered.tsv"

# 4. Pin object versions.
python3 -I "$TOOL" version-prefixes --selection "$OUT/selection.discovered.tsv" > "$OUT/version_prefixes.txt"
i=0
while read -r prefix; do
  "${CURL[@]}" "$BUCKET?versions&prefix=$prefix" -o "$OUT/versions/v_$i.xml"
  i=$((i + 1))
done < "$OUT/version_prefixes.txt"
python3 -I "$TOOL" pin --selection "$OUT/selection.discovered.tsv" --versions "$OUT/versions" \
  > "$OUT/files.discovered.tsv"

status=0
for f in selection files; do
  if diff -q "$OUT/$f.discovered.tsv" "$RECIPE_DIR/$f.tsv" >/dev/null 2>&1; then
    echo "discover: $f.tsv reproduced exactly"
  else
    echo "discover: $f.tsv differs; see $OUT/$f.discovered.tsv" >&2
    diff "$OUT/$f.discovered.tsv" "$RECIPE_DIR/$f.tsv" >&2 || true
    status=1
  fi
done
exit $status
