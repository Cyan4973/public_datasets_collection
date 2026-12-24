#!/usr/bin/env bash
# Fetch the per-revision page sizes (rvprop=size|timestamp, to the fixed
# cutoff 2026-12-01T00:00:00Z) of every main-namespace English Wikipedia
# article pinned in scripts/pages.tsv (1,000 page ids: every 5th entry of the
# Special:MostRevisions list cached 2026-12-11T03:31:00Z) from the MediaWiki
# Action API, 500 revisions per request, following rvcontinue.
#
# Requests are strictly serial. They are issued in rounds: each round is ONE
# curl process that performs up to $MAX_ACTIVE requests one after another
# (no --parallel), each for the next 500 revisions of a different pinned
# page, so the HTTPS connection is reused (about 0.55 s per request instead
# of about 1.2 s with a new connection per request). scripts/fetch_round.py
# plans each round (no network) and checks every response; curl alone does
# the network I/O.
#
# Each article is stored as histories/<pageid>.jsonl (one raw API response
# per line). Responses are appended to <pageid>.jsonl.part and the file is
# renamed only after its whole continuation chain validates. A re-run
# resumes each page at its last stored rvcontinue.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="wikimedia_enwiki_article_revision_size_bytes_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
HIST_DIR="$DOWNLOAD_DIR/histories"
ROUND_DIR="$DOWNLOAD_DIR/round"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$HIST_DIR" "$ROUND_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets-collection/1.0 ($DATASET_ID; https://github.com/Cyan4973/public_datasets_collection) curl"
PAGES_TSV="$RECIPE_DIR/scripts/pages.tsv"
PAGES_SHA256="920063a58becb1159fd3f4667e1cb26b87f6e3052b77d638bac63e6ea5e00717"
MAX_ACTIVE="${MAX_ACTIVE:-50}"   # requests per curl process (serial, keep-alive)
FR="$RECIPE_DIR/scripts/fetch_round.py"

got_sha="$(sha256sum "$PAGES_TSV" | cut -d' ' -f1)"
if [[ "$got_sha" != "$PAGES_SHA256" ]]; then
  echo "pinned page list changed: sha256 $got_sha != $PAGES_SHA256" >&2
  exit 1
fi

rounds=0
requests=0
bad_rounds=0
start_s=$(date +%s)
while :; do
  plan="$(python3 -I "$FR" plan "$DOWNLOAD_DIR" "$PAGES_TSV" "$MAX_ACTIVE")"
  read -r _ planned _ complete _ total <<< "$plan"
  if (( planned == 0 )); then
    echo "[$(date -Is)] all $complete/$total pages complete"
    break
  fi
  # One curl process, serial transfers. Without --fail, error bodies are
  # still written and the HTTP code of every transfer is recorded by -w.
  curl -sS --compressed --max-time 120 --retry 3 --retry-delay 10 -A "$UA" \
    -K "$ROUND_DIR/round.cfg" -w '%{http_code}\t%{filename_effective}\n' \
    > "$ROUND_DIR/codes.tsv" || echo "  curl exited $? (per-transfer codes are checked)"
  result="$(python3 -I "$FR" ingest "$DOWNLOAD_DIR" "$PAGES_TSV")"
  rounds=$((rounds + 1))
  requests=$((requests + planned))
  if [[ "$result" =~ transient=([0-9]+)\ throttle=([0-9]+) ]]; then
    n_transient="${BASH_REMATCH[1]}"; n_throttle="${BASH_REMATCH[2]}"
  else
    echo "unexpected ingest output: $result" >&2
    exit 1
  fi
  if (( n_transient > 0 )); then
    bad_rounds=$((bad_rounds + 1))
    echo "  round $rounds: $result"
    if (( bad_rounds > 200 )); then
      echo "too many rounds with transient errors" >&2
      exit 1
    fi
    if (( n_throttle > 0 )); then
      pause=$(( bad_rounds < 12 ? 10 * bad_rounds : 120 ))
      echo "  throttled (maxlag/ratelimit/429/503); sleeping ${pause}s"
      sleep "$pause"
    else
      sleep 5
    fi
  else
    bad_rounds=0
  fi
  if (( rounds % 10 == 0 )); then
    el=$(( $(date +%s) - start_s ))
    echo "[$(date -Is)] round=$rounds requests_this_run=$requests complete=$complete/$total elapsed=${el}s $result"
  fi
done
rm -rf "$ROUND_DIR"

INVENTORY="$DOWNLOAD_DIR/page_inventory.jsonl"
python3 -I "$RECIPE_DIR/scripts/validate_page.py" inventory "$HIST_DIR" "$PAGES_TSV" > "$INVENTORY.tmp"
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
tot = sum(r["revisions_with_size"] for r in rows)
nos = sum(r["revisions_without_size"] for r in rows)
req = sum(r["responses"] for r in rows)
off = [r for r in rows if r["count_status"] != "ok"]
print(f"pages={len(rows)} responses={req} revisions_with_size={tot} without_size={nos} count_outside_tolerance={len(off)}")
for r in off:
    n = r["revisions_with_size"] + r["revisions_without_size"]
    print(f"  tolerance note: rank {r['rank']} pageid {r['pageid']} fetched {n} pinned {r['mostrevisions_value']}")
PY
echo "bytes=$(du -sb "$HIST_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
