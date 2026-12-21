#!/usr/bin/env bash
# Download Elexon BMRS Bid-Offer Data (dataset BOD) for the 61 CCGT BM Units
# pinned in sources.tsv, one anonymous per-BMU request per UTC calendar year
# 2017-2025 (549 requests):
#   https://data.elexon.co.uk/bmrs/api/v1/datasets/BOD/stream?from=Y-01-01T00:00Z&to=Y+1-01-01T00:00Z&bmUnit=<unit>
# Responses are requested gzip-encoded (Accept-Encoding: gzip, no --compressed)
# so the gzip body is stored as-is (~10x smaller than the JSON, ~0.8-1.2 MB
# per active unit-year).  Each body is written to a .part file, validated by
# scripts/bod.py validate (gzip/JSON list decodes, every record has the BOD
# keys, dataset BOD, the requested bmUnit, well-formed timestamps inside the
# (upper-bound-inclusive) requested window, integer pairId, numeric offer/bid),
# then renamed to bod/<unit>/<year>.json.gz.  A failed validation keeps the
# body as <file>.rejected and exits non-zero.  Empty lists (unit not
# registered that year) are valid and counted.  Re-runs skip files that still
# validate.  Never issues all-BMU queries.  Also fetches the licence page (must
# carry the attribution statement) and the BM Unit reference list (evidence;
# pinned units missing from it or no longer CCGT are reported, not fatal).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="elexon_bmrs_bod_ccgt_offer_price_pence_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BOD_DIR="$DOWNLOAD_DIR/bod"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/bod.py"
API="https://data.elexon.co.uk/bmrs/api/v1"
UA="openzl-public-datasets-elexon-bod/1.0"
CURL_COMMON=(--fail --silent --show-error --location --retry 8 --retry-delay 5 --retry-connrefused
             --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$BOD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

# Licence page (small HTML, kept as evidence; must still carry the attribution text).
lic="$DOWNLOAD_DIR/licence.html"
curl "${CURL_COMMON[@]}" --max-filesize 5000000 --output "$lic.part" \
  "https://www.elexon.co.uk/bsc/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/"
if ! grep -q "Contains BMRS data" "$lic.part"; then
  echo "FATAL: licence page no longer contains the BMRS attribution statement" >&2
  exit 1
fi
mv "$lic.part" "$lic"

# BM Unit reference list (evidence for sources.tsv; ~2.2 MB JSON).
ref="$DOWNLOAD_DIR/bmunits_all.json"
curl "${CURL_COMMON[@]}" --max-filesize 50000000 --output "$ref.part" "$API/reference/bmunits/all"
python3 -I - "$ref.part" "$RECIPE_DIR/sources.tsv" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if not isinstance(d, list) or len(d) < 1000 or "elexonBmUnit" not in d[0]:
    sys.exit("FATAL: reference/bmunits/all is not the expected BM Unit list")
cur = {x.get("elexonBmUnit"): x.get("fuelType") for x in d}
pinned = [l.split("\t")[0] for l in open(sys.argv[2], encoding="utf-8").read().splitlines()[1:] if l.strip()]
drift = [u for u in pinned if cur.get(u) != "CCGT"]
new = sorted(u for u, f in cur.items() if f == "CCGT" and u and u not in pinned)
print(f"reference list: {len(d)} BM Units; pinned CCGT units={len(pinned)}; "
      f"pinned no longer CCGT/listed={drift}; new CCGT units not pinned={new}")
PY
mv "$ref.part" "$ref"

n=0
fetched=0
empty=0
total="$(python3 -I "$TOOL" jobs --recipe-dir "$RECIPE_DIR" | wc -l)"
while IFS=$'\t' read -r -u 3 unit year; do
  [ -n "$unit" ] || continue
  n=$((n + 1))
  mkdir -p "$BOD_DIR/$unit"
  final="$BOD_DIR/$unit/$year.json.gz"
  if [ -f "$final" ]; then
    if python3 -I "$TOOL" validate --file "$final" --unit "$unit" --year "$year" > /dev/null; then
      continue
    fi
    echo "cached $unit $year failed validation; re-fetching"
    rm -f "$final"
  fi
  next=$((year + 1))
  url="$API/datasets/BOD/stream?from=${year}-01-01T00:00Z&to=${next}-01-01T00:00Z&bmUnit=${unit}"
  part="$final.part"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$part"
    if curl "${CURL_COMMON[@]}" --max-filesize 300000000 -H "Accept-Encoding: gzip" \
        -H "Accept: application/json" --output "$part" "$url"; then
      ok=1
      break
    fi
    echo "curl failed $unit $year attempt=$attempt; sleeping"
    sleep $((attempt * 15))
  done
  if [ "$ok" -ne 1 ]; then
    echo "FATAL: could not fetch $url" >&2
    exit 1
  fi
  if ! out="$(python3 -I "$TOOL" validate --file "$part" --unit "$unit" --year "$year")"; then
    echo "$out"
    mv -f "$part" "$final.rejected"
    echo "FATAL: $unit $year failed validation; body kept as $final.rejected" >&2
    exit 1
  fi
  echo "[$n/$total] $out"
  case "$out" in *EMPTY*) empty=$((empty + 1)) ;; esac
  mv "$part" "$final"
  fetched=$((fetched + 1))
  sleep 0.5
done 3< <(python3 -I "$TOOL" jobs --recipe-dir "$RECIPE_DIR")

count="$(find "$BOD_DIR" -name '*.json.gz' -type f | wc -l)"
echo "jobs=$n fetched_this_run=$fetched empty_this_run=$empty files=$count"
if [ "$count" -ne "$total" ]; then
  echo "FATAL: expected $total stream files, found $count" >&2
  exit 1
fi
( cd "$DOWNLOAD_DIR" && find bod -name '*.json.gz' -type f | sort | xargs sha256sum > SHA256SUMS )
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
