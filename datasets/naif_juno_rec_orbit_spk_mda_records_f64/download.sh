#!/usr/bin/env bash
# Fetch the 85 pinned Juno reconstructed-orbit SPK kernels (juno_rec_*.bsp)
# from the NASA PDS archive JNO-J/E/SS-SPICE-6-V1.0, volume JNOSP_1000, on
# the NAIF server. Only files listed in sources.tsv are fetched (those holding
# at least one Juno type-1 segment centered on Jupiter); the ten cruise-only
# files and every other kernel in data/spk are not downloaded.
#
# Each file is validated against its PDS checksum.tab MD5 and pinned size, and
# structurally: DAF/SPK BIG-IEEE identity, FTP string, complete summary chain,
# pinned segment descriptors, and SPK type-1 layout of every kept segment.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_juno_rec_orbit_spk_mda_records_f64"
BASE="https://naif.jpl.nasa.gov/pub/naif/pds/data/jno-j_e_ss-spice-6-v1.0/jnosp_1000/data/spk"
SOURCES="${SCRIPT_DIR}/sources.tsv"
SEGMENTS="${SCRIPT_DIR}/segments.tsv"
HELPER="${SCRIPT_DIR}/scripts/download_check.py"
DL="${DATA_DIR}/downloads/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-8}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${DL}/spk" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=${DATASET_ID}"

mapfile -t NAMES < <(python3 "${HELPER}" files "${SOURCES}")
echo "pinned files: ${#NAMES[@]}"

# Liveness: one-byte range GET of the first pinned file.
curl -sS -fL --connect-timeout 30 --max-time 120 -r 0-0 -o /dev/null "${BASE}/${NAMES[0]}"

: > "${DL}/checksums.sha256.part"
done_files=0
for name in "${NAMES[@]}"; do
  out="${DL}/spk/${name}"
  part="${out}.part"
  want="$(python3 "${HELPER}" size "${SOURCES}" "${name}")"
  if [ -s "${out}" ]; then
    if digest="$(python3 "${HELPER}" check "${SOURCES}" "${SEGMENTS}" "${name}" "${out}")"; then
      printf '%s  spk/%s\n' "${digest}" "${name}" >> "${DL}/checksums.sha256.part"
      done_files=$((done_files + 1))
      echo "cached ok ${name}"
      continue
    fi
    echo "cached ${name} failed validation; refetching"
    rm -f "${out}"
  fi
  attempt=0
  while :; do
    have=0
    [ -f "${part}" ] && have=$(wc -c < "${part}")
    if [ "${have}" -gt "${want}" ]; then
      echo "oversized partial ${part} (${have} > ${want}); discarding"
      rm -f "${part}"
      have=0
    fi
    [ "${have}" -eq "${want}" ] && break
    attempt=$((attempt + 1))
    if [ "${attempt}" -gt "${MAX_ATTEMPTS}" ]; then
      echo "FATAL: giving up on ${name} after ${MAX_ATTEMPTS} attempts (${have}/${want} bytes kept for resume)" >&2
      exit 1
    fi
    curl -sS -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 --max-filesize $((want + 65536)) \
      -o "${part}" "${BASE}/${name}" || { echo "attempt ${attempt}: curl failed for ${name}"; sleep $((attempt * 5)); }
  done
  if ! digest="$(python3 "${HELPER}" check "${SOURCES}" "${SEGMENTS}" "${name}" "${part}")"; then
    echo "FATAL: ${name} is not the pinned PDS kernel" >&2
    mv "${part}" "${out}.rejected"
    exit 1
  fi
  mv "${part}" "${out}"
  rm -f "${out}.rejected"
  printf '%s  spk/%s\n' "${digest}" "${name}" >> "${DL}/checksums.sha256.part"
  done_files=$((done_files + 1))
  echo "ok ${name} bytes=${want} sha256=${digest}"
done

if [ "${done_files}" -ne "${#NAMES[@]}" ]; then
  echo "FATAL: validated ${done_files} files, expected ${#NAMES[@]}" >&2
  exit 1
fi
mv "${DL}/checksums.sha256.part" "${DL}/checksums.sha256"
echo "[$(date -u -Is)] download complete files=${done_files} bytes=$(du -sb "${DL}" | cut -f1)"
