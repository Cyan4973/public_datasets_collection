#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (not run by the driver).
#
# 1. Fetch index/index.tab (mission phase per product), the volume MD5
#    manifest messns_1001_200430.md5 and the 2011-01..2015-04 month directory
#    listings (file sizes).
# 2. scripts/ns_evt.py plan: eligible days = 2011-03-24..2015-04-29 minus the
#    catalog-documented NS-off / HV-off / safing days (EXCLUDED_INTERVALS,
#    +-1 day around energetic-particle safings) = 1405 days; take every 6th
#    (STRIDE) starting with the first = 235 days, minus POST_SELECTION_DROPS
#    (2013-01-09, post-MET-reset, all rows ORBIT_NUMBER 0) = 234; pin URL, byte size and
#    volume MD5 of each .dat and .lbl, and rows = size / 1538.
# Transfer: ~10 MB of metadata.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_ns_event_pulse_heights_u16"
WORK="$DATA_DIR/discover/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
VOL="https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-ns-rawdata-v1"
mkdir -p "$WORK/list" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

c() { curl -fsS --retry 5 --retry-delay 5 --max-time 300 "$@"; }

c -o "$WORK/index.tab" "$VOL/messns_1001/index/index.tab"
c -o "$WORK/messns_1001_200430.md5" "$VOL/messns_1001_200430.md5"
listings=()
for y in 2011 2012 2013 2014 2015; do
  for m in january february march april may june july august september october november december; do
    [[ "$y" == 2015 && "$m" =~ ^(may|june|july|august|september|october|november|december)$ ]] && continue
    c -o "$WORK/list/${y}_$m.html" "$VOL/messns_1001/data/$y/$m/"
    listings+=(--listing "$WORK/list/${y}_$m.html")
  done
done

python3 -I "$RECIPE_DIR/scripts/ns_evt.py" plan --index "$WORK/index.tab" \
  --md5 "$WORK/messns_1001_200430.md5" "${listings[@]}" --out "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv; copy it to $RECIPE_DIR/sources.tsv and update pinned totals"
