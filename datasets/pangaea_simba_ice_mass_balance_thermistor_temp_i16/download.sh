#!/usr/bin/env bash
# Fetch the 96 pinned PANGAEA "Temperature measurements from SIMBA-type sea ice
# mass balance buoy <name>" datasets (datasets.tsv) as PANGAEA tab-delimited
# textfiles (~141.5 MB in total, 116 KB - 4.2 MB each).
#
# * PANGAEA ignores HTTP Range on these dynamically rendered textfiles, so every
#   file is fetched whole into a .part file (no resume) and renamed only after
#   it passes scripts/simba_check.py (citation DOI + title + buoy name, CC-BY-4.0
#   license line, >= 100 'T tech [°C] (Thermistor k)' columns, rectangular rows,
#   non-empty non-geocode cell count == pinned PANGAEA 'data points').
# * Requests are spaced ~1.5 s apart; HTTP 429/503 (and transport errors) are
#   retried with backoff, honouring Retry-After.
# * PANGAEA publishes no checksums: the size and SHA-256 of every accepted file
#   are recorded in downloads/<id>/sha256.tsv, which build.sh and verify.sh
#   check. A size different from the probe-time size (datasets.tsv) is only a
#   warning (the header text may be re-rendered); the semantic checks are fatal.
# * Already-present files that still pass the checks are kept
#   (FORCE_DOWNLOAD=1 refetches everything).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_simba_ice_mass_balance_thermistor_temp_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TAB_DIR="$DOWNLOAD_DIR/tab"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINNED="$RECIPE_DIR/datasets.tsv"
CHECK="$RECIPE_DIR/scripts/simba_check.py"
UA="openzl-public-datasets-acquisition/1.0"
EXPECTED_DATASETS=96

mkdir -p "$TAB_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$CHECK" selftest

n_pinned=$(($(wc -l < "$PINNED") - 1))
if [ "$n_pinned" != "$EXPECTED_DATASETS" ]; then
  echo "FATAL: datasets.tsv lists $n_pinned datasets, expected $EXPECTED_DATASETS" >&2
  exit 1
fi

# Only pinned files may live in the tab directory.
shopt -s nullglob
for f in "$TAB_DIR"/*; do
  base="$(basename "$f")"
  pid="${base#PANGAEA.}"; pid="${pid%%.*}"
  if ! awk -F'\t' -v p="$pid" 'NR > 1 && $1 == p { found = 1 } END { exit !found }' "$PINNED"; then
    echo "removing unpinned $base"
    rm -f "$f"
  fi
done
shopt -u nullglob

# fetch URL OUT: whole-file GET with retries on 429/503/transport errors.
fetch() {
  local url="$1" out="$2" attempt=0 rc code ra
  while :; do
    rm -f "$out.part" "$out.hdr"
    rc=0
    code="$(curl --silent --show-error --location --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
      --user-agent "$UA" --dump-header "$out.hdr" --output "$out.part" \
      --write-out '%{http_code}' "$url")" || rc=$?
    if [ "$rc" = 0 ] && [ "$code" = 200 ]; then
      rm -f "$out.hdr"
      return 0
    fi
    attempt=$((attempt + 1))
    ra=""
    if [ "$code" = 429 ] || [ "$code" = 503 ]; then
      ra="$(grep -i '^retry-after:' "$out.hdr" 2>/dev/null | tail -n 1 | tr -dc '0-9' || true)"
    fi
    [ -n "$ra" ] || ra=$((attempt * attempt * 10))
    [ "$ra" -le 600 ] || ra=600
    echo "GET $url failed: curl rc=$rc http=$code (attempt $attempt); sleeping ${ra}s"
    if [ "$attempt" -ge 10 ]; then
      rm -f "$out.part" "$out.hdr"
      echo "FATAL: giving up on $url" >&2
      exit 1
    fi
    sleep "$ra"
  done
}

LEDGER_TMP="$DOWNLOAD_DIR/sha256.tsv.part"
printf 'pangaea_id\tbuoy\tfile\tsize_bytes\tsha256\n' > "$LEDGER_TMP"
fetched=0
cached=0
size_drift=0
n=0
while IFS=$'\t' read -r -u 3 pid buoy dpoints probe_size; do
  [ "$pid" = "pangaea_id" ] && continue
  n=$((n + 1))
  file="PANGAEA.$pid.tab"
  out="$TAB_DIR/$file"
  url="https://doi.pangaea.de/10.1594/PANGAEA.$pid?format=textfile"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
    && python3 -I "$CHECK" check "$out" "$pid" "$buoy" "$dpoints" >/dev/null 2>&1; then
    cached=$((cached + 1))
  else
    ok=0
    for attempt in 1 2 3; do
      fetch "$url" "$out"
      if python3 -I "$CHECK" check "$out.part" "$pid" "$buoy" "$dpoints"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
      echo "PANGAEA.$pid attempt $attempt failed validation; retrying"
      rm -f "$out.part"
      sleep $((attempt * 15))
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: no valid textfile for PANGAEA.$pid ($buoy)" >&2
      exit 1
    fi
    fetched=$((fetched + 1))
    sleep 1.5
  fi
  size="$(stat -c %s "$out")"
  if [ "$size" != "$probe_size" ]; then
    echo "WARNING: PANGAEA.$pid size $size differs from probe-time size $probe_size (content checks passed)"
    size_drift=$((size_drift + 1))
  fi
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  printf '%s\t%s\t%s\t%s\t%s\n' "$pid" "$buoy" "tab/$file" "$size" "$sha" >> "$LEDGER_TMP"
  if [ $((n % 10)) = 0 ]; then echo "progress $n/$EXPECTED_DATASETS (fetched=$fetched cached=$cached)"; fi
done 3< "$PINNED"

if [ "$n" != "$EXPECTED_DATASETS" ]; then
  echo "FATAL: processed $n datasets, expected $EXPECTED_DATASETS" >&2
  exit 1
fi
mv "$LEDGER_TMP" "$DOWNLOAD_DIR/sha256.tsv"
echo "fetched=$fetched cached=$cached size_drift=$size_drift"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
