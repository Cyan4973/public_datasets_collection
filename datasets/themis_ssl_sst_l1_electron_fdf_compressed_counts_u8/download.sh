#!/usr/bin/env bash
# Range-fetch only the CDF records needed to decode tha_sef_064 (plus its four
# per-record support variables and the identity attributes) from 36 pinned
# THEMIS-A L1 SST daily CDFs on the UC Berkeley SSL THEMIS server, one complete
# control file for a whole-file cross-check, and the license evidence.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="themis_ssl_sst_l1_electron_fdf_compressed_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
NASA_LICENSE_URL="https://science.data.nasa.gov/about/license"
DATACITE_URL="https://api.datacite.org/dois/10.48322/99yq-8g75"
SPASE_URL="https://spase-metadata.org/NASA/NumericalData/THEMIS/A/SST/PT3S"
USER_AGENT="openzl-public-datasets-themis-sst/1.0"
MAX_ROUNDS=200
PARALLEL=6

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/control" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/themis_sst.py")
FETCH_RANGE="$RECIPE_DIR/scripts/fetch_range.sh"
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions), DataCite record of the THEMIS-A SST DOI (cc0-1.0), and its
#    SPASE record (CC0 for all public NASA Heliophysics data products).
fetch_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
fetch_small "$NASA_LICENSE_URL" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
fetch_small "$DATACITE_URL" "$DOWNLOAD_DIR/license/datacite_10.48322_99yq-8g75.json"
fetch_small "$SPASE_URL" "$DOWNLOAD_DIR/license/spase_themis_a_sst_pt3s.html"
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html" \
  "$DOWNLOAD_DIR/license/datacite_10.48322_99yq-8g75.json" \
  "$DOWNLOAD_DIR/license/spase_themis_a_sst_pt3s.html"

# 2. Liveness: one-byte range GET of the first pinned file.
first_date="$(sed -n 2p "$RECIPE_DIR/sources.tsv" | cut -f1)"
first_url="https://themis.ssl.berkeley.edu/data/themis/tha/l1/sst/${first_date:0:4}/tha_l1_sst_${first_date}_v01.cdf"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$first_url" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $first_url returned HTTP $code"

# 3. CDF records over 64 KiB blocks: each round, every unresolved day reports
#    all blocks its parser needs next (CDR/GDR, zVDR chain, attribute chain,
#    support-variable VXRs and VVRs, the tha_sef_064 VXR tree level by level,
#    finally its VVR payload); contiguous blocks are coalesced into ranged GETs
#    of at most 4 MiB, each checked for exact Content-Range and pinned ETag.
complete=0
for round in $(seq 1 "$MAX_ROUNDS"); do
  set +e
  "${TOOL[@]}" plan --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then
    complete=1
    break
  fi
  [ "$status" = 3 ] || exit "$status"
  echo "round=$round runs=$(wc -l < "$DOWNLOAD_DIR/block_requests.tsv")"
  tr '\t' '\n' < "$DOWNLOAD_DIR/block_requests.tsv" \
    | xargs -d '\n' -n 6 -P "$PARALLEL" bash "$FETCH_RANGE"
done
[ "$complete" = 1 ] || die "CDF block plan did not converge within $MAX_ROUNDS rounds"

# 4. Control: the complete file of the pinned day with the smallest file
#    (resumable); size and Apache ETag must match the pin.
control_line="$(tail -n +2 "$RECIPE_DIR/sources.tsv" | sort -t$'\t' -k2,2n -k1,1 | head -n 1)"
control_date="$(echo "$control_line" | cut -f1)"
control_size="$(echo "$control_line" | cut -f2)"
control_etag="$(echo "$control_line" | cut -f3)"
control_url="https://themis.ssl.berkeley.edu/data/themis/tha/l1/sst/${control_date:0:4}/tha_l1_sst_${control_date}_v01.cdf"
control_out="$DOWNLOAD_DIR/control/tha_l1_sst_${control_date}_v01.cdf"
if [ ! -f "$control_out" ] || [ "$(stat -c %s "$control_out")" != "$control_size" ]; then
  part="$control_out.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$control_size" ]; then rm -f "$part"; fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$control_size" ]; then
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$USER_AGENT" --output "$part" "$control_url" < /dev/null
  fi
  [ "$(stat -c %s "$part")" = "$control_size" ] || { rm -f "$part"; die "control file size mismatch"; }
  etag_now="$(curl --silent --show-error --location --head --max-time 60 --retry 3 \
    --user-agent "$USER_AGENT" "$control_url" < /dev/null | tr -d '\r"' | grep -i '^etag:' | tail -n 1 | cut -d' ' -f2-)"
  [ "$etag_now" = "$control_etag" ] || { rm -f "$part"; die "control file ETag $etag_now != pinned $control_etag"; }
  [ "$(head -c 8 "$part" | od -An -tx1 | tr -d ' \n')" = "cdf300010000ffff" ] \
    || { rm -f "$part"; die "control file is not an uncompressed CDF v3"; }
  mv "$part" "$control_out"
fi

# 5. Semantic validation: identity attributes, tha_sef_064 CDF_UINT1 [64,16]
#    uncompressed (CPR -1), aligned support variables, pinned record counts
#    (and pinned SHA-256 once recorded), and the control day's range decode
#    equal to its whole-file decode.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
