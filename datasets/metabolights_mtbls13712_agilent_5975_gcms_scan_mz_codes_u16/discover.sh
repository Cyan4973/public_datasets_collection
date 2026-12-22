#!/usr/bin/env bash
# Documentation / re-pinning aid (not part of the acceptance path).
# Lists FILES/RAW_FILES/*.zip of MTBLS13712, keeps the experimental TW* runs
# (the 9 STDH* alkane-standard injections are excluded), fetches the last
# 8 KiB of every kept archive (suffix range: EOCD + central directory), and
# writes members.tsv with the exact byte range, sizes, CRC32 and name of each
# run's <run>.D/DATA.MS member (name matched case-insensitively).
# Usage: bash discover.sh [WORKDIR]   (default /tmp/autocollect/<id>/discover)
# Then review and copy WORKDIR/members.tsv over the recipe's members.tsv,
# keeping any documented source-damage exclusions (see EXCLUDE below).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ID="metabolights_mtbls13712_agilent_5975_gcms_scan_mz_codes_u16"
PATH_RAW="ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13712/FILES/RAW_FILES"
WORK="${1:-/tmp/autocollect/${ID}/discover}"
HELPER="${RECIPE_DIR}/scripts/mtbls13712_gcms.py"
UA="openzl-public-datasets-collection/1.0"
# Runs whose archived DATA.MS is damaged upstream (CRC-valid but structurally
# broken); none known at authoring time.
EXCLUDE=" "
mkdir -p "${WORK}/tails"

get() {  # curl args...: HTTPS first, plain HTTP fallback (proxy CONNECT 503s)
  curl -fsS --retry 2 --retry-delay 3 --retry-all-errors --max-time 120 -A "${UA}" "$@" "https://${URLPATH}" \
    || curl -fsS --retry 8 --retry-delay 5 --retry-all-errors --max-time 120 -A "${UA}" "$@" "http://${URLPATH}"
}

URLPATH="${PATH_RAW}/" get -L -o "${WORK}/listing.html"
grep -o 'href="[A-Za-z0-9_]*\.zip"' "${WORK}/listing.html" | sed 's/href="//; s/\.zip"//' | LC_ALL=C sort -u > "${WORK}/all_runs.txt"
grep '^TW' "${WORK}/all_runs.txt" > "${WORK}/runs.txt" || true
echo "archives listed: $(wc -l < "${WORK}/all_runs.txt"); TW runs: $(wc -l < "${WORK}/runs.txt"); other: $(grep -vc '^TW' "${WORK}/all_runs.txt" || true)"

out="${WORK}/members.tsv"
printf 'run\tzip_bytes\tmember_offset\trange_end\tcompressed_bytes\tuncompressed_bytes\tcrc32\tmember_name\n' > "${out}"
while read -r run; do
  case "${EXCLUDE}" in *" ${run} "*) echo "skip source-damaged ${run}"; continue ;; esac
  t="${WORK}/tails/${run}"
  if [ ! -s "${t}.tail" ] || [ ! -s "${t}.hdr" ]; then
    URLPATH="${PATH_RAW}/${run}.zip" get -r -8192 -D "${t}.hdr" -o "${t}.tail"
  fi
  python3 -I "${HELPER}" resolve --tail "${t}.tail" --headers "${t}.hdr" --run "${run}" >> "${out}"
done < "${WORK}/runs.txt"
echo "members: $(($(wc -l < "${out}") - 1)); range bytes: $(awk -F'\t' 'NR>1{s+=$4-$3+1} END{print s}' "${out}"); uncompressed: $(awk -F'\t' 'NR>1{s+=$6} END{print s}' "${out}")"
