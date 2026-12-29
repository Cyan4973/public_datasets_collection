#!/usr/bin/env bash
# Fetch, for each of the 52 first_public months listed in months.tsv
# (first month of every quarter, 2014-01 .. 2026-10), the ENA Portal API
# read_run table restricted to instrument_platform="ILLUMINA", projected to
# the single field base_count (the API adds run_accession).
#
# Per month: the count endpoint is fetched and stored first, then the search
# endpoint (limit=0, format=tsv). The TSV must have the exact header
# "run_accession<TAB>base_count", well-formed rows, unique accessions and
# exactly as many rows as the count response. On a mismatch (late-public or
# suppressed runs between the two calls) or a transport failure the month is
# retried once; if it still fails it is fetched as two half-months, each with
# its own count check, and concatenated. If that fails too the script stops.
#
# The ENA tables drift: a re-download can differ from the pinned counts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ena_portal_illumina_read_run_base_count_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
CHECK="$RECIPE_DIR/scripts/check_tsv.py"
API="https://www.ebi.ac.uk/ena/portal/api"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

query_for() { # first_day last_day
  printf 'instrument_platform="ILLUMINA" AND first_public>=%s AND first_public<=%s' "$1" "$2"
}

fetch_count() { # first_day last_day out_file -> prints count
  local q; q="$(query_for "$1" "$2")"
  curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 -G "$API/count" \
    --data-urlencode "result=read_run" --data-urlencode "query=$q" -o "$3.part" || return 1
  mv "$3.part" "$3" || return 1
  python3 -I "$CHECK" count "$3"
}

fetch_search() { # first_day last_day out_file
  local q; q="$(query_for "$1" "$2")"
  rm -f "$3.part"
  # Dynamic API response: no -C resume; stall detection instead of --max-time.
  curl -fsSL --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 -G "$API/search" \
    --data-urlencode "result=read_run" --data-urlencode "query=$q" \
    --data-urlencode "fields=base_count" --data-urlencode "limit=0" \
    --data-urlencode "format=tsv" -o "$3.part"
}

# try_range first_day last_day tsv count_file -> 0 when tsv validated
try_range() {
  local first="$1" last="$2" tsv="$3" cfile="$4" count result attempt
  for attempt in 1 2; do
    if ! count="$(fetch_count "$first" "$last" "$cfile")"; then
      echo "  [$first..$last] attempt $attempt: count request failed"; continue
    fi
    if ! fetch_search "$first" "$last" "$tsv"; then
      echo "  [$first..$last] attempt $attempt: search request failed"; continue
    fi
    if result="$(python3 -I "$CHECK" tsv "$tsv.part" "$count")"; then
      mv "$tsv.part" "$tsv"
      echo "  [$first..$last] attempt $attempt: ok count=$count rows/sha256=$result"
      return 0
    fi
    echo "  [$first..$last] attempt $attempt: validation failed (count=$count)"
  done
  rm -f "$tsv.part"
  return 1
}

INVENTORY="$DOWNLOAD_DIR/download_inventory.tsv"
printf 'month\tfetch_mode\tcount_response\trows\tprobe_count\tsha256_raw_tsv\tbytes\n' > "$INVENTORY.part"
total_rows=0
total_bytes=0
n_months=0
while IFS=$'\t' read -r month first last probe_count probe_zero; do
  [[ "$month" == "month" ]] && continue
  n_months=$((n_months + 1))
  tsv="$DOWNLOAD_DIR/read_run_illumina_base_count_${month}.tsv"
  cfile="$DOWNLOAD_DIR/count_${month}.txt"
  mode_file="$DOWNLOAD_DIR/fetch_mode_${month}.txt"
  echo "[$n_months] month=$month range=$first..$last probe_count=$probe_count"

  if [[ -s "$tsv" && -s "$cfile" && -s "$mode_file" ]] \
     && python3 -I "$CHECK" tsv "$tsv" "$(python3 -I "$CHECK" count "$cfile")" >/dev/null 2>&1; then
    echo "  cache hit"
  elif try_range "$first" "$last" "$tsv" "$cfile"; then
    echo full > "$mode_file"
    # Leftovers of an earlier failed half-month attempt are not declared payload.
    rm -f "$DOWNLOAD_DIR/half_${month}_a.tsv" "$DOWNLOAD_DIR/half_${month}_b.tsv" \
      "$DOWNLOAD_DIR/count_${month}_a.txt" "$DOWNLOAD_DIR/count_${month}_b.txt"
  else
    echo "  full-month fetch failed twice; splitting into half-months"
    mid="${month}-15"; mid2="${month}-16"
    h1="$DOWNLOAD_DIR/half_${month}_a.tsv"; h2="$DOWNLOAD_DIR/half_${month}_b.tsv"
    c1="$DOWNLOAD_DIR/count_${month}_a.txt"; c2="$DOWNLOAD_DIR/count_${month}_b.txt"
    if ! try_range "$first" "$mid" "$h1" "$c1" || ! try_range "$mid2" "$last" "$h2" "$c2"; then
      echo "FATAL: month $month could not be fetched consistently (drift or API failure)"
      exit 1
    fi
    n1="$(python3 -I "$CHECK" count "$c1")"; n2="$(python3 -I "$CHECK" count "$c2")"
    printf 'count\n%s\n' "$((n1 + n2))" > "$cfile"
    python3 -I "$CHECK" concat "$tsv.part" "$h1" "$h2"
    python3 -I "$CHECK" tsv "$tsv.part" "$((n1 + n2))" >/dev/null
    mv "$tsv.part" "$tsv"
    rm -f "$h1" "$h2"
    echo halves > "$mode_file"
  fi

  count="$(python3 -I "$CHECK" count "$cfile")"
  result="$(python3 -I "$CHECK" tsv "$tsv" "$count")"
  rows="${result%% *}"; sha="${result##* }"
  # Sanity bound against the authoring probe (2026-12-25): drift is expected,
  # a change by more than 2x means the query semantics changed.
  if (( rows * 2 < probe_count || rows > probe_count * 2 )); then
    echo "FATAL: month $month rows=$rows far from probe_count=$probe_count"
    exit 1
  fi
  if (( rows != probe_count )); then
    echo "  note: drift vs probe_count: rows=$rows probe_count=$probe_count"
  fi
  bytes="$(stat -c %s "$tsv")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$(cat "$mode_file")" "$count" "$rows" \
    "$probe_count" "$sha" "$bytes" >> "$INVENTORY.part"
  total_rows=$((total_rows + rows))
  total_bytes=$((total_bytes + bytes))
done < "$RECIPE_DIR/months.tsv"

if (( n_months != 52 )); then
  echo "FATAL: months.tsv lists $n_months months, expected 52"
  exit 1
fi
mv "$INVENTORY.part" "$INVENTORY"
echo "[$(date -Is)] download done dataset=$DATASET_ID months=$n_months rows=$total_rows bytes=$total_bytes"
