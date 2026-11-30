#!/usr/bin/env bash
# Fetch the 2,796 pinned use=yes station-year IIWG files (1957-1990) of the
# NOAA NCEI Ionospheric Digital Database listed in sources.tsv (total
# 1,341,252,799 bytes), resumably, plus the two NCEI ISO metadata records that
# carry the rights text.
#
# Each file goes to downloads/<id>/<year>/<filename>. A file is accepted only
# when its size equals the pinned size, it parses completely as an IIWG
# station-year file (repeated station header, data headers, name/unit/code
# lines, time block, 24-cell value blocks plus 6 statistics lines per
# characteristic, ending exactly at EOF -- except the one pinned source file
# whose final month is cut off as served, see TRUNCATED_TAIL in
# scripts/iwg.py), its station code and first data
# month equal the pinned values, and (once pinned) its SHA-256 matches.
# Anything else is deleted and the run fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_idd_ionosonde_hourly_critical_frequency_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/iwg.py"
UA="openzl-public-datasets-ncei-idd/1.0"
JOBS="${JOBS:-4}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-8}"

mkdir -p "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT jobs=$JOBS"

# Rights evidence: NCEI ISO 19115 records for the Ionospheric Digital Database
# (G01257) and the worldwide hourly ionospheric characteristics (G00004).
for rec in G01257 G00004; do
  iso="$DOWNLOAD_DIR/license/ncei_iso_ionosonde_$rec.xml"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --connect-timeout 30 --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
    --output "$iso.part" \
    "https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.stp.ionosonde:$rec/xml"
  python3 - "$iso.part" "$rec" <<'EOF'
import re, sys
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read()))
needles = ["gov.noaa.ngdc.stp.ionosonde:" + sys.argv[2], "foF2",
           "Use Constraints: None", "Access Constraints: No Constraints"]
missing = [n for n in needles if n not in text]
if missing:
    sys.exit(f"FATAL: NCEI ISO record {sys.argv[2]} lacks expected rights/scope text: {missing}")
print(f"license evidence ok ({sys.argv[2]}): 'Use Constraints: None', 'Access Constraints: No Constraints'")
EOF
  mv "$iso.part" "$iso"
done

# fetch_one YEAR FILENAME URL SIZE: resumable download + IIWG validation.
# Stalls abort via --speed-limit/--speed-time (never a hard --max-time); the
# next attempt resumes the .part file with -C -.
fetch_one() {
  local year="$1" name="$2" url="$3" size="$4"
  local dir="$DOWNLOAD_DIR/$year" out part attempt=0 have rc
  out="$dir/$name"
  part="$out.part"
  mkdir -p "$dir"
  if [ -f "$out.ok" ] && [ -f "$out" ] && [ "$(stat -c %s "$out")" -eq "$size" ]; then
    return 0
  fi
  rm -f "$out.ok"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" -ne "$size" ]; then
    rm -f "$out"
  fi
  if [ ! -f "$out" ]; then
    while :; do
      have=0
      [ -f "$part" ] && have="$(stat -c %s "$part")"
      [ "$have" -eq "$size" ] && break
      if [ "$have" -gt "$size" ]; then
        rm -f "$part"
        have=0
      fi
      attempt=$((attempt + 1))
      if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
        echo "FATAL: $year/$name incomplete after $MAX_ATTEMPTS attempts ($have/$size bytes)"
        return 1
      fi
      set +e
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize "$((size + 65536))" \
        --user-agent "$UA" --output "$part" "$url"
      rc=$?
      set -e
      if [ "$rc" -ne 0 ]; then
        echo "curl exit $rc for $year/$name (attempt $attempt); retrying"
        sleep $((attempt * 5))
      fi
    done
    mv "$part" "$out"
  fi
  if ! python3 "$HELPER" validate --sources "$SOURCES" --filename "$name" --file "$out" > /dev/null; then
    echo "FATAL: $year/$name failed IIWG validation; removed so a rerun refetches"
    rm -f "$out"
    return 1
  fi
  : > "$out.ok"
}
export -f fetch_one
export DOWNLOAD_DIR SOURCES HELPER UA MAX_ATTEMPTS

expected=0
expected_bytes=0
while IFS=$'\t' read -r year name url size _lm _code _sname _scaling _first use _sha; do
  [ "$year" = "year" ] && continue
  [ "$use" = "yes" ] || continue
  printf '%s\t%s\t%s\t%s\n' "$year" "$name" "$url" "$size"
  expected=$((expected + 1))
  expected_bytes=$((expected_bytes + size))
done < "$SOURCES" > "$LOG_DIR/fetch_list.tsv"
echo "files to fetch: $expected ($expected_bytes bytes)"

set +e
tr '\t' '\n' < "$LOG_DIR/fetch_list.tsv" | xargs -n 4 -P "$JOBS" bash -c 'fetch_one "$@"' _
xrc=$?
set -e

ok=0
ok_bytes=0
while IFS=$'\t' read -r year name url size; do
  f="$DOWNLOAD_DIR/$year/$name"
  if [ -f "$f.ok" ] && [ -f "$f" ] && [ "$(stat -c %s "$f")" -eq "$size" ]; then
    ok=$((ok + 1))
    ok_bytes=$((ok_bytes + size))
  fi
done < "$LOG_DIR/fetch_list.tsv"
echo "validated files: $ok/$expected ($ok_bytes/$expected_bytes bytes)"
if [ "$xrc" -ne 0 ] || [ "$ok" -ne "$expected" ]; then
  echo "FATAL: download incomplete (xargs exit $xrc); rerun to resume"
  exit 1
fi

# Record SHA-256 of every validated file (for pinning into sources.tsv).
( cd "$DOWNLOAD_DIR" && while IFS=$'\t' read -r year name url size; do
    sha256sum "$year/$name"
  done < "$LOG_DIR/fetch_list.tsv" ) > "$LOG_DIR/sha256sums.txt"
echo "sha256 list: $LOG_DIR/sha256sums.txt ($(wc -l < "$LOG_DIR/sha256sums.txt") files)"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$ok"
