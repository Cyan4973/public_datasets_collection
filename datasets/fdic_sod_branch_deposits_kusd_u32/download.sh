#!/usr/bin/env bash
# Fetch the FDIC Summary of Deposits branch table (api.fdic.gov/banks/sod) for
# survey years 1994-2026 as pinned YEAR x CERT-range shards (scripts/shards.tsv),
# one JSON request per shard (fields CERT,BRNUM,DEPSUMBR, limit=10000, no
# offset paging). Each shard must echo the pinned filter, report the pinned
# meta.total, contain exactly that many rows with integer CERT/BRNUM/DEPSUMBR,
# CERTs inside the shard range, ID == YEAR_CERT_BRNUM, unique (CERT,BRNUM) and
# DEPSUMBR in uint32. Afterwards every year must add up to its pinned total
# (scripts/years.tsv). Any count drift is fatal (upstream revision -> rerun
# scripts/discover.py and update the pins).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fdic_sod_branch_deposits_kusd_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

API="https://api.fdic.gov/banks/sod"
SOD="$RECIPE_DIR/scripts/sod.py"
SHARDS="$RECIPE_DIR/scripts/shards.tsv"
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$SOD" selftest

n=0; fetched=0
while IFS=$'\t' read -r -u 3 year lo hi expected; do
  [[ "$year" == "year" ]] && continue
  n=$((n + 1))
  name="sod_${year}_cert_${lo}_${hi}.json"
  target="$DL_DIR/$name"
  if [[ -f "$target" ]] && python3 -I "$SOD" validate-shard --file "$target" \
       --year "$year" --lo "$lo" --hi "$hi" --expected "$expected" >/dev/null 2>&1; then
    echo "cache_hit $name"
    continue
  fi
  # filters=YEAR:<y> AND CERT:[<lo> TO <hi>] (URL-encoded)
  url="$API?filters=YEAR%3A${year}%20AND%20CERT%3A%5B${lo}%20TO%20${hi}%5D&fields=CERT%2CBRNUM%2CDEPSUMBR&limit=10000&offset=0&format=json"
  ok=0
  for attempt in 1 2 3 4; do
    rm -f "$target.part"
    if curl -fsS -L --retry 8 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --max-time 600 -o "$target.part" "$url"; then
      if python3 -I "$SOD" validate-shard --file "$target.part" \
           --year "$year" --lo "$lo" --hi "$hi" --expected "$expected"; then
        mv "$target.part" "$target"; ok=1; break
      fi
      echo "validation failed for $name (attempt $attempt)" >&2
    else
      echo "curl failed for $name (attempt $attempt)" >&2
    fi
    sleep $((attempt * 10))
  done
  if [[ "$ok" != 1 ]]; then
    echo "giving up on $name ($url)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  sleep 0.5
done 3< "$SHARDS"
echo "shards=$n fetched_now=$fetched"

python3 -I "$SOD" validate-years --dl-dir "$DL_DIR" --recipe-dir "$RECIPE_DIR"
(cd "$DL_DIR" && sha256sum sod_*_cert_*.json > SHA256SUMS)
bytes=$(cat "$DL_DIR"/sod_*_cert_*.json | wc -c)
echo "[$(date -Is)] download done shards=$n bytes=$bytes (sha256 per shard in downloads/$DATASET_ID/SHA256SUMS)"
