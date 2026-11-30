#!/usr/bin/env bash
# Download the 364 pinned ILRS full-rate CRD (v1) daily files for LAGEOS-1,
# 2021 (all but 20210912), from the EDC (DGFI-TUM) fr_crd archive.  Anonymous HTTPS only.
# (EDC fr_crd is EDC's only full-rate archive for 2021; fr_crd_v2 starts in
# August 2022.)  Files in downloads/<id>/files/ that are not pinned in
# sources.tsv (e.g. from an earlier pinned year) are deleted by the plan step.
#
# EDC ignores HTTP Range requests (it answers 200 with the whole file), so
# partial files cannot be resumed: every pass deletes stale .part files and
# refetches whole files, bounded by --speed-limit/--speed-time (stall-based,
# no hard --max-time).  Completed files are accepted only when their size
# equals the size pinned from the EDC listing (sources.tsv) and they carry
# the gzip magic; finally every file is fully decoded and checked: gzip CRC,
# leading H1 CRD header, H3 target lageos1 7603901 1155 8820 (compared
# numerically; some stations zero-pad) in every pass, H4 full-rate
# data type 0 and two-way range type 2, H9 trailer, and every record-10 time
# of flight finite and inside [0.035, 0.070] s.  Re-runs skip valid files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ilrs_edc_lageos1_fullrate_slr_time_of_flight_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
YEAR=2021  # must agree with YEAR in scripts/crd.py and scripts/verify_samples.py
LISTING_URL="https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/$YEAR/"
CITE_URL="https://ilrs.gsfc.nasa.gov/about/cite.html"
MAX_PASSES=8
UA="openzl-public-datasets-ilrs-lageos1-fr/1.0"
PY="$RECIPE_DIR/scripts/crd.py"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. License/citation statement (kept as evidence; small page).
cite="$DOWNLOAD_DIR/ilrs_cite.html"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 --max-filesize 2000000 \
  --user-agent "$UA" --output "$cite.part" "$CITE_URL"
mv "$cite.part" "$cite"
python3 - "$cite" <<'PY'
import html, re, sys
text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8", errors="replace").read())))
if "data and products are not copyrighted" not in text or "Pearlman" not in text:
    raise SystemExit("FATAL: ILRS citation page no longer states that data are not copyrighted")
print("license_check=ok ILRS: 'The data and products are not copyrighted' (citation requested: Pearlman et al. 2019)")
PY

# 2. Live listing: every pinned daily file must still exist with its pinned size.
listing="$DOWNLOAD_DIR/listing_$YEAR.html"
find "$DOWNLOAD_DIR" -maxdepth 1 -name 'listing_*.html' ! -name "listing_$YEAR.html" -delete
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 --max-filesize 20000000 \
  --user-agent "$UA" --output "$listing.part" "$LISTING_URL"
mv "$listing.part" "$listing"
python3 "$PY" listing-check --sources "$SOURCES" --listing "$listing"

# 3. Whole-file fetch passes (no Range support upstream).
config="$DOWNLOAD_DIR/curl_files.cfg"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --sources "$SOURCES" --downloads "$DOWNLOAD_DIR" --config "$config"
  pending="$(grep -c '^url = ' "$config" || true)"
  if [ "$pending" = "0" ]; then
    echo "files complete after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize 50000000 \
    --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$config" || echo "curl reported failures on pass=$pass; revalidating"
  python3 "$PY" accept --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"
done
python3 "$PY" plan --sources "$SOURCES" --downloads "$DOWNLOAD_DIR" --config "$config"
if [ "$(grep -c '^url = ' "$config" || true)" != "0" ]; then
  echo "FATAL: files still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$config"

# 4. Semantic validation of every file (corrupt files are deleted so a re-run refetches them).
python3 "$PY" check-downloads --sources "$SOURCES" --downloads "$DOWNLOAD_DIR" --delete-bad

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
