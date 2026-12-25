#!/usr/bin/env bash
# Download all 32 monthly CCEE geracao_horaria_usina gzip CSVs (202403..202610)
# pinned by CKAN resource name and size in resources.tsv. The pda-download
# URLs are resolved from the CKAN package_show record at download time (the
# URL tokens may rotate); package_show is also the license evidence and must
# still declare CC-BY-4.0. Each file is size-checked against the pin before
# and after transfer, then semantically validated (full multi-member gunzip
# with CRC/ISIZE checks, header contains GERACAO_CENTRO_GRAVIDADE, first row
# belongs to the month); a provenance JSON with the sha256 is written per
# month. Resumable: curl -C - into .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ccee_geracao_horaria_usina_centro_gravidade_generation_wh_i64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PKG_URL="https://dadosabertos.ccee.org.br/api/3/action/package_show?id=geracao_horaria_usina"
UA="openzl-public-datasets-ccee-geracao/1.0"
mkdir -p "$DL/meta" "$DL/provenance" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ccee.py" selftest

# License evidence and URL resolution (small; re-fetched each run).
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 5000000 -A "$UA" \
  -o "$DL/meta/package_show.json.part" "$PKG_URL"
mv "$DL/meta/package_show.json.part" "$DL/meta/package_show.json"
python3 -I "$RECIPE_DIR/scripts/ccee.py" resolve --package "$DL/meta/package_show.json" \
  --resources "$RECIPE_DIR/resources.tsv" --out "$DL/meta/resolved.tsv"

while IFS=$'\t' read -r month url size; do
  out="$DL/geracao_horaria_usina_${month}.csv.gz"
  prov="$DL/provenance/$month.json"
  if [ -s "$out" ] && [ -s "$prov" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    echo "cache_hit month=$month"
    continue
  fi
  rm -f "$prov"
  # Liveness and drift check: one-byte range GET must report the pinned total size.
  total="$(curl -fsSL --retry 5 --retry-delay 3 --max-time 60 -A "$UA" -r 0-0 -D - -o /dev/null "$url" \
    | tr -d '\r' | awk -F': ' 'tolower($1)=="content-range"{v=$2} END{print v}' | sed 's#.*/##')"
  if [ "$total" != "$size" ]; then
    echo "FATAL: month $month served size '$total' != pinned $size (re-published? re-pin resources.tsv)" >&2
    exit 1
  fi
  if [ -s "$out" ]; then mv "$out" "$out.part"; fi
  if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then rm -f "$out.part"; fi
  if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$size" ]; then
    echo "resume_complete month=$month"
  else
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -A "$UA" -o "$out.part" "$url"
  fi
  got="$(wc -c < "$out.part" | tr -d ' ')"
  if [ "$got" != "$size" ]; then
    echo "FATAL: month $month downloaded $got bytes, expected $size" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  python3 -I "$RECIPE_DIR/scripts/ccee.py" validate-gz --resources "$RECIPE_DIR/resources.tsv" \
    --month "$month" --gz "$out" --provenance "$prov" --url "$url" || {
      echo "FATAL: semantic validation failed for month $month" >&2
      mv "$out" "$out.invalid"
      exit 1
    }
done < "$DL/meta/resolved.tsv"

n="$(ls "$DL"/provenance/*.json | wc -l | tr -d ' ')"
bytes="$(cat "$DL"/geracao_horaria_usina_*.csv.gz | wc -c | tr -d ' ')"
if [ "$n" != "32" ]; then
  echo "FATAL: expected 32 validated months, found $n" >&2
  exit 1
fi
echo "validated_months=$n gz_bytes=$bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
