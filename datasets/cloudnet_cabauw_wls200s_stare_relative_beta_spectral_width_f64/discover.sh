#!/usr/bin/env bash
# Documents how sources.tsv was produced (run once at authoring time; not part
# of the download/build path).
#
# The Cloudnet raw-files API ignores HTTP Range and the 'limit' parameter, so
# an unfiltered listing is huge (~314 MB).  This script therefore asks only for
# one site + instrument + date at a time (~240 KB of JSON each):
#
#   GET https://cloudnet.fmi.fi/api/raw-files?instrument=wls200s&site=cabauw&date=YYYY-MM-DD
#
# Slot dates: every day from 2026-07-03 to 2026-12-20 (171 slots), i.e. the
# single current relative_beta calibration epoch (see README "Calibration
# epochs").  The vertical-stare configuration of the KNMI WLS200S (serial 218)
# exists since 2025-03-18, but relative_beta = K(settings) x f(range) x
# CNR_linear and K changed ten times between 2025-03 and 2026-06 (K at gate
# index 180 from 1.46e-5 to 1.98e-3); files from 2026-07-03 on all carry
# K180 ~ 6.73e-5 (settings_id 102..112).  The per-file K check in
# scripts/wls.py enforces the epoch at download, build and verify time.
#
# Selection per slot date (scripts/wls.py select):
#   * filename WLS200s-218_<date>_<HH-MM-SS>_fixed_<seq>_75m_200s.nc
#     (DBS / PPI / RHI scans, environmental CSVs, the 2024 '_75m' and '_100m'
#     configurations and other instruments are excluded by the pattern),
#   * instrument uuid dca88604-798e-4647-a44d-ec61ea412301 (serial 218,
#     'KNMI WLS200S'), site cabauw, measurementDate == filename date,
#     unique filename, size >= 5,000,000 bytes (a 10-min stare file is
#     ~5.6-5.86 MB),
#   * the first such file with time-of-day >= 12:00:00 UTC.
#   Slots with no eligible file are skipped and reported on stderr.
#   Files listed in EXCLUDED_FILES (scripts/wls.py; md5-correct but with an
#   all-NaN ray) cause their slot to be skipped too (2026-12-18).
#
#   bash discover.sh [cache_dir] > sources.tsv
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE="${1:-/tmp/autocollect/cloudnet_wls_discover_daily}"
mkdir -p "$CACHE"
API="https://cloudnet.fmi.fi/api/raw-files"

d="2026-07-03"
while [[ "$d" < "2026-12-21" ]]; do
  out="$CACHE/raw_wls200s_cabauw_$d.json"
  if [ ! -s "$out" ]; then
    curl --fail --silent --show-error --max-time 300 --retry 5 --retry-delay 5 \
      --output "$out.part" "$API?instrument=wls200s&site=cabauw&date=$d"
    mv "$out.part" "$out"
  fi
  d="$(date -u -d "$d + 1 day" +%Y-%m-%d)"
done

python3 -I "$RECIPE_DIR/scripts/wls.py" select --cache "$CACHE" \
  --first 2026-07-03 --last 2026-12-20 --step 1
