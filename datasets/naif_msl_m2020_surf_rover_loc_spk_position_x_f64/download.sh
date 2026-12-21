#!/usr/bin/env bash
# Fetch the 43 pinned NAIF rover surface-location SPK kernels (26 MSL sol
# ranges 0000-4967, 17 M2020 sol ranges 0000-1979, all v1) and their detached
# PDS labels from the NASA PDS archives served by NAIF. Whole files,
# resumable. Every kernel is checked against sources.tsv / segments.tsv (size,
# MD5 from the M2020 PDS4 labels, SHA-256 where pinned, DAF structure, every
# rover segment descriptor, type-9 layout, zero velocities, on-surface radius)
# before it is accepted.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_msl_m2020_surf_rover_loc_spk_position_x_f64"
SOURCES="${SCRIPT_DIR}/sources.tsv"
SEGMENTS="${SCRIPT_DIR}/segments.tsv"
HELPER="${SCRIPT_DIR}/scripts/download_check.py"
MSL_BASE="https://naif.jpl.nasa.gov/pub/naif/pds/data/msl-m-spice-6-v1.0/mslsp_1000/data/spk"
M2020_BASE="https://naif.jpl.nasa.gov/pub/naif/pds/pds4/mars2020/mars2020_spice/spice_kernels/spk"
DL="${DATA_DIR}/downloads/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${DL}/kernels" "${DL}/labels" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=${DATASET_ID}"

base_url() {
  case "$1" in
    msl) printf '%s' "${MSL_BASE}" ;;
    m2020) printf '%s' "${M2020_BASE}" ;;
    *) echo "unknown rover $1" >&2; return 1 ;;
  esac
}

# Materialize the pinned file list once (avoids SIGPIPE on early-exit readers
# under pipefail).
FILE_LIST="${DL}/files.list"
python3 -I -B "${HELPER}" files "${SOURCES}" > "${FILE_LIST}"

# Liveness: one-byte range GET on the first pinned kernel of each archive.
for rover in msl m2020; do
  first="$(awk -v r="${rover}" '$1 == r {print $2; exit}' "${FILE_LIST}")"
  [ -n "${first}" ] || { echo "FATAL: no pinned ${rover} kernel" >&2; exit 1; }
  curl -sS -f -L --connect-timeout 30 --max-time 120 -r 0-0 -o /dev/null "$(base_url "${rover}")/${first}"
done
echo "archives reachable"

# fetch_whole URL OUT EXPECTED_SIZE: resumable whole-file transfer via OUT.part.
fetch_whole() {
  local url="$1" out="$2" want="$3" part="$2.part" have attempt=0
  while :; do
    have=0
    [ -f "${part}" ] && have=$(wc -c < "${part}")
    if [ "${have}" -gt "${want}" ]; then
      echo "overshoot on ${part} (${have} > ${want}); restarting" >&2
      rm -f "${part}"
      have=0
    fi
    if [ "${have}" -eq "${want}" ]; then
      break
    fi
    attempt=$((attempt + 1))
    if [ "${attempt}" -gt 5 ]; then
      echo "FATAL: ${url} still incomplete (${have}/${want}) after 5 curl runs" >&2
      return 1
    fi
    curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 -sS -o "${part}" "${url}" \
      || echo "curl run ${attempt} for ${url} exited non-zero; resuming" >&2
  done
  mv "${part}" "${out}"
}

: > "${DL}/checksums.sha256.part"
count=0
total_bytes=0
while read -r rover name size label <&3; do
  base="$(base_url "${rover}")"
  kernel="${DL}/kernels/${name}"
  if [ -s "${kernel}" ]; then
    if ! digest="$(python3 -I -B "${HELPER}" check-kernel "${SOURCES}" "${SEGMENTS}" "${name}" "${kernel}")"; then
      echo "cached ${kernel} failed validation; refetching"
      rm -f "${kernel}"
    fi
  fi
  if [ ! -s "${kernel}" ]; then
    fetch_whole "${base}/${name}" "${kernel}" "${size}"
    if ! digest="$(python3 -I -B "${HELPER}" check-kernel "${SOURCES}" "${SEGMENTS}" "${name}" "${kernel}")"; then
      echo "FATAL: ${kernel} is not the pinned rover surface-location SPK" >&2
      mv "${kernel}" "${kernel}.rejected"
      exit 1
    fi
  fi
  lbl="${DL}/labels/${label}"
  if [ ! -s "${lbl}" ] || ! python3 -I -B "${HELPER}" check-label "${SOURCES}" "${name}" "${lbl}" > /dev/null 2>&1; then
    curl -sS -f -L --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300 \
      --max-filesize 200000 -o "${lbl}.part" "${base}/${label}"
    mv "${lbl}.part" "${lbl}"
  fi
  python3 -I -B "${HELPER}" check-label "${SOURCES}" "${name}" "${lbl}" > /dev/null
  printf '%s  kernels/%s\n' "${digest}" "${name}" >> "${DL}/checksums.sha256.part"
  count=$((count + 1))
  total_bytes=$((total_bytes + size))
  echo "kernel ok ${name} bytes=${size} sha256=${digest}"
done 3< "${FILE_LIST}"

expected=$(($(wc -l < "${SOURCES}") - 1))
if [ "${count}" -ne "${expected}" ]; then
  echo "FATAL: validated ${count} kernels, expected ${expected}" >&2
  exit 1
fi
mv "${DL}/checksums.sha256.part" "${DL}/checksums.sha256"
echo "[$(date -u -Is)] download complete kernels=${count} kernel_bytes=${total_bytes} dir_bytes=$(du -sb "${DL}" | cut -f1)"
