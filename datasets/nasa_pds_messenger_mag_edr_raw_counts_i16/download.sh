#!/usr/bin/env bash
# Download 24 full-rate (20 samples/s) MESSENGER MAG EDR daily science tables
# (PDS PPI, MESS-E_V_H_SW-MAG-2-EDR-RAWDATA-V1.0, Mercury orbit
# 2011-04-04 .. 2015-04-29) plus their PDS3 labels and the volume documents.
#
# candidates.tsv (resolved by discover.sh on 2026-12-15) lists 24 evenly spaced
# slots, each with 7 ranked candidate days (rank 0 = the evenly spaced day, then
# the following eligible days; the last slot uses the preceding days). Every
# candidate is pinned with product id, ROWS, exact size (= ROWS x 43,
# FIXED_LENGTH records) and the full-file MD5 from the volume CHECKSUMS.TXT.
#
# Per slot, the first candidate that passes all checks is kept:
#   * label ROWS / PRODUCT_ID equal the pins; table size and MD5 equal the pins
#     (any mismatch here is FATAL: integrity problem, not a content choice);
#   * scripts/mag_tab.py parses every record: all rows ACTUAL_RANGE = 0,
#     samples fit int16, TIME_TAG strictly increasing, median step 0.05 s and
#     >= 99.5 % of steps exactly 0.05 s. A table failing this (e.g. a range-1
#     segment, a commanded rate change) is deleted, recorded in rejected.tsv and
#     the next candidate of the slot is tried. Rows are never dropped.
# Result: $DL_DIR/selected.tsv (slot + pins of the kept day), read by build/verify.
# At least MIN_SLOTS slots must be filled.
#
# Big files: curl -C - resume into .part, stall-based --speed-limit/--speed-time,
# no --max-time. Re-runs resume partial files, skip verified ones and do not
# re-download candidates already recorded in rejected.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_messenger_mag_edr_raw_counts_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR/tab" "$DL_DIR/lbl" "$DL_DIR/doc"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE="https://pds-ppi.igpp.ucla.edu/data/MESS-E_V_H_SW-MAG-2-EDR-RAWDATA-V1.0"
CANDS_TSV="$RECIPE_DIR/candidates.tsv"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
N_SLOTS=24
MIN_SLOTS=20
REJECTED="$DL_DIR/rejected.tsv"
SELECTED="$DL_DIR/selected.tsv"
touch "$REJECTED"

n_slots="$(tail -n +2 "$CANDS_TSV" | cut -f1 | sort -u | grep -c .)"
[ "$n_slots" -eq "$N_SLOTS" ] || { echo "FATAL: candidates.tsv has $n_slots slots, expected $N_SLOTS"; exit 1; }

# Small volume documents (rights/provenance context, errata, calibration notes).
for doc in AAREADME.TXT ERRATA.TXT VOLDESC.CAT; do
  out="$DL_DIR/doc/$doc"
  if [ ! -s "$out" ]; then
    curl -fsSL --retry 10 --retry-delay 5 --max-time 300 -A "$UA" -o "$out.part" "$BASE/$doc"
    mv "$out.part" "$out"
  fi
done
grep -q 'MESS-E/V/H/SW-MAG-2-EDR-RAWDATA-V1.0' "$DL_DIR/doc/VOLDESC.CAT" || { echo "FATAL: VOLDESC.CAT unexpected content"; exit 1; }

# fetch_validate pid rows size md5 url_tab url_lbl -> 0 kept, 2 semantically rejected
fetch_validate() {
  local pid="$1" rows="$2" size="$3" md5="$4" url_tab="$5" url_lbl="$6"
  local lbl="$DL_DIR/lbl/$pid.LBL" tab="$DL_DIR/tab/$pid.TAB"
  if [ ! -s "$lbl" ]; then
    curl -fsSL --retry 10 --retry-delay 5 --max-time 300 -A "$UA" -o "$lbl.part" "$url_lbl" \
      || { echo "FATAL: label download failed $pid url=$url_lbl"; exit 1; }
    mv "$lbl.part" "$lbl" || exit 1
  fi
  local lrows lpid
  lrows="$(tr -d '\r' < "$lbl" | awk -F= '$1 ~ /^ROWS *$/ {gsub(/ /,"",$2); print $2}')"
  lpid="$(tr -d '\r' < "$lbl" | awk -F= '$1 ~ /^PRODUCT_ID *$/ {gsub(/[ "]/,"",$2); print $2}')"
  if [ "$lrows" != "$rows" ] || [ "$lpid" != "${pid%_V*}" ]; then
    echo "FATAL: $pid label ROWS=$lrows PRODUCT_ID=$lpid differ from pins rows=$rows"; exit 1
  fi
  if [ -s "$tab" ] && [ "$(stat -c %s "$tab")" = "$size" ] \
     && [ "$(md5sum "$tab" | cut -d' ' -f1)" = "$md5" ]; then
    echo "cache_hit $pid"
    return 0
  fi
  local attempt=0 have
  while :; do
    attempt=$((attempt + 1))
    have=0; [ -f "$tab.part" ] && have="$(stat -c %s "$tab.part")"
    if [ "$have" -gt "$size" ]; then rm -f "$tab.part"; have=0; fi
    if [ "$have" = "$size" ] || curl --globoff -fL -sS -C - --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 --max-filesize "$((size + 1000000))" \
         -A "$UA" -o "$tab.part" "$url_tab"; then
      break
    fi
    [ "$attempt" -ge 5 ] && { echo "FATAL: download failed $pid url=$url_tab"; exit 1; }
    echo "retry $pid attempt=$attempt"
    sleep 30
  done
  local got sum msg
  got="$(stat -c %s "$tab.part")"
  [ "$got" = "$size" ] || { echo "FATAL: $pid size $got != pinned $size"; rm -f "$tab.part"; exit 1; }
  sum="$(md5sum "$tab.part" | cut -d' ' -f1)"
  [ "$sum" = "$md5" ] || { echo "FATAL: $pid md5 $sum != pinned $md5 (CHECKSUMS.TXT)"; rm -f "$tab.part"; exit 1; }
  if msg="$(python3 -I -B "$RECIPE_DIR/scripts/mag_tab.py" validate "$tab.part" "$rows")"; then
    echo "$msg"
    mv "$tab.part" "$tab" || exit 1
    return 0
  fi
  echo "$msg"
  case "$msg" in
    INVALID*) ;;
    *) echo "FATAL: $pid validator crashed"; exit 1 ;;
  esac
  printf '%s\t%s\t%s\n' "$pid" "$md5" "${msg#INVALID *: }" >> "$REJECTED"
  rm -f "$tab.part"
  echo "rejected $pid (semantic validation); trying next candidate of the slot"
  return 2
}

printf 'slot\trank\tproduct_id\tdate\trows\tsize_bytes\tmd5\turl_tab\turl_lbl\n' > "$SELECTED.part"
ok=0
for slot in $(seq 0 $((N_SLOTS - 1))); do
  kept=""
  while IFS=$'\t' read -r s rank pid date rows size md5 url_tab url_lbl; do
    if awk -F'\t' -v p="$pid" -v m="$md5" '$1 == p && $2 == m {f = 1} END {exit !f}' "$REJECTED"; then
      echo "skip $pid (slot $slot rank $rank): previously rejected: $(awk -F'\t' -v p="$pid" '$1 == p {print $3; exit}' "$REJECTED")"
      continue
    fi
    rc=0
    fetch_validate "$pid" "$rows" "$size" "$md5" "$url_tab" "$url_lbl" < /dev/null || rc=$?
    if [ "$rc" -eq 0 ]; then
      kept="$s	$rank	$pid	$date	$rows	$size	$md5	$url_tab	$url_lbl"
      echo "kept slot=$slot rank=$rank $pid date=$date rows=$rows bytes=$size md5=$md5"
      break
    fi
  done < <(awk -F'\t' -v s="$slot" 'NR > 1 && $1 == s' "$CANDS_TSV" | sort -t$'\t' -k2,2n)
  if [ -n "$kept" ]; then
    printf '%s\n' "$kept" >> "$SELECTED.part"
    ok=$((ok + 1))
  else
    echo "WARNING: slot $slot exhausted (all candidates rejected); slot left empty"
  fi
done

# Tables of this dataset that are not selected (e.g. from an older pin set) are removed.
for f in "$DL_DIR"/tab/*.TAB; do
  [ -e "$f" ] || continue
  b="$(basename "$f" .TAB)"
  cut -f3 "$SELECTED.part" | grep -qx "$b" || { echo "remove unselected $b"; rm -f "$f"; }
done
mv "$SELECTED.part" "$SELECTED"
echo "selected $ok/$N_SLOTS slots; rejected candidates: $(grep -c . "$REJECTED" || true)"
[ "$ok" -ge "$MIN_SLOTS" ] || { echo "FATAL: only $ok/$N_SLOTS slots filled (< $MIN_SLOTS)"; exit 1; }
( cd "$DL_DIR" && md5sum tab/*.TAB lbl/*.LBL > MD5SUMS.local )
echo "[$(date -Is)] download done dataset=$DATASET_ID tables=$ok bytes=$(du -sb "$DL_DIR" | cut -f1)"
