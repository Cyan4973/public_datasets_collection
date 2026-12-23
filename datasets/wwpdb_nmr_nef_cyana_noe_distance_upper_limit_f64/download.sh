#!/usr/bin/env bash
# Fetch every <id>_nmr-data.nef.gz pinned in file_list.tsv (wwPDB combined NMR
# data files in NEF). Resumable and idempotent: validated files are reused.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/common.sh"
NEF_DIR="$DOWNLOAD_DIR/nef"
mkdir -p "$NEF_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

LIST="$RECIPE_DIR/file_list.tsv"
n_pinned=$(($(wc -l < "$LIST") - 1))
echo "pinned_files=$n_pinned"

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR==2{print $3}' "$LIST")"
curl -fsSL -r 0-0 -A "$UA" --max-time 60 -o /dev/null "$first_url"
echo "liveness ok url=$first_url"

STATUS="$DOWNLOAD_DIR/download_status.tsv"
export NEF_DIR
tail -n +2 "$LIST" | awk -F'\t' '{print $1, $3, $6}' \
  | xargs -P 6 -L 1 bash "$RECIPE_DIR/scripts/fetch_one.sh" > "$STATUS.tmp"
sort "$STATUS.tmp" > "$STATUS"
rm -f "$STATUS.tmp"

n_ok=$(awk -F'\t' '$2=="ok"' "$STATUS" | wc -l)
n_missing=$(awk -F'\t' '$2=="missing"' "$STATUS" | wc -l)
n_error=$(awk -F'\t' '$2=="error"||$2=="invalid"' "$STATUS" | wc -l)
n_sizediff=$(grep -c 'size_differs' "$STATUS" || true)
bytes_ok=$(awk -F'\t' '$2=="ok"{s+=$3} END{print s+0}' "$STATUS")
echo "status ok=$n_ok missing=$n_missing error=$n_error size_differs_from_listing=$n_sizediff bytes=$bytes_ok"
awk -F'\t' '$2!="ok"' "$STATUS" | sed 's/^/  not_ok /'
grep 'size_differs' "$STATUS" | head -20 | sed 's/^/  size_note /' || true

[ "$(wc -l < "$STATUS")" = "$n_pinned" ] || { echo "status rows != pinned files" >&2; exit 1; }
if [ "$n_error" -gt 0 ]; then
  echo "transport or validation errors remain; re-run download.sh to resume" >&2
  exit 1
fi
# Withdrawn entries (HTTP 403/404/410) are tolerated, but only a small share.
if [ $((n_missing * 100)) -gt $((n_pinned * 2)) ]; then
  echo "more than 2% of pinned files are missing upstream" >&2
  exit 1
fi
cp "$LIST" "$DOWNLOAD_DIR/file_list.pinned.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
