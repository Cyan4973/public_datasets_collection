#!/usr/bin/env bash
# Download the 14 yearly BCB SICOR operation files
# SICOR_OPERACAO_BASICA_ESTADO_{2013..2026}.gz pinned in resources.tsv, plus
# license / listing evidence (CKAN package_show for matrizdadoscreditorural,
# BCB page JSON). Drift is fatal: each served object must keep its pinned
# Content-Length and Last-Modified, and the upstream .hash (sha256 of the
# decompressed payload) must equal the pin. After download each file is fully
# validated (decompressed sha256 and gzip CRC-32/ISIZE equal the pins, exact
# 47-column header, every row has 47 fields, DT_EMISSAO dd/mm/yyyy, every
# VL_PARC_CREDITO matches ^-?\d+(\.\d{1,2})?$) and a provenance JSON with the
# .gz sha256 is written. Resumable: curl -C - into .part files.
# If BCB regenerated the files (Wednesdays/Sundays), re-pin with discover.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bcb_sicor_rural_credit_operation_parcel_value_centavos_i64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PKG_URL="https://dadosabertos.bcb.gov.br/api/3/action/package_show?id=matrizdadoscreditorural"
PAGE_URL="https://www.bcb.gov.br/api/paginasite/sitebcb/estabilidadefinanceira/tabelas-credito-rural-proagro"
HASH_BASE="https://www.bcb.gov.br/htms/sicor/DadosBrutos"
UA="openzl-public-datasets-bcb-sicor/1.0"
mkdir -p "$DL/meta" "$DL/provenance" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/sicor.py" selftest

# License / listing evidence (small; re-fetched each run).
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 5000000 -A "$UA" \
  -o "$DL/meta/package_show.json.part" "$PKG_URL"
mv "$DL/meta/package_show.json.part" "$DL/meta/package_show.json"
curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --max-filesize 5000000 -A "$UA" \
  -o "$DL/meta/tabelas-credito-rural-proagro.json.part" "$PAGE_URL"
mv "$DL/meta/tabelas-credito-rural-proagro.json.part" "$DL/meta/tabelas-credito-rural-proagro.json"
python3 -I "$RECIPE_DIR/scripts/sicor.py" check-meta \
  --package "$DL/meta/package_show.json" --page "$DL/meta/tabelas-credito-rural-proagro.json"

while IFS=$'\t' read -r year url size lm etag sha_unc crc isize; do
  name="SICOR_OPERACAO_BASICA_ESTADO_${year}.gz"
  out="$DL/$name"
  prov="$DL/provenance/$year.json"
  if [ -s "$out" ] && [ -s "$prov" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ]; then
    echo "cache_hit year=$year"
    continue
  fi
  rm -f "$prov"
  hdr="$(curl -fsSIL --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$url" | tr -d '\r')"
  s_size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  s_lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  s_etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
  if [ "$s_size" != "$size" ]; then
    echo "FATAL: $name served size '$s_size' != pinned $size (BCB regenerated the file; re-pin with discover.sh)" >&2
    exit 1
  fi
  if [ "$s_lm" != "$lm" ]; then
    echo "FATAL: $name served Last-Modified '$s_lm' != pinned '$lm' (re-pin with discover.sh)" >&2
    exit 1
  fi
  if [ "$s_etag" != "$etag" ]; then
    echo "WARNING: $name served ETag '$s_etag' != pinned '$etag' (size, Last-Modified and content digests still enforced)"
  fi
  pub="$(curl -fsSL --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$HASH_BASE/SICOR_OPERACAO_BASICA_ESTADO_${year}.hash" | tr -d '\r\n ')"
  if [ "$pub" != "$sha_unc" ]; then
    echo "FATAL: $name upstream .hash '$pub' != pinned $sha_unc" >&2
    exit 1
  fi
  if [ -s "$out" ]; then mv "$out" "$out.part"; fi
  if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then rm -f "$out.part"; fi
  if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$size" ]; then
    echo "resume_complete year=$year"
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
  python3 -I "$RECIPE_DIR/scripts/sicor.py" validate --resources "$RECIPE_DIR/resources.tsv" \
    --year "$year" --gz "$out" --provenance "$prov" --last-modified "$s_lm" --etag "$s_etag" || {
      echo "FATAL: semantic validation failed for $name" >&2
      mv "$out" "$out.invalid"
      exit 1
    }
done < <(tail -n +2 "$RECIPE_DIR/resources.tsv")

n="$(ls "$DL"/provenance/*.json | wc -l | tr -d ' ')"
bytes="$(cat "$DL"/SICOR_OPERACAO_BASICA_ESTADO_*.gz | wc -c | tr -d ' ')"
if [ "$n" != "14" ]; then
  echo "FATAL: expected 14 validated yearly files, found $n" >&2
  exit 1
fi
echo "validated_years=$n gz_bytes=$bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
