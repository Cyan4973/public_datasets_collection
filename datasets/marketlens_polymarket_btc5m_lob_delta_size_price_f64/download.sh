#!/usr/bin/env bash
# Fetch, at a pinned revision of the depositor's own Hugging Face dataset
# marketlens/polymarket-btc-5m-l2-depth (Marketlens, CC BY 4.0; DataCite
# records Zenodo DOI 10.5281/zenodo.21933084 as 'IsIdenticalTo' this repo):
#   README.md       dataset card (license + provenance evidence)
#   markets.parquet the 288-market spine (open/close/resolution, tick size)
#   deltas.parquet  41,591,670 order-book level updates (292 MB, resumable)
# Every file is checked against its pinned size and SHA-256 (the HF LFS oid /
# x-linked-etag); the DataCite record of the DOI must list rightsIdentifier
# cc-by-4.0. Then scripts/polymarket_size.py preflight validates the Parquet
# contract (PAR1 magic, writer 19.0.1, exact 7-column schema, 41,591,670 rows
# in 984 row groups, zero nulls, 288 tick-0.01 five-minute markets) and
# decode-checks the size column of the first and last row groups.
# snapshots.parquet and trades.parquet are not fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="marketlens_polymarket_btc5m_lob_delta_size_price_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

HF_REPO="https://huggingface.co/datasets/marketlens/polymarket-btc-5m-l2-depth"
HF_REV="e4856cdda097e0897d66f0d383e1940f91309d97"
README_BYTES=8878
README_SHA256="b2ab0c25544294c6913f1cc64ba000c1902022d9564de72444913b664363030d"
MARKETS_BYTES=40251
MARKETS_SHA256="5bc119e26a3184968a518b624fb639e4e15d0c0d5f0a9b9ea714c6a4cf76dfd1"
DELTAS_BYTES=291726944
DELTAS_SHA256="5796c8ceed13bc3021e141ae75e93be51f1fc385ef4ad0a05abedae9620ce6cf"
UA="openzl-public-datasets-polymarket-btc5m/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$HF_REV"

python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py" < /dev/null

check_pinned() {  # file bytes sha256 label [message-prefix]
  local got pfx="${5:-FATAL}"
  got="$(stat -c %s "$1")"
  [[ "$got" == "$2" ]] || { echo "$pfx: $4 size $got != $2" >&2; return 1; }
  printf '%s  %s\n' "$3" "$1" | sha256sum --check --status \
    || { echo "$pfx: $4 sha256 mismatch (expected $3)" >&2; return 1; }
}

small_get() {  # path output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$HF_REPO/resolve/$HF_REV/$1" < /dev/null
  mv "$2.part" "$2"
}

# 1. Dataset card: license and provenance evidence.
readme="$DOWNLOAD_DIR/README.md"
small_get "README.md" "$readme" 200000
check_pinned "$readme" "$README_BYTES" "$README_SHA256" "README.md"
grep -q '^license: cc-by-4.0$' "$readme" || { echo "FATAL: card lacks 'license: cc-by-4.0'" >&2; exit 1; }
grep -q '10.5281/zenodo.21933084' "$readme" || { echo "FATAL: card lacks the Zenodo DOI" >&2; exit 1; }
grep -q 'This day is complete' "$readme" || { echo "FATAL: card lacks the completeness statement" >&2; exit 1; }
echo "readme_ok bytes=$README_BYTES sha256=$README_SHA256 license=cc-by-4.0"

# 1b. DataCite record of the Zenodo DOI: the rights list must name cc-by-4.0
#     (checked field only; the JSON itself is not hash-pinned or kept).
datacite="$LOG_DIR/datacite_zenodo_21933084.json"
rm -f "$datacite"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 3 --retry-all-errors \
  --connect-timeout 30 --max-time 120 --max-filesize 1000000 \
  --user-agent "$UA" --output "$datacite" \
  "https://api.datacite.org/dois/10.5281/zenodo.21933084" < /dev/null
python3 -I -B - "$datacite" <<'PY'
import json, sys
attrs = json.load(open(sys.argv[1]))["data"]["attributes"]
ids = [r.get("rightsIdentifier", "").lower() for r in attrs.get("rightsList", [])]
if "cc-by-4.0" not in ids:
    sys.exit(f"FATAL: DataCite rightsList {ids} lacks cc-by-4.0")
rel = [r.get("relatedIdentifier") for r in attrs.get("relatedIdentifiers", [])
       if r.get("relationType") == "IsIdenticalTo"]
print(f"datacite_ok rights={ids} is_identical_to={rel}")
PY

# 2. Market spine.
markets="$DOWNLOAD_DIR/markets.parquet"
small_get "markets.parquet" "$markets" 1000000
check_pinned "$markets" "$MARKETS_BYTES" "$MARKETS_SHA256" "markets.parquet"
echo "markets_ok bytes=$MARKETS_BYTES sha256=$MARKETS_SHA256"

# 3. deltas.parquet: resumable, stall-bounded (no --max-time). A partial file
#    larger than the pinned size is discarded; a complete file with the wrong
#    hash is deleted so the next run starts clean.
deltas="$DOWNLOAD_DIR/deltas.parquet"
if [[ "${FORCE_DOWNLOAD:-0}" == "1" ]]; then rm -f "$deltas" "$deltas.part"; fi
if [[ -f "$deltas" ]] && check_pinned "$deltas" "$DELTAS_BYTES" "$DELTAS_SHA256" "deltas.parquet (existing)" "stale, refetching"; then
  echo "deltas already present and verified"
else
  rm -f "$deltas"
  attempt=0
  while :; do
    have=0
    [[ -f "$deltas.part" ]] && have="$(stat -c %s "$deltas.part")"
    if (( have > DELTAS_BYTES )); then
      echo "partial file larger than pinned size ($have > $DELTAS_BYTES); restarting"
      rm -f "$deltas.part"; have=0
    fi
    (( have == DELTAS_BYTES )) && break
    attempt=$((attempt + 1))
    if (( attempt > 6 )); then
      echo "FATAL: giving up on deltas.parquet after $((attempt - 1)) attempts at $have/$DELTAS_BYTES bytes" >&2
      exit 1
    fi
    echo "fetch deltas.parquet attempt=$attempt resume_from=$have"
    curl --fail --location --silent --show-error --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
      --user-agent "$UA" --output "$deltas.part" \
      "$HF_REPO/resolve/$HF_REV/deltas.parquet" < /dev/null \
      || echo "curl exit=$? (attempt $attempt); will resume"
  done
  if ! check_pinned "$deltas.part" "$DELTAS_BYTES" "$DELTAS_SHA256" "deltas.parquet"; then
    rm -f "$deltas.part"
    exit 1
  fi
  mv "$deltas.part" "$deltas"
fi
echo "deltas_ok bytes=$DELTAS_BYTES sha256=$DELTAS_SHA256"

# 4. Semantic validation of the Parquet contract.
python3 -I -B "$RECIPE_DIR/scripts/polymarket_size.py" preflight --data-root "$DATA_ROOT" < /dev/null

total=$((README_BYTES + MARKETS_BYTES + DELTAS_BYTES))
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$total"
