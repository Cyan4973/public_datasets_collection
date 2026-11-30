#!/usr/bin/env bash
# Fetch the 48 GMN monthly trajectory-summary tables 2019-01..2022-12 and the
# CC BY 4.0 data page. Monthly files 2019-10..2022-12 are regenerated upstream
# (last regeneration seen 2026-10-30), so byte checksums are recorded as
# informational provenance, while acceptance relies on structural validation:
# pinned 86-column header schema, 86 fields on every row, row-count floor,
# UTC month consistency, finite in-range kept columns, and a size band around
# the probe-time Content-Length.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="gmn_meteor_trajectory_orbit_summary_f64"
BASE_URL="${GMN_MONTHLY_BASE:-https://globalmeteornetwork.org/data/traj_summary_data/monthly}"
LICENSE_URL="https://globalmeteornetwork.org/data/"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
PARSER="$RECIPE_DIR/scripts/gmn_traj.py"
UA="openzl-public-datasets-gmn-traj/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# License page: small, must still carry the CC BY 4.0 grant.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 2000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/gmn_data_page.html.part" "$LICENSE_URL"
mv "$DOWNLOAD_DIR/gmn_data_page.html.part" "$DOWNLOAD_DIR/gmn_data_page.html"
python3 -I - "$DOWNLOAD_DIR/gmn_data_page.html" <<'PY'
import re, sys
text = re.sub(r"\s+", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read())
need = [
    r"high-level Global Meteor Network data products \(radiants, orbits, magnitudes and masses\) are public",
    r"released under the <a href=\"https://creativecommons\.org/licenses/by/4\.0/\">CC BY 4\.0 license</a>",
]
for pattern in need:
    if not re.search(pattern, text):
        raise SystemExit(f"license page no longer matches expected CC BY 4.0 statement: {pattern}")
print("license_ok=CC-BY-4.0")
PY

fetch_month() {
  local month="$1" file="$2" probe_len="$3"
  local out="$DOWNLOAD_DIR/$file"
  local lo=$(( probe_len * 7 / 10 )) hi=$(( probe_len * 3 / 2 ))
  local attempt
  for attempt in 1 2; do
    if [ ! -s "$out" ]; then
      echo "fetch month=$month url=$BASE_URL/$file attempt=$attempt"
      curl --fail --location --silent --show-error --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" "$BASE_URL/$file"
      mv "$out.part" "$out"
    fi
    local size
    size="$(wc -c < "$out" | tr -d ' ')"
    if [ "$size" -lt "$lo" ] || [ "$size" -gt "$hi" ]; then
      echo "WARN: $file size $size outside [$lo, $hi] (probe $probe_len); refetching"
      rm -f "$out" "$out.part"
      continue
    fi
    if python3 -I "$PARSER" validate --file "$out" --month "$month"; then
      return 0
    fi
    echo "WARN: $file failed structural validation (possibly spliced across an upstream regeneration); refetching"
    rm -f "$out" "$out.part"
  done
  echo "FATAL: $file could not be fetched as a valid trajectory summary" >&2
  exit 1
}

total=0
checksums="$DOWNLOAD_DIR/fetched_checksums.tsv"
printf 'file\tbytes\tsha256\tgenerated\n' > "$checksums.tmp"
while IFS=$'\t' read -r -u 3 month file probe_len _lm; do
  [ "$month" = "month" ] && continue
  fetch_month "$month" "$file" "$probe_len"
  bytes="$(wc -c < "$DOWNLOAD_DIR/$file" | tr -d ' ')"
  sha="$(sha256sum "$DOWNLOAD_DIR/$file" | cut -d' ' -f1)"
  gen="$(head -n 1 "$DOWNLOAD_DIR/$file" | tr -d '\r' | sed 's/^# *//')"
  printf '%s\t%s\t%s\t%s\n' "$file" "$bytes" "$sha" "$gen" >> "$checksums.tmp"
  total=$(( total + bytes ))
done 3< "$RESOURCES"
mv "$checksums.tmp" "$checksums"

n_files="$(tail -n +2 "$checksums" | wc -l | tr -d ' ')"
if [ "$n_files" != "48" ]; then
  echo "FATAL: expected 48 monthly files, got $n_files" >&2
  exit 1
fi
echo "informational checksums written to $checksums"
echo "download_ok files=$n_files total_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
