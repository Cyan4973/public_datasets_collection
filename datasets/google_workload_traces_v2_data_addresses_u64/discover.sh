#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (not called by download.sh).
# Lists gs://external-traces-v2/bravo.a/ through the public GCS JSON API and
# re-applies the selection rule (compressed size in [4,000,000, 8,000,000) B,
# sorted by numeric thread id, 60 evenly spaced picks at index floor(j*N/60)).
# Writes to $DATA_DIR/discovery/<id>/ and diffs against the committed pin.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_workload_traces_v2_data_addresses_u64"
OUT="$DATA_ROOT/discovery/$DATASET_ID"
API="https://storage.googleapis.com/storage/v1/b/external-traces-v2/o"
mkdir -p "$OUT"
rm -f "$OUT"/listing_*.json

next_page=""
page=0
while :; do
  url="$API?prefix=bravo.a/&maxResults=1000&fields=nextPageToken,items(name,size,md5Hash,generation,updated)"
  [[ -n "$next_page" ]] && url="$url&pageToken=$next_page"
  curl --fail --silent --show-error --max-time 120 --output "$OUT/listing_$page.json" "$url"
  next_page="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1])).get("nextPageToken", ""))' "$OUT/listing_$page.json")"
  page=$((page + 1))
  [[ -n "$next_page" ]] || break
done
python3 -I "$RECIPE_DIR/scripts/gwt_trace.py" select --output "$OUT/sources.tsv" "$OUT"/listing_*.json
if cmp -s "$OUT/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "discover: selection matches committed sources.tsv"
else
  echo "discover: selection DIFFERS from committed sources.tsv (bucket changed?)" >&2
  exit 1
fi
