#!/usr/bin/env bash
# Download the PANGAEA 864227 data table and the 7 pinned KCC LASM thin-section BMPs
# (scripts/selection.tsv; every 11th of the 73 ice-section images in depth order).
# hs.pangaea.de serves most of these files from tape: a request for a file that is not
# staged returns HTTP 503 "loading from tape". This script first requests every pending
# file (which queues the tape recall), then polls the pending files round-robin and fetches
# each one in full (resumable .part) as soon as a 1200-byte range probe returns HTTP 206.
# Every file must be an 8-bit BI_RGB BMP with an identity grey palette whose exact size
# equals the header-implied size, the server's Content-Range total and the table's kB value.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pangaea_kcc_colle_gnifetti_lasm_ice_microstructure_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/lasm_bmp.py"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
TABLE_URL="https://doi.pangaea.de/10.1594/PANGAEA.864227?format=textfile"
TABLE="$DOWNLOAD_DIR/PANGAEA.864227.tab"
# Overall polling deadline for tape recalls (seconds); default 5 h 30 min.
DEADLINE_S="${KCC_LASM_DEADLINE_S:-19800}"
POLL_SLEEP_S="${KCC_LASM_POLL_SLEEP_S:-60}"

mkdir -p "$DOWNLOAD_DIR/probe" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT deadline_s=$DEADLINE_S"
START_EPOCH="$(date +%s)"

python3 -I "$TOOL" selftest

# 1. Data table (metadata, ~14 kB). The textfile endpoint intermittently answers 503; retry.
table_ok() { [[ -s "$TABLE" ]] && python3 -I "$TOOL" table --table "$TABLE" --selection "$SELECTION"; }
if ! table_ok 2>/dev/null; then
  for attempt in $(seq 1 40); do
    code="$(curl -sS -L --max-time 120 -o "$TABLE.part" -w '%{http_code}' "$TABLE_URL" || true)"
    if [[ "$code" == "200" ]]; then
      mv "$TABLE.part" "$TABLE"
      break
    fi
    echo "table attempt $attempt: HTTP $code; retrying in 15s"
    rm -f "$TABLE.part"
    sleep 15
  done
fi
table_ok || { echo "PANGAEA table missing or invalid (selection re-derivation failed)" >&2; exit 1; }

# 2. Images.
mapfile -t JOBS < <(python3 -I "$TOOL" list --selection "$SELECTION")
[[ "${#JOBS[@]}" -eq 7 ]] || { echo "expected 7 selected files, got ${#JOBS[@]}" >&2; exit 1; }

declare -A KB URLS
PENDING=()
for job in "${JOBS[@]}"; do
  IFS=$'\t' read -r name url kb <<<"$job"
  KB[$name]="$kb"; URLS[$name]="$url"
  if [[ -f "$DOWNLOAD_DIR/$name" ]] && python3 -I "$TOOL" check-file --file "$DOWNLOAD_DIR/$name" --kb "$kb" >/dev/null; then
    echo "cache_hit $name"
  else
    PENDING+=("$name")
  fi
done

# Range probe: prints "<http_code> <content-range total or 0>" and leaves the body in probe/<name>.
probe() {
  local name="$1" hdr="$DOWNLOAD_DIR/probe/$1.headers" body="$DOWNLOAD_DIR/probe/$1.prefix"
  local code total
  rm -f "$hdr" "$body"
  code="$(curl -s -L --max-time 120 -r 0-1199 -D "$hdr" -o "$body" -w '%{http_code}' "${URLS[$name]}" || true)"
  # A 503 "loading from tape" reply has no Content-Range; grep then fails, which under
  # pipefail + set -e would silently kill this subshell, so tolerate it explicitly.
  total="$( { grep -i '^content-range:' "$hdr" 2>/dev/null || true; } | tail -n 1 | tr -d '\r' | sed -n 's#.*/\([0-9][0-9]*\)$#\1#p' || true)"
  echo "${code:-000} ${total:-0}"
}

# Fetch one staged file in full; returns 0 on a validated file, 1 to retry later, exits on bad payload.
fetch_full() {
  local name="$1" expect="$2" part="$DOWNLOAD_DIR/$1.part" have=0
  [[ -f "$part" ]] && have="$(stat -c %s "$part")"
  if (( have > expect )); then
    echo "discarding oversize partial $name ($have > $expect)"; rm -f "$part"; have=0
  fi
  if (( have < expect )); then
    echo "[$(date -Is)] fetch $name resume_from=$have size=$expect"
    if ! curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 -o "$part" "${URLS[$name]}"; then
      echo "curl failed for $name (file may have gone back to tape); will retry"
      return 1
    fi
  fi
  have="$(stat -c %s "$part")"
  if (( have != expect )); then
    echo "size mismatch for $name: $have != $expect; will retry"
    (( have > expect )) && rm -f "$part"
    return 1
  fi
  if ! python3 -I "$TOOL" check-file --file "$part" --kb "${KB[$name]}"; then
    mv "$part" "$DOWNLOAD_DIR/$name.invalid"
    echo "invalid BMP payload for $name" >&2
    exit 1
  fi
  mv "$part" "$DOWNLOAD_DIR/$name"
  echo "[$(date -Is)] ok $name $(sha256sum "$DOWNLOAD_DIR/$name" | cut -d' ' -f1)"
  return 0
}

round=0
while (( ${#PENDING[@]} > 0 )); do
  round=$((round + 1))
  NEXT=()
  for name in "${PENDING[@]}"; do
    code=000; total=0
    read -r code total < <(probe "$name") || { code=000; total=0; }
    if [[ "$code" == "206" ]]; then
      if ! expect="$(python3 -I "$TOOL" check-prefix --prefix "$DOWNLOAD_DIR/probe/$name.prefix" --kb "${KB[$name]}" --total "$total")"; then
        echo "header of $name is not an accepted 8-bit grey BMP or size disagrees with table/server" >&2
        exit 1
      fi
      grep -iE '^(etag|last-modified|content-range):' "$DOWNLOAD_DIR/probe/$name.headers" | tr -d '\r' | sed "s#^#$name #" >> "$DOWNLOAD_DIR/probe/server_headers.txt" || true
      fetch_full "$name" "$expect" || NEXT+=("$name")
    else
      echo "round $round: $name HTTP $code (staging from tape)"
      NEXT+=("$name")
    fi
  done
  PENDING=("${NEXT[@]+"${NEXT[@]}"}")
  if (( ${#PENDING[@]} > 0 )); then
    elapsed=$(( $(date +%s) - START_EPOCH ))
    if (( elapsed > DEADLINE_S )); then
      echo "deadline reached after ${elapsed}s; still pending: ${PENDING[*]} (re-run resumes)" >&2
      exit 1
    fi
    echo "[$(date -Is)] round $round: ${#PENDING[@]} pending (${PENDING[*]}); elapsed ${elapsed}s; sleeping ${POLL_SLEEP_S}s"
    sleep "$POLL_SLEEP_S"
  fi
done

# 3. Inventory.
total_bytes=0
: > "$DOWNLOAD_DIR/SHA256SUMS.tmp"
for job in "${JOBS[@]}"; do
  IFS=$'\t' read -r name url kb <<<"$job"
  python3 -I "$TOOL" check-file --file "$DOWNLOAD_DIR/$name" --kb "$kb" >/dev/null
  (cd "$DOWNLOAD_DIR" && sha256sum "$name") >> "$DOWNLOAD_DIR/SHA256SUMS.tmp"
  total_bytes=$((total_bytes + $(stat -c %s "$DOWNLOAD_DIR/$name")))
done
mv "$DOWNLOAD_DIR/SHA256SUMS.tmp" "$DOWNLOAD_DIR/SHA256SUMS"
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=${#JOBS[@]} bytes=$total_bytes"
