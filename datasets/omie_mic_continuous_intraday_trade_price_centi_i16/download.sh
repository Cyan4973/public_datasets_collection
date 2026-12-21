#!/usr/bin/env bash
# Download the 18 OMIE continuous-intraday trades monthly zips 202503 .. 202608
# (trades_YYYYMM.zip; the quarter-hour-product era starts on trading day
# 2025-03-19) pinned in sources.tsv, plus the OMIE legal notice (licence
# evidence) and the file-access listing (size re-check).
#
# - The OMIE file server ignores HTTP Range and sends no Content-Length on
#   HEAD, so curl -C - must NOT be used (a resumed .part would be corrupt).
#   Each zip is fetched whole into a fresh .part with retries and a
#   stall-based abort (--speed-limit/--speed-time, no --max-time).
# - The live listing is fetched first; every pinned zip must still be listed
#   with the pinned byte size (a republication changes sizes and aborts).
# - Each body must pass scripts/omie_mic.py validate: exact pinned size,
#   pinned sha256 where sources.tsv has one, zipfile.testzip(), member names
#   trades_YYYYMMDD.<version> inside the month (highest version taken, at
#   most 5 missing days), title row naming XBID and the trading date, the
#   exact 11-column header, every row's Fecha == trading date, and every
#   Precio an exact 2-decimal Spanish-formatted value (or bare '0') within
#   the SIDC +-9999.00 EUR/MWh limits. Only then is the .part renamed. A
#   failing body is kept as <file>.rejected and the run exits non-zero.
# - 202609 is listed but its zip stops at trading day 2026-09-21 upstream
#   (listing of 2026-12-20), so the window ends at 202608; stray zips/bodies
#   not pinned in sources.tsv are removed from the download directory.
# - Re-runs skip zips that already validate. SHA256SUMS records every zip.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="omie_mic_continuous_intraday_trade_price_centi_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DOWNLOAD_DIR/monthly"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/omie_mic.py"
SOURCES="$RECIPE_DIR/sources.tsv"
BASE="https://www.omie.es/es/file-download?parents=trades&filename="
LISTING="https://www.omie.es/es/file-access-list?parents%5B0%5D=/&parents%5B1%5D=Mercado%20Intradiario%20Continuo&parents%5B2%5D=2.%20Programas&dir=Transacciones%20realizadas%20en%20el%20mercado%20intradiario%20continuo&realdir=trades"
LEGAL="https://www.omie.es/es/aviso-legal"
UA="openzl-public-datasets-omie/1.0"
EXPECTED=18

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

# 3. Monthly zips. Remove bodies of months no longer pinned (e.g. an earlier 202609 attempt).
for f in "$ZIP_DIR"/trades_*; do
  [ -e "$f" ] || continue
  base="$(basename "$f")"; base="${base%%.zip*}.zip"
  if ! awk -F'\t' -v n="$base" '$2 == n { found = 1 } END { exit !found }' "$SOURCES"; then
    echo "removing unpinned $f"
    rm -f "$f"
  fi
done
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
      echo "[$n/$EXPECTED] cached ok $name"
      continue
    fi
    echo "$out"
    echo "cached $name failed validation; re-fetching"
    rm -f "$final"
  fi
  # A body rejected by an earlier (stricter) validator is reused if it now validates.
  if [ -f "$final.rejected" ]; then
    if out="$(python3 -I "$TOOL" validate --file "$final.rejected" --bytes "$bytes" --ym "$ym" --sha256 "$sha")"; then
      mv "$final.rejected" "$final"
      echo "$out" >> "$DOWNLOAD_DIR/validation.jsonl.part"
      echo "[$n/$EXPECTED] reused previously rejected body $name"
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
  echo "[$n/$EXPECTED] $out"
  mv "$part" "$final"
  fetched=$((fetched + 1))
done 3< "$SOURCES"

count="$(ls "$ZIP_DIR"/trades_*.zip | wc -l)"
if [ "$count" -ne "$EXPECTED" ] || [ "$n" -ne "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED monthly zips, found $count (listed $n)" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/validation.jsonl.part" "$DOWNLOAD_DIR/validation.jsonl"
( cd "$ZIP_DIR" && sha256sum trades_*.zip > ../SHA256SUMS )
echo "files=$count fetched_this_run=$fetched total_bytes=$(du -cb "$ZIP_DIR"/trades_*.zip | tail -1 | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
