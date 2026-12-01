#!/usr/bin/env bash
# Discovery (author-time, metadata only): crawl the NCNR JSON-LD directory
# listings of the 2009-2015 NG7 SANS cycles and pin a deterministic, spread-out
# selection of raw VAX files (path, size, server-reported SHA-256) in
# sources.tsv. download.sh does NOT run this; it only consumes sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncnr_ng7sans_ornl_detector_counts_i16"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://www.ncnr.nist.gov/pub/ncnrdata/ng7sans"
UA="openzl-public-datasets-ncnr-ng7sans-discover/1.0"

mkdir -p "$DISC_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start dataset=$DATASET_ID"

fetch() {  # url out
  if [ ! -s "$2" ]; then
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
      --max-time 120 --user-agent "$UA" \
      --output "$2.part" "$1" || { rm -f "$2.part"; return 1; }
    mv "$2.part" "$2" || return 1
    sleep 0.2
  fi
}

fetch "$BASE/?format=jsonld" "$DISC_DIR/listings/root.json"
cycles="$(python3 -I -c '
import json,sys
d=json.load(open(sys.argv[1]))
print("\n".join(sorted(p["name"] for p in d["hasPart"] if p["name"].isdigit() and "200901"<=p["name"]<="201512")))
' "$DISC_DIR/listings/root.json")"
for c in $cycles; do
  fetch "$BASE/$c/?format=jsonld" "$DISC_DIR/listings/$c.json"
  exps="$(python3 -I -c '
import json,sys
d=json.load(open(sys.argv[1]))
print("\n".join(sorted(p["name"] for p in d.get("hasPart",[]))))
' "$DISC_DIR/listings/$c.json")"
  for e in $exps; do
    fetch "$BASE/$c/$e/data/?format=jsonld" "$DISC_DIR/listings/${c}__${e}__data.json" \
      || echo "warn: no data listing for $c/$e"
  done
  echo "cycle=$c experiments=$(echo $exps | wc -w)"
done

python3 -I "$RECIPE_DIR/scripts/select_sources.py" "$DISC_DIR/listings" "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] discover done dataset=$DATASET_ID"
