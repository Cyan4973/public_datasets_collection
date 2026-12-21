#!/usr/bin/env bash
# Fetch the NOAA GFS 0.25-degree 'HINDEX:surface:24 hour fcst' GRIB2 messages (00z cycle,
# f024, every 10th day from 2021-04-01 to 2025-12-31, 174 days) from the public NODD bucket
# s3://noaa-gfs-bdp-pds by HTTP range GET, using the byte ranges pinned in scripts/plan.tsv.
# For every day the .idx (~41 KB) is fetched too and must still give the pinned offset and
# length for the single HINDEX line (matched by parameter name, never by message number).
# The full pgrb2 files (~500 MB each) are never fetched.
# Each message must have the pinned size, start with 'GRIB', end with '7777', match the
# pinned sha256 (where pinned), and fully decode with the pinned layout (discipline 2,
# centre 7, grid 3.0 1440x721 0.25 deg, product 4.0 cat 4 / param 2, generating process 96,
# 24 h forecast, DRS 5.3 with R=2 E=0 D=0, order-2 differencing, explicit bitmap whose
# popcount equals the section-5 point count, classes 2..6).
# Requests are paced (sleep 1 s) and retried because S3 answers bursts with SlowDown.
# Plan rows marked 'missing' are skipped, never substituted with another day or cycle.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_gfs_pgrb2_0p25_haines_index_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/gfs_hindex_grib2.py"
BASE="https://noaa-gfs-bdp-pds.s3.amazonaws.com"
UA="openzl-public-datasets-gfs-download/1.0"
EXPECTED_DAYS=174

mkdir -p "$DL/grib" "$DL/idx" "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

file_url() { echo "$BASE/gfs.$1/00/atmos/gfs.t00z.pgrb2.0p25.f024"; }

# Liveness: one-byte range GET of the first day's pgrb2 file.
first_day="$(awk -F'\t' 'NR>1 && $2!="missing"{print $1; exit}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$(file_url "$first_day")" \
  || { echo "bucket not reachable for $first_day" >&2; exit 1; }

valid_msg() {  # file length sha  -> 0 if size/magic/sha OK
  local f="$1" len="$2" sha="$3"
  [[ -f "$f" ]] || return 1
  [[ "$(stat -c %s "$f")" == "$len" ]] || return 1
  [[ "$(head -c 4 "$f")" == "GRIB" ]] || return 1
  [[ "$(tail -c 4 "$f")" == "7777" ]] || return 1
  if [[ "$sha" != "-" ]]; then
    [[ "$(sha256sum "$f" | awk '{print $1}')" == "$sha" ]] || return 1
  fi
  return 0
}

MANIFEST_TMP="$DL/messages.tsv.tmp"
printf 'date\toffset\tlength\tsha256\turl\n' > "$MANIFEST_TMP"
n=0
n_missing=0
failed=0
while IFS=$'\t' read -r day off len sha; do
  [[ "$day" == "date" || -z "$day" || "$day" == \#* ]] && continue
  if [[ "$off" == "missing" ]]; then
    echo "skip $day (missing upstream when pinned; dropped, not substituted)"
    n_missing=$((n_missing + 1)); continue
  fi
  n=$((n + 1))
  url="$(file_url "$day")"
  idx="$DL/idx/$day.idx"
  out="$DL/grib/$day.grib2"

  # 1) .idx must still point at the pinned byte range of the HINDEX message.
  if ! { [[ -s "$idx" ]] && python3 -I "$PARSER" pick-idx "$idx" "$day" > /dev/null 2>&1; }; then
    sleep 1
    if ! curl -fsS --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 --user-agent "$UA" \
        -o "$idx.part" "$url.idx"; then
      echo "FAILED idx $day"; rm -f "$idx.part"; failed=$((failed + 1)); continue
    fi
    mv "$idx.part" "$idx"
  fi
  if ! got="$(python3 -I "$PARSER" pick-idx "$idx" "$day")"; then
    echo "FAILED idx parse $day"; rm -f "$idx"; failed=$((failed + 1)); continue
  fi
  if [[ "$got" != "$off $len" ]]; then
    echo "idx for $day gives '$got', pinned '$off $len' (upstream file changed)" >&2; exit 1
  fi

  # 2) Range GET of exactly the HINDEX message.
  if valid_msg "$out" "$len" "$sha"; then
    echo "cache_hit $day"
  else
    rm -f "$out"
    ok=0
    for attempt in 1 2 3; do
      rm -f "$out.part"
      sleep 1
      if curl -fsS --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" -r "$off-$((off + len - 1))" -o "$out.part" "$url"; then
        if valid_msg "$out.part" "$len" "$sha"; then
          mv "$out.part" "$out"; ok=1; break
        fi
        echo "  invalid payload attempt=$attempt day=$day size=$(stat -c %s "$out.part") head=$(head -c 8 "$out.part" | tr -c '[:print:]' '.')"
      else
        echo "  curl failed attempt=$attempt day=$day"
      fi
      sleep $((attempt * 5))
    done
    rm -f "$out.part"
    if [[ $ok -ne 1 ]]; then echo "FAILED $day"; failed=$((failed + 1)); continue; fi
  fi

  # 3) Semantic validation: full decode with the pinned layout asserted.
  if ! python3 -I "$PARSER" check "$out" "$day" > "$DL/check/$day.json"; then
    echo "semantic check failed for $day (GFS packing/layout changed?)" >&2
    rm -f "$out" "$DL/check/$day.json"; exit 1
  fi
  got_sha="$(sha256sum "$out" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$day" "$off" "$len" "$got_sha" "$url" >> "$MANIFEST_TMP"
  echo "ok $day $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("nbits=%d groups=%d on=%d classes=%d..%d sentinel=%.4f" % (d["nbits"],d["ngroups"],d["bitmap_on"],d["class_min"],d["class_max"],d["sentinel_fraction"]))' "$DL/check/$day.json") sha256=$got_sha"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed day(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $((n + n_missing)) -eq $EXPECTED_DAYS ]] || { echo "plan has $((n + n_missing)) grid days, expected $EXPECTED_DAYS" >&2; exit 1; }
mv "$MANIFEST_TMP" "$DL/messages.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID messages=$n missing=$n_missing bytes_on_disk=$total_bytes"
