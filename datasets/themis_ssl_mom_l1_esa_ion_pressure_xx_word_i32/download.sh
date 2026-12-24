#!/usr/bin/env bash
# Range-fetch, from 139 pinned THEMIS-A/D/E Level-1 moments daily CDFs on the
# UC Berkeley SSL THEMIS server, only the CDF descriptor records and the data
# records of thX_mom (one VVR), thX_mom_qf, thX_mom_time and the two label
# variables; fetch one complete control file for a whole-file cross-check and
# the license evidence.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="themis_ssl_mom_l1_esa_ion_pressure_xx_word_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
NASA_LICENSE_URL="https://science.data.nasa.gov/about/license"
SPASE_BASE="https://spase-metadata.org/NASA/NumericalData/THEMIS"
USER_AGENT="openzl-public-datasets-themis-mom/1.0"
MAX_ROUNDS=200
PARALLEL=6

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/control" "$DOWNLOAD_DIR/days" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/themis_mom.py")
FETCH_RANGE="$RECIPE_DIR/scripts/fetch_range.sh"
die() { echo "ERROR: $*" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence: NASA Science Data license page (CC0 for NASA-led
#    missions) and the SPASE records of the THEMIS-A/D/E onboard-moments (MOM)
#    products, which declare CC0-1.0.
fetch_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 20000000 --user-agent "$USER_AGENT" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}
fetch_small "$NASA_LICENSE_URL" "$DOWNLOAD_DIR/license/nasa_science_data_license.html"
for p in A D E; do
  fetch_small "$SPASE_BASE/$p/MOM/PT3S" "$DOWNLOAD_DIR/license/spase_themis_${p}_mom_pt3s.html"
done
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/license/nasa_science_data_license.html" \
  "$DOWNLOAD_DIR/license/spase_themis_A_mom_pt3s.html" \
  "$DOWNLOAD_DIR/license/spase_themis_D_mom_pt3s.html" \
  "$DOWNLOAD_DIR/license/spase_themis_E_mom_pt3s.html"

# 2. Liveness: one-byte range GET of the first pinned file.
first_line="$(sed -n 2p "$RECIPE_DIR/sources.tsv")"
first_probe="$(echo "$first_line" | cut -f2)"
first_date="$(echo "$first_line" | cut -f4)"
first_url="https://themis.ssl.berkeley.edu/data/themis/$first_probe/l1/mom/${first_date:0:4}/${first_probe}_l1_mom_${first_date}_v01.cdf"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$first_url" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $first_url returned HTTP $code"

# 3. CDF records over 64 KiB blocks: each round, every unresolved day reports
#    the blocks its parser needs next (CDR/GDR, zVDR chain, attribute chain,
#    label/qf/time VXRs and VVRs, the thX_mom VXR, finally the thX_mom VVR);
#    contiguous blocks are coalesced into ranged GETs of at most 4 MiB, each
#    checked for exact Content-Range and pinned ETag (scripts/fetch_range.sh).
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
control_line="$(tail -n +2 "$RECIPE_DIR/sources.tsv" | sort -t$'\t' -k5,5n -k1,1n | head -n 1)"
control_probe="$(echo "$control_line" | cut -f2)"
control_date="$(echo "$control_line" | cut -f4)"
control_size="$(echo "$control_line" | cut -f5)"
control_etag="$(echo "$control_line" | cut -f6)"
control_name="${control_probe}_l1_mom_${control_date}_v01.cdf"
control_url="https://themis.ssl.berkeley.edu/data/themis/$control_probe/l1/mom/${control_date:0:4}/$control_name"
control_out="$DOWNLOAD_DIR/control/$control_name"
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

# 5. Semantic validation: identity attributes, thX_mom CDF_INT4 [4,13] in
#    exactly one plain VVR, CATDESC/label strings, aligned qf/time, pinned
#    record counts, kept times inside the UTC day, and the control day's range
#    decode equal to its whole-file decode.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
