#!/usr/bin/env bash
# Fetch the 320 pinned BRO GLD dossiers (sources.tsv) as seriesAsCsv from the
# public BRO GLD API: one CSV per dossier (epoch-ms timestamp + value/comment
# columns per observation tier). Resumable at file granularity: files already
# present and structurally valid are skipped. The endpoint ignores HTTP Range,
# so an interrupted file is re-fetched whole.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bro_gld_groundwater_level_logger_mm_i16"
SERIES_URL="https://publiek.broservices.nl/gm/gld/v1/seriesAsCsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/series"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bro-gld-download/1.0"
EXPECTED_SOURCES=320
SOURCES_SHA256="a0e6366d4ba3df3f202a3259f89836fe83431d8852cf7e2bff14e0cb5dd4e3f7"
PACE_SECONDS="${BRO_PACE_SECONDS:-0.3}"
PY="python3 -I $RECIPE_DIR/scripts/bro_gld.py"

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

got_sha="$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
[[ "$got_sha" = "$SOURCES_SHA256" ]] || { echo "sources.tsv sha256 $got_sha != pinned $SOURCES_SHA256" >&2; exit 1; }
n_sources="$(tail -n +2 "$RECIPE_DIR/sources.tsv" | grep -c .)"
[[ "$n_sources" = "$EXPECTED_SOURCES" ]] || { echo "sources.tsv lists $n_sources dossiers, expected $EXPECTED_SOURCES" >&2; exit 1; }

MAX_UNAVAILABLE=16   # tolerate up to 5% dossiers withdrawn upstream (HTTP 404) since pinning
UNAVAIL="$DOWNLOAD_DIR/unavailable.tsv"
: > "$UNAVAIL.part"
fetched=0; cached=0; failed=0; unavailable=0; i=0
while IFS=$'\t' read -r bro_id _rest; do
  [[ "$bro_id" != "bro_id" ]] || continue
  [[ "$bro_id" =~ ^GLD[0-9]{12}$ ]] || { echo "bad bro_id '$bro_id' in sources.tsv" >&2; exit 1; }
  i=$((i + 1))
  target="$CSV_DIR/$bro_id.csv"
  if [[ -s "$target" ]] && $PY check-one "$target" "$bro_id" 2>/dev/null; then
    cached=$((cached + 1)); continue
  fi
  rm -f "$target"
  code="$(curl --silent --show-error --globoff --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 512 --speed-time 180 --max-filesize 300000000 \
    --user-agent "$UA" -H 'Accept: text/plain, text/csv' \
    --output "$target.part" --write-out '%{http_code}' \
    "$SERIES_URL/$bro_id" || echo "curl_error")"
  if [[ "$code" = 200 ]] && $PY check-one "$target.part" "$bro_id"; then
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  elif [[ "$code" = 404 ]]; then
    echo "unavailable $bro_id http=404 (withdrawn since pinning)" >&2
    printf '%s\t404\n' "$bro_id" >> "$UNAVAIL.part"
    rm -f "$target.part"
    unavailable=$((unavailable + 1))
  else
    echo "reject $bro_id http=$code bytes=$(stat -c %s "$target.part" 2>/dev/null || echo 0) head=$(head -c 160 "$target.part" 2>/dev/null | tr -d '\n')" >&2
    rm -f "$target.part"
    failed=$((failed + 1))
  fi
  if (( i % 20 == 0 )); then
    echo "[$(date -Is)] progress $i/$n_sources fetched=$fetched cached=$cached failed=$failed unavailable=$unavailable bytes=$(du -sb "$CSV_DIR" | cut -f1)"
  fi
  sleep "$PACE_SECONDS"
done < "$RECIPE_DIR/sources.tsv"

mv "$UNAVAIL.part" "$UNAVAIL"
echo "fetch pass done fetched=$fetched cached=$cached failed=$failed unavailable=$unavailable"
if (( unavailable > MAX_UNAVAILABLE )); then
  echo "$unavailable dossiers unavailable (> $MAX_UNAVAILABLE); sources.tsv needs re-pinning" >&2
  exit 1
fi
if (( failed > 0 )); then
  echo "$failed dossiers failed; re-run download.sh to resume" >&2
  exit 1
fi

$PY validate --sources "$RECIPE_DIR/sources.tsv" --csv-dir "$CSV_DIR" \
  --unavailable "$UNAVAIL" --manifest-out "$DOWNLOAD_DIR/download_manifest.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID dossiers=$n_sources bytes=$(du -sb "$CSV_DIR" | cut -f1)"
