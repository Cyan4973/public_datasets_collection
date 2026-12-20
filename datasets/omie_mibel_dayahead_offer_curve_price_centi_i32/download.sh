#!/usr/bin/env bash
# Download the 21 OMIE curva_pbc_uof monthly zips (202401 .. 202509, the
# hourly-MTU window) pinned in sources.tsv, plus the OMIE legal notice
# (licence evidence) and the file-access listing (size re-check).
#
# - The OMIE file server ignores HTTP Range, so curl -C - must NOT be used
#   (a resumed .part would be corrupted). Each zip is fetched whole into a
#   fresh .part (any old .part is deleted first) with retries and a
#   stall-based abort (--speed-limit/--speed-time, no --max-time).
# - The live listing is re-fetched first; every pinned zip must still be
#   listed with the pinned byte size (OMIE republished 202503..202506 on
#   2026-12-16; a further republication changes sizes and aborts the run).
# - Each body must pass scripts/omie.py validate: exact pinned size, pinned
#   sha256 where sources.tsv has one, zipfile.testzip(), member names
#   curva_pbc_uof_YYYYMMDD.<rev> covering every day of the month (highest
#   revision taken), header V8 (Hora/Energia) or V9 (Periodo/Potencia/
#   Tipologia), auction date in preamble and rows, hourly periods 1..23/24/25
#   matching the DST calendar, every offered price an exact 2-decimal value
#   within [-500.00, 4000.00] EUR/MWh (SDAC harmonised limits) and the month
#   peaking at >= 3000.00 (rejects the older 180.30 regime).
#   Only then is the .part renamed. A failing body is kept as
#   <file>.rejected and the run exits non-zero.
# - Re-runs skip zips that already validate. SHA256SUMS is rewritten at the end.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="omie_mibel_dayahead_offer_curve_price_centi_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DOWNLOAD_DIR/monthly"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/omie.py"
SOURCES="$RECIPE_DIR/sources.tsv"
BASE="https://www.omie.es/es/file-download?parents=curva_pbc_uof&filename="
LISTING="https://www.omie.es/es/file-access-list?parents%5B0%5D=/&parents%5B1%5D=Mercado%20Diario&parents%5B2%5D=1.%20Precios&dir=Curvas%20agregadas%20de%20oferta%20y%20demanda%20del%20mercado%20diario%20incluyendo%20unidades%20de%20oferta&realdir=curva_pbc_uof"
LEGAL="https://www.omie.es/es/aviso-legal"
UA="openzl-public-datasets-omie/1.0"

mkdir -p "$ZIP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # url output
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Licence evidence: the legal notice must still carry the free-use clause.
small_get "$LEGAL" "$DOWNLOAD_DIR/aviso_legal.html"
python3 -I - "$DOWNLOAD_DIR/aviso_legal.html" <<'PY'
import html, re, sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
for needle in ("puede ser utilizada libremente", "se respete íntegramente su contenido original", "se debe citar la fuente"):
    if needle not in text:
        sys.exit(f"FATAL: legal notice no longer contains {needle!r}")
print("legal notice ok: free-use clause and source-citation clause present")
PY

# 2. Listing: pinned sizes must still match.
small_get "$LISTING" "$DOWNLOAD_DIR/file_access_list.html"
if ! python3 -I "$TOOL" check-list --listing "$DOWNLOAD_DIR/file_access_list.html" --sources "$SOURCES"; then
  echo "FATAL: OMIE listing no longer matches pinned sources.tsv (republished?)" >&2
  exit 1
fi

# 3. Monthly zips.
: > "$DOWNLOAD_DIR/validation.jsonl.part"
n=0
fetched=0
while IFS=$'\t' read -r -u 3 ym name bytes _epoch sha; do
  [ "$ym" = "year_month" ] && continue
  [ -n "$name" ] || continue
  n=$((n + 1))
  final="$ZIP_DIR/$name"
  if [ -f "$final" ]; then
    if out="$(python3 -I "$TOOL" validate --file "$final" --bytes "$bytes" --ym "$ym" --sha256 "$sha")"; then
      echo "$out" >> "$DOWNLOAD_DIR/validation.jsonl.part"
      echo "[$n/21] cached ok $name"
      continue
    fi
    echo "$out"
    echo "cached $name failed validation; re-fetching"
    rm -f "$final"
  fi
  # A body rejected by an earlier (stricter) validator is reused if it now
  # validates (exact pinned size + pinned sha256 where present).
  if [ -f "$final.rejected" ]; then
    if out="$(python3 -I "$TOOL" validate --file "$final.rejected" --bytes "$bytes" --ym "$ym" --sha256 "$sha")"; then
      mv "$final.rejected" "$final"
      echo "$out" >> "$DOWNLOAD_DIR/validation.jsonl.part"
      echo "[$n/21] reused previously rejected body $name: $out"
      continue
    fi
    echo "$out"
    rm -f "$final.rejected"
  fi
  part="$final.part"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$part"   # server ignores Range: always restart from byte 0
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize $((bytes + 1048576)) \
        --user-agent "$UA" --output "$part" "$BASE$name"; then
      if [ "$(stat -c %s "$part")" -eq "$bytes" ]; then
        ok=1
        break
      fi
      echo "short/oversized body for $name ($(stat -c %s "$part") != $bytes) attempt=$attempt"
    else
      echo "curl failed $name attempt=$attempt"
    fi
    sleep $((attempt * 10))
  done
  if [ "$ok" -ne 1 ]; then
    rm -f "$part"
    echo "FATAL: could not fetch $BASE$name with the pinned size $bytes" >&2
    exit 1
  fi
  if ! out="$(python3 -I "$TOOL" validate --file "$part" --bytes "$bytes" --ym "$ym" --sha256 "$sha")"; then
    echo "$out"
    mv -f "$part" "$final.rejected"
    echo "FATAL: $name failed validation; body kept as $final.rejected" >&2
    exit 1
  fi
  echo "$out" >> "$DOWNLOAD_DIR/validation.jsonl.part"
  echo "[$n/21] $out"
  mv "$part" "$final"
  fetched=$((fetched + 1))
done 3< "$SOURCES"

count="$(ls "$ZIP_DIR"/curva_pbc_uof_*.zip | wc -l)"
if [ "$count" -ne 21 ] || [ "$n" -ne 21 ]; then
  echo "FATAL: expected 21 monthly zips, found $count (listed $n)" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/validation.jsonl.part" "$DOWNLOAD_DIR/validation.jsonl"
( cd "$ZIP_DIR" && sha256sum curva_pbc_uof_*.zip > ../SHA256SUMS )
echo "files=$count fetched_this_run=$fetched total_bytes=$(du -cb "$ZIP_DIR"/curva_pbc_uof_*.zip | tail -1 | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
