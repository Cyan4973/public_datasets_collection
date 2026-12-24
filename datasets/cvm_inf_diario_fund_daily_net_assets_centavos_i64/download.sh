#!/usr/bin/env bash
# Download the 60 frozen monthly CVM Informe Diario zips (2021-01..2025-12)
# pinned in resources.tsv, plus the CKAN package record (license evidence)
# and the data dictionary. Every zip is size-checked against the pin and then
# semantically validated (single pinned member, central-directory CRC-32 and
# sizes, full inflate with CRC check, known header layout, every row parses
# to exact numeric(17,2) centavos); a provenance JSON with the sha256 is
# written per month. Resumable: curl -C - into .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cvm_inf_diario_fund_daily_net_assets_centavos_i64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PKG_URL="https://dados.cvm.gov.br/api/3/action/package_show?id=fi-doc-inf_diario"
META_URL="https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/META/meta_inf_diario_fi.txt"
UA="openzl-public-datasets-cvm-inf-diario/1.0"
mkdir -p "$DL/meta" "$DL/provenance" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/cvm.py" selftest

# License / schema evidence (small; re-fetched each run).
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 5000000 -A "$UA" \
  -o "$DL/meta/package_show.json.part" "$PKG_URL"
mv "$DL/meta/package_show.json.part" "$DL/meta/package_show.json"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 1000000 -A "$UA" \
  -o "$DL/meta/meta_inf_diario_fi.txt.part" "$META_URL"
mv "$DL/meta/meta_inf_diario_fi.txt.part" "$DL/meta/meta_inf_diario_fi.txt"
python3 -I "$RECIPE_DIR/scripts/cvm.py" check-meta \
  --package "$DL/meta/package_show.json" --meta "$DL/meta/meta_inf_diario_fi.txt"

while IFS=$'\t' read -r month url size etag lm member method crc csize usize; do
  name="inf_diario_fi_${month}.zip"
  out="$DL/$name"
  prov="$DL/provenance/$month.json"
  if [ -s "$out" ] && [ -s "$prov" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    echo "cache_hit month=$month"
    continue
  fi
  rm -f "$prov"
  # Liveness and drift check of the served object: a frozen month must keep its pinned size.
  hdr="$(curl -fsSIL --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$url" | tr -d '\r')"
  s_size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  s_etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
  s_lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  if [ "$s_size" != "$size" ]; then
    echo "FATAL: $name served size '$s_size' != pinned $size (frozen month was re-published?)" >&2
    exit 1
  fi
  if [ "$s_etag" != "$etag" ]; then
    echo "WARNING: $name served ETag '$s_etag' != pinned '$etag'; content is still checked by size and member CRC-32"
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
    echo "FATAL: $name downloaded $got bytes, expected $size" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  python3 -I "$RECIPE_DIR/scripts/cvm.py" validate-zip --resources "$RECIPE_DIR/resources.tsv" \
    --month "$month" --zip "$out" --provenance "$prov" --etag "$s_etag" --last-modified "$s_lm" || {
      echo "FATAL: semantic validation failed for $name" >&2
      mv "$out" "$out.invalid"
      exit 1
    }
done < <(tail -n +2 "$RECIPE_DIR/resources.tsv")

n="$(ls "$DL"/provenance/*.json | wc -l | tr -d ' ')"
bytes="$(cat "$DL"/inf_diario_fi_*.zip | wc -c | tr -d ' ')"
if [ "$n" != "60" ]; then
  echo "FATAL: expected 60 validated months, found $n" >&2
  exit 1
fi
echo "validated_months=$n zip_bytes=$bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
