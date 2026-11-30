#!/usr/bin/env bash
# Authoring-time discovery (not part of the download/build/verify path).
#
# Resolves the pinned inputs written to sources.tsv and segments.tsv:
#   1. the PDS volume MD5 table index/checksum.tab (lists every archived
#      data/spk/juno_rec_*.bsp with its MD5);
#   2. per file, the DAF file record (bytes 0..1023, whose HTTP Content-Range
#      gives the object size) and every summary record of the FWARD/NEXT
#      chain, fetched with small byte-range GETs (no whole kernels);
#   3. scripts/discover.py turns those into the pin tables.
#
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="naif_juno_rec_orbit_spk_mda_records_f64"
VOL="https://naif.jpl.nasa.gov/pub/naif/pds/data/jno-j_e_ss-spice-6-v1.0/jnosp_1000"
WORK="${1:-/tmp/autocollect/${DATASET_ID}/discover}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "${WORK}/hdr"

curl -sS -fL --retry 5 --max-time 300 -o "${WORK}/checksum.tab" "${VOL}/index/checksum.tab"
curl -sS -fL --retry 5 --max-time 300 -o "${WORK}/checksum.lbl" "${VOL}/index/checksum.lbl"

grep -oE 'data/spk/juno_rec_[0-9]{6}_[0-9]{6}_[0-9]{6}\.bsp' "${WORK}/checksum.tab" | sed 's#.*/##' | sort -u > "${WORK}/names.txt"
echo "archived juno_rec SPKs: $(wc -l < "${WORK}/names.txt")"

range() { # name first last out
  [ -s "$4" ] && return 0
  curl -sS -fL --retry 5 --max-time 120 -r "$2-$3" -D "$4.h" -o "$4" "${VOL}/data/spk/$1"
}

while IFS= read -r name; do
  range "${name}" 0 1023 "${WORK}/hdr/${name}.fr"
  next="$(python3 "${SCRIPT_DIR}/scripts/discover.py" fward "${WORK}/hdr/${name}.fr")"
  while [ "${next}" -ne 0 ]; do
    out="${WORK}/hdr/${name}.s${next}"
    range "${name}" $(((next - 1) * 1024)) $((next * 1024 - 1)) "${out}"
    next="$(python3 "${SCRIPT_DIR}/scripts/discover.py" next "${WORK}/hdr/${name}.fr" "${out}")"
  done
done < "${WORK}/names.txt"

python3 "${SCRIPT_DIR}/scripts/discover.py" tables "${WORK}" "${SCRIPT_DIR}/sources.tsv" "${SCRIPT_DIR}/segments.tsv"
