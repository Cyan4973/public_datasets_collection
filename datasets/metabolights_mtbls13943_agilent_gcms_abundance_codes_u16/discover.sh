#!/usr/bin/env bash
# Documentation / re-pinning aid (not part of the acceptance path).
# Lists RAW_FILES/*.D.zip, fetches the last 8 KiB of every archive (suffix
# range: EOCD + central directory, ~2.3 KB), and writes members.tsv with the
# exact byte range, sizes and CRC32 of each run's data.ms member.
# Usage: bash discover.sh [WORKDIR]   (default /tmp/autocollect/<id>/discover)
# Then review and copy WORKDIR/members.tsv over the recipe's members.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ID="metabolights_mtbls13943_agilent_gcms_abundance_codes_u16"
BASE="https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13943/FILES/RAW_FILES"
WORK="${1:-/tmp/autocollect/${ID}/discover}"
HELPER="${RECIPE_DIR}/scripts/mtbls_gcms.py"
UA="openzl-public-datasets-collection/1.0"
mkdir -p "${WORK}/tails"

curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -A "${UA}" -o "${WORK}/listing.html" "${BASE}/"
grep -o 'href="[A-Z]*-[0-9]*\.D\.zip"' "${WORK}/listing.html" | sed 's/href="//; s/\.D\.zip"//' | sort > "${WORK}/runs.txt"
echo "runs listed: $(wc -l < "${WORK}/runs.txt")"

out="${WORK}/members.tsv"
printf 'run\tzip_bytes\tmember_offset\trange_end\tcompressed_bytes\tuncompressed_bytes\tcrc32\tacq_folder\n' > "${out}"
while read -r run; do
  # Blank injections (BL-*) are not biological samples; they are excluded.
  case "${run}" in BL-*) echo "skip blank ${run}"; continue ;; esac
  # D-20 and H-14 are damaged at the source: their data.ms is zero-filled from
  # 0x480000 / 0x400000 to EOF (scan chain cut mid-scan, per-scan index all
  # zeros; ZIP CRC matches, so the archived file itself is damaged). Their
  # compressed/uncompressed ratios (0.531, 0.471) are outliers vs 0.795-0.836.
  case "${run}" in D-20|H-14) echo "skip source-damaged ${run}"; continue ;; esac
  t="${WORK}/tails/${run}"
  curl -fsS --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 -A "${UA}" \
    -r -8192 -D "${t}.hdr" -o "${t}.tail" "${BASE}/${run}.D.zip"
  row="$(python3 -I "${HELPER}" resolve --tail "${t}.tail" --headers "${t}.hdr" --run "${run}")"
  folder="$(printf '%s' "${row}" | cut -f8)"
  if [ "${folder}" != "ScanSIM_Trp_MSTFA_2_split_280_inlet_VF-5MS.M" ]; then
    echo "EXCLUDE ${run}: acquisition method folder ${folder}"
    continue
  fi
  printf '%s\n' "${row}" >> "${out}"
done < "${WORK}/runs.txt"
echo "members: $(($(wc -l < "${out}") - 1)); range bytes: $(awk -F'\t' 'NR>1{s+=$4-$3+1} END{print s}' "${out}")"
