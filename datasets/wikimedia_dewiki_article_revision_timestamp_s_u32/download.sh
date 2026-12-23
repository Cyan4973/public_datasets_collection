#!/usr/bin/env bash
# Fetch the complete revision-timestamp history (to the fixed cutoff
# 2026-12-01T00:00:00Z) of every main-namespace German Wikipedia article
# pinned in scripts/pages.tsv (2,500 page ids: every 2nd entry of the
# Special:MostRevisions list cached 2026-12-11T01:33:19Z) from the MediaWiki
# Action API, one serial request per 500 revisions, following rvcontinue.
#
# Each article is stored as one JSONL file (one raw API response per line)
# under downloads/<id>/histories/<pageid>.jsonl. A page is written to a .part
# file and renamed only after its whole continuation chain validates, so a
# re-run resumes at page granularity.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="wikimedia_dewiki_article_revision_timestamp_s_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HIST_DIR="$DOWNLOAD_DIR/histories"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$HIST_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

API="https://de.wikipedia.org/w/api.php"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID; https://github.com/Cyan4973/public_datasets_collection) curl"
CUTOFF="2026-12-01T00:00:00Z"
PAGES_TSV="$RECIPE_DIR/scripts/pages.tsv"
PAGES_SHA256="81936a2f4253806104284430cf0da2250ea9a129aa61403c74a0befcc37c0a95"
PAUSE="${PAUSE:-0.1}"          # serial requests with a short pause
MAX_ATTEMPTS=40                # per request, for transient conditions

got_sha="$(sha256sum "$PAGES_TSV" | cut -d' ' -f1)"
if [[ "$got_sha" != "$PAGES_SHA256" ]]; then
  echo "pinned page list changed: sha256 $got_sha != $PAGES_SHA256" >&2
  exit 1
fi

RESP="$DOWNLOAD_DIR/.response.tmp"
HDRS="$DOWNLOAD_DIR/.headers.tmp"

fetch_batch() {
  # fetch_batch <pageid> <rvcontinue or empty>  -> raw response in $RESP
  local pageid="$1" cont="$2" attempt code retry_after
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    local args=(-G "$API" --data-urlencode action=query --data-urlencode prop=revisions
      --data-urlencode "pageids=$pageid" --data-urlencode rvprop=timestamp
      --data-urlencode rvlimit=500 --data-urlencode rvdir=newer
      --data-urlencode "rvend=$CUTOFF" --data-urlencode format=json
      --data-urlencode formatversion=2 --data-urlencode maxlag=5)
    [[ -n "$cont" ]] && args+=(--data-urlencode "rvcontinue=$cont")
    code="$(curl -sS --compressed --max-time 120 --retry 5 --retry-delay 10 \
      -A "$UA" -D "$HDRS" -o "$RESP" -w '%{http_code}' "${args[@]}" || echo "000")"
    if [[ "$code" == "200" ]]; then
      return 0
    fi
    retry_after="$(tr -d '\r' < "$HDRS" 2>/dev/null | awk 'tolower($1)=="retry-after:"{v=$2} END{print v+0}')"
    (( retry_after < 10 )) && retry_after=$(( attempt < 6 ? 10 * attempt : 60 ))
    echo "  http $code for page $pageid (attempt $attempt); sleeping ${retry_after}s"
    sleep "$retry_after"
  done
  echo "giving up on page $pageid after $MAX_ATTEMPTS attempts" >&2
  return 1
}

INVENTORY="$DOWNLOAD_DIR/page_inventory.jsonl"
: > "$INVENTORY.tmp"
n_pages=0
n_requests=0
while IFS=$'\t' read -r rank pageid value title; do
  [[ "$rank" == "rank" ]] && continue
  n_pages=$((n_pages + 1))
  target="$HIST_DIR/$pageid.jsonl"
  if [[ -f "$target" ]]; then
    if summary="$(python3 -I "$RECIPE_DIR/scripts/validate_page.py" "$target" "$rank" "$pageid" "$value")"; then
      printf '%s\n' "$summary" >> "$INVENTORY.tmp"
      continue
    fi
    echo "cached $target failed validation; refetching"
    rm -f "$target"
  fi
  part="$target.part"
  : > "$part"
  cont=""
  batches=0
  retries=0
  while :; do
    sleep "$PAUSE"
    fetch_batch "$pageid" "$cont"
    n_requests=$((n_requests + 1))
    action="$(python3 -I "$RECIPE_DIR/scripts/check_response.py" "$RESP" "$part" "$pageid")"
    case "$action" in
      RETRY*)
        retries=$((retries + 1))
        if (( retries > 60 )); then
          echo "page $pageid: too many transient API errors" >&2
          exit 1
        fi
        echo "  page $pageid: $action; sleeping 10s"
        sleep 10
        continue ;;
      CONT\ *)
        cont="${action#CONT }"
        batches=$((batches + 1))
        if (( batches > 200 )); then
          echo "page $pageid: more than 200 batches (runaway continuation)" >&2
          exit 1
        fi ;;
      DONE)
        break ;;
      *)
        echo "unexpected action '$action' for page $pageid" >&2
        exit 1 ;;
    esac
  done
  summary="$(python3 -I "$RECIPE_DIR/scripts/validate_page.py" "$part" "$rank" "$pageid" "$value")"
  summary="${summary//\"$pageid.jsonl.part\"/\"$pageid.jsonl\"}"
  mv "$part" "$target"
  printf '%s\n' "$summary" >> "$INVENTORY.tmp"
  if (( n_pages % 50 == 0 )); then
    echo "[$(date -Is)] pages=$n_pages requests_this_run=$n_requests last=$pageid ($title)"
  fi
done < "$PAGES_TSV"

rm -f "$RESP" "$HDRS"
mv "$INVENTORY.tmp" "$INVENTORY"
expected=$(( $(wc -l < "$PAGES_TSV") - 1 ))
got=$(wc -l < "$INVENTORY")
if (( got != expected )); then
  echo "inventory has $got pages, expected $expected" >&2
  exit 1
fi
python3 -I - "$INVENTORY" <<'PY'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
tot = sum(r["revisions_with_timestamp"] for r in rows)
hid = sum(r["revisions_without_timestamp"] for r in rows)
off = [r for r in rows if r["count_status"] != "ok"]
print(f"pages={len(rows)} revisions={tot} without_timestamp={hid} count_outside_tolerance={len(off)}")
for r in off:
    print(f"  tolerance note: rank {r['rank']} pageid {r['pageid']} fetched {r['revisions_with_timestamp']} pinned {r['mostrevisions_value']}")
PY
echo "bytes=$(du -sb "$HIST_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
