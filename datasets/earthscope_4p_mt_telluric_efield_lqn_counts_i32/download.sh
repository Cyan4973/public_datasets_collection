#!/usr/bin/env bash
# Fetch the fdsnws station listing for 4P LQN and the 52 pinned LQN channel
# epochs (miniSEED, Steim2) from NSF EarthScope fdsnws-dataselect, in 4-day
# request windows.
set -euo pipefail

DATASET_ID="earthscope_4p_mt_telluric_efield_lqn_counts_i32"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
STATION_DIR="$DL_DIR/station"
MSEED_DIR="$DL_DIR/mseed"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
TOOL="$RECIPE_DIR/scripts/mt_mseed.py"
BASE="https://service.earthscope.org/fdsnws"
EXPECTED_EPOCHS=52

mkdir -p "$STATION_DIR" "$MSEED_DIR" "$LOG_DIR"
: > "$LOG_DIR/inspect.latest.jsonl"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

# Stall guard instead of a hard --max-time: abort only when the transfer runs
# below 1 KB/s for 5 minutes (dataselect may assemble a multi-week request
# before streaming), with retries on any error.
CURL=(curl -L --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 300 -sS)

# 1. station metadata (dipole length / scale / epoch boundaries)
out="$STATION_DIR/station_4P_LQN.txt"
if [[ -s "$out" ]]; then
  echo "cached $(basename "$out")"
else
  "${CURL[@]}" -f -o "$out.part" "$BASE/station/1/query?net=4P&cha=LQN&level=channel&format=text&nodata=404"
  head -1 "$out.part" | grep -q '^#Network | Station' || { echo "bad station listing" >&2; rm -f "$out.part"; exit 1; }
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$(stat -c %s "$out")"
fi
python3 -I "$TOOL" check-station --station-dir "$STATION_DIR" --selection "$SELECTION"

# 2. dataselect in CHUNK_DAYS (4-day) windows per pinned epoch. HTTP 200
#    chunks must be whole 4096-byte Steim2 records of the exact stream;
#    HTTP 204/404 chunks are archive gaps and are recorded as chunkNN.nodata.
#    Completed chunks are kept, so a re-run resumes where it stopped.
CHUNK_LIST="$LOG_DIR/chunks.tsv"
python3 -I "$TOOL" chunks --selection "$SELECTION" > "$CHUNK_LIST"
echo "request windows: $(wc -l < "$CHUNK_LIST")"
fetched=0
while IFS=$'\t' read -r edir k a b sta cha; do
  dir="$MSEED_DIR/$edir"
  mkdir -p "$dir"
  m="$dir/chunk$k.mseed"
  z="$dir/chunk$k.nodata"
  [[ -s "$m" || -f "$z" ]] && continue
  rm -f "$m.part"
  url="$BASE/dataselect/1/query?net=4P&sta=${sta}&loc=--&cha=${cha}&start=${a}&end=${b}&nodata=404"
  code="$("${CURL[@]}" -o "$m.part" -w '%{http_code}' "$url")"
  case "$code" in
    200)
      if ! python3 -I "$TOOL" inspect-chunk --mseed "$m.part" --station "$sta" --channel "$cha" > /dev/null; then
        echo "rejecting invalid payload for $edir chunk $k ($a .. $b)" >&2
        rm -f "$m.part"
        exit 1
      fi
      mv "$m.part" "$m"
      ;;
    204|404)
      rm -f "$m.part"
      : > "$z"
      echo "no data (HTTP $code): $edir chunk $k $a .. $b"
      ;;
    *)
      echo "HTTP $code for $edir chunk $k ($a .. $b); body head:" >&2
      head -c 400 "$m.part" >&2 || true
      rm -f "$m.part"
      exit 1
      ;;
  esac
  fetched=$((fetched + 1))
done < "$CHUNK_LIST"
echo "chunks fetched this run: $fetched"

# 3. whole-epoch validation: chunk completeness, decode of every record
#    (X0/Xn check), duplicate removal across chunk boundaries, coverage of at
#    least half the epoch, and the pinned value count / sha256 when present.
n=0
total=0
while IFS=$'\t' read -r sta cha start end _lat _lon _nominal _expected _sha; do
  [[ "$sta" == "station" || -z "$sta" || "$sta" == \#* ]] && continue
  n=$((n + 1))
  edir="4P.${sta}..${cha}.$(echo "${start%%.*}" | tr -d ':-')"
  if ! python3 -I "$TOOL" inspect --selection "$SELECTION" --epoch-dir "$MSEED_DIR/$edir" | tee -a "$LOG_DIR/inspect.latest.jsonl"; then
    echo "epoch $edir failed validation; removing it so a re-run refetches it" >&2
    rm -rf "${MSEED_DIR:?}/$edir"
    exit 1
  fi
  total=$((total + $(cat "$MSEED_DIR/$edir"/chunk*.mseed | wc -c)))
done < "$SELECTION"

[[ "$n" -eq "$EXPECTED_EPOCHS" ]] || { echo "expected $EXPECTED_EPOCHS pinned epochs, found $n" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID epochs=$n mseed_bytes=$total"
