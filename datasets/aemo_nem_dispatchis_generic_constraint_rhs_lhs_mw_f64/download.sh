#!/usr/bin/env bash
# Download the pinned inputs of aemo_nem_dispatchis_generic_constraint_rhs_lhs_mw_f64:
# 100 daily AEMO PUBLIC_DISPATCHIS_<YYYYMMDD>.zip archives (every 3rd day,
# 2026-03-01 .. 2026-12-23; 578,156,413 bytes) from nemweb
# Reports/ARCHIVE/DispatchIS_Reports, at the sizes pinned in scripts/days.tsv
# (directory listing of 2026-12-24).
#
# The ARCHIVE directory rolls (about 375 days kept). A missing day (HTTP 404)
# or a size different from the pin is fatal: no other day is substituted.
# Every archive is fully decoded and semantically validated (scripts/
# validate_day.py) before it is kept. Resumable: partial files continue with
# curl -C -.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="aemo_nem_dispatchis_generic_constraint_rhs_lhs_mw_f64"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-aemo-dispatchis/1.0"
BASE="https://nemweb.com.au/Reports/ARCHIVE/DispatchIS_Reports"
DAYS="$RECIPE_DIR/scripts/days.tsv"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first pinned day.
first_day="$(awk -F'\t' '!/^#/ && NF {print $1; exit}' "$DAYS")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/PUBLIC_DISPATCHIS_${first_day}.zip"
echo "liveness ok $first_day"

n=0
total=0
failed=()
while IFS=$'\t' read -r day size; do
  case "$day" in ''|'#'*) continue ;; esac
  name="PUBLIC_DISPATCHIS_${day}.zip"
  dest="$DOWNLOAD_DIR/$name"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $day"
  else
    rm -f "$dest"
    # A previously rejected file of the pinned size is re-validated, not re-fetched.
    if [ -f "$dest.invalid" ] && [ "$(stat -c %s "$dest.invalid")" = "$size" ]; then
      mv "$dest.invalid" "$dest.part"
      echo "revalidate $day (previously rejected copy at pinned size)"
    else
      rm -f "$dest.invalid"
    fi
    have=0; [ -f "$dest.part" ] && have="$(stat -c %s "$dest.part")"
    if [ "$have" -gt "$size" ]; then rm -f "$dest.part"; have=0; fi
    if [ "$have" != "$size" ]; then
      echo "fetch $day pinned_bytes=$size have=$have"
      code=0
      curl --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$dest.part" "$BASE/$name" || code=$?
      if [ "$code" != "0" ]; then
        echo "ERROR: curl exit $code for $name (404 = day rolled out of the archive; no substitution)" >&2
        failed+=("$day:curl$code")
        continue
      fi
    fi
    got="$(stat -c %s "$dest.part")"
    if [ "$got" != "$size" ]; then
      echo "ERROR: $name has $got bytes, pinned $size (republished or truncated)" >&2
      mv "$dest.part" "$dest.invalid"
      failed+=("$day:size")
      continue
    fi
    if python3 -I "$RECIPE_DIR/scripts/validate_day.py" "$dest.part" "$day"; then
      mv "$dest.part" "$dest"
    else
      echo "ERROR: $name failed semantic validation (kept as .invalid)" >&2
      mv "$dest.part" "$dest.invalid"
      failed+=("$day:invalid")
      continue
    fi
  fi
  n=$((n + 1))
  total=$((total + size))
done < "$DAYS"

if [ "${#failed[@]}" -gt 0 ]; then
  echo "FATAL: ${#failed[@]} day(s) failed: ${failed[*]}" >&2
  exit 1
fi
( cd "$DOWNLOAD_DIR" && sha256sum PUBLIC_DISPATCHIS_*.zip > SHA256SUMS )
echo "days=$n bytes=$total sha256s=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
