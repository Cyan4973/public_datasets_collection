#!/usr/bin/env bash
# Re-derive scripts/projects.tsv from PRIDE metadata (small requests only:
# search pages, per-project JSON, file listings and a 256 KiB range probe of
# each candidate proteinGroups.txt). Not part of download/build; documents how
# the pinned project list was resolved (run 2026-12-20).
#
#   OUT_DIR=/tmp/somewhere bash discover.sh   -> $OUT_DIR/projects.tsv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ID="pride_maxquant_proteingroups_run_intensity_i64"
OUT="${OUT_DIR:-/tmp/autocollect/${ID}/discover}"
PY="${SCRIPT_DIR}/scripts/pg.py"
API="https://www.ebi.ac.uk/pride/ws/archive/v3"
UA="openzl-public-datasets-collection/1.0"
mkdir -p "${OUT}/search" "${OUT}/meta" "${OUT}/head"

get() {  # get URL OUTFILE
  curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 \
    -A "${UA}" -H "Accept: application/json" -o "$2" "$1"
}

# 1. Keyword search 'proteinGroups' (matches projectFileNames). pageSize caps at
#    100 and deep pages are not perfectly stable, so page the full result set
#    twice (default order and accession order) and take the union.
for order in default acc; do
  page=0
  while :; do
    f="${OUT}/search/${order}_${page}.json"
    url="${API}/search/projects?keyword=proteinGroups&pageSize=100&page=${page}"
    [ "${order}" = acc ] && url="${url}&sortFields=accession&sortDirection=ASC"
    [ -s "${f}" ] || get "${url}" "${f}"
    n="$(python3 -I -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "${f}")"
    [ "${n}" -lt 100 ] && break
    page=$((page + 1))
  done
done
python3 -I "${PY}" search-candidates "${OUT}/candidates.tsv" "${OUT}"/search/*.json

# 2. Per-project gates: CC0 license, modern Orbitrap instruments, no labeled
#    quantification, exactly one uncompressed proteinGroups.txt <= 15 MB.
: > "${OUT}/meta.tsv"
while IFS=$'\t' read -r acc pub inst; do
  pj="${OUT}/meta/${acc}.project.json"
  [ -s "${pj}" ] || get "${API}/projects/${acc}" "${pj}"
  page=0; files=()
  while :; do
    ff="${OUT}/meta/${acc}.files_${page}.json"
    [ -s "${ff}" ] || get "${API}/projects/${acc}/files?pageSize=100&page=${page}" "${ff}"
    files+=("${ff}")
    n="$(python3 -I -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "${ff}")"
    [ "${n}" -lt 100 ] && break
    page=$((page + 1))
  done
  echo -e "$(python3 -I "${PY}" meta-check "${acc}" "${pj}" "${files[@]}")\t${pub}" >> "${OUT}/meta.tsv"
done < "${OUT}/candidates.tsv"

# 3. Header/first-rows probe: MaxQuant table, no SILAC/TMT columns, integer
#    Intensity cells, non-constant.
: > "${OUT}/head.tsv"
printf '# accession\tfile_size_bytes\tarchive_path\tintensity_columns\tinstruments\tpublication_date\n' > "${OUT}/projects.tsv"
awk -F'\t' '$1=="OK"' "${OUT}/meta.tsv" | while IFS=$'\t' read -r _ acc size path inst pub; do
  hf="${OUT}/head/${acc}.head"
  [ -s "${hf}" ] || curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 \
    -A "${UA}" -r 0-262143 -o "${hf}" "https://ftp.pride.ebi.ac.uk/${path}" \
    || curl -fsSL --retry 5 --retry-delay 3 --max-time 180 -A "${UA}" -r 0-262143 -o "${hf}" "http://ftp.pride.ebi.ac.uk/${path}"
  res="$(python3 -I "${PY}" head-check "${hf}")"
  echo -e "${acc}\t${res}" >> "${OUT}/head.tsv"
  case "${res}" in
    OK*) runs="$(echo "${res}" | cut -f2)"
         printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${acc}" "${size}" "${path}" "${runs}" "${inst}" "${pub}" >> "${OUT}/projects.tsv" ;;
  esac
done
echo "candidates=$(wc -l < "${OUT}/candidates.tsv") meta_ok=$(grep -c '^OK' "${OUT}/meta.tsv") selected=$(grep -vc '^#' "${OUT}/projects.tsv")"
