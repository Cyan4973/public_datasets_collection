#!/usr/bin/env bash
# Fetch the 6 pinned NAIF DSK type-2 files (Gaskell SPC ICQ global shape
# models) listed in sources.tsv, whole, from the NAIF server.
#
# Resumable: each file goes to <name>.part with curl -C - and stall-based
# limits (no --max-time); the outer loop retries and resumes. A file is kept
# only when its size equals the pinned Content-Length, its sha256 matches the
# pin when one is set, and the DAS/DSK structure checks pass (DAS/DSK IDWORD,
# pinned BIG-/LTL-IEEE format, single DLA segment, DSK type 2, pinned body,
# surface, frame and data class, NV = 6(Q+1)^2, NP = 12Q^2).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_dsk_spc_icq_small_body_shape_vertex_x_f64"
SOURCES="${SCRIPT_DIR}/sources.tsv"
HELPER="${SCRIPT_DIR}/scripts/dsk_check.py"
DL="${DATA_DIR}/downloads/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-12}"
PY=(python3 -I -B)

mkdir -p "${DL}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=${DATASET_ID}"

# Liveness: one-byte range GET of the first pinned file.
first_url="$("${PY[@]}" "${HELPER}" files "${SOURCES}" | head -n 1 | cut -f2)"
curl -sS -L -f --connect-timeout 30 --max-time 120 -r 0-0 -o /dev/null "${first_url}"

fetch_whole() {
  local url="$1" out="$2" want="$3"
  local part="${out}.part" attempt=0 have
  while :; do
    have=0
    [ -f "${part}" ] && have=$(stat -c %s "${part}")
    if [ "${have}" -eq "${want}" ]; then
      break
    fi
    if [ "${have}" -gt "${want}" ]; then
      echo "overshoot on ${part}: ${have} > ${want}; restarting" >&2
      rm -f "${part}"
      have=0
    fi
    attempt=$((attempt + 1))
    if [ "${attempt}" -gt "${MAX_ATTEMPTS}" ]; then
      echo "giving up on ${url} after ${MAX_ATTEMPTS} attempts (${have}/${want} bytes kept for resume)" >&2
      return 1
    fi
    echo "fetch ${url} attempt=${attempt} resume_from=${have}"
    curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want + 65536)) \
      -o "${part}" "${url}" || {
        echo "curl exited with $? on ${url}" >&2
        sleep $((attempt < 6 ? attempt * 5 : 30))
      }
  done
  mv "${part}" "${out}"
}

: > "${DL}/checksums.sha256.part"
count=0
total=0
while IFS=$'\t' read -r name url size pin; do
  out="${DL}/${name}"
  if [ -f "${out}" ]; then
    if [ "$(stat -c %s "${out}")" -ne "${size}" ] || ! "${PY[@]}" "${HELPER}" header "${SOURCES}" "${name}" "${out}" >/dev/null; then
      echo "cached ${name} failed validation; refetching"
      rm -f "${out}"
    fi
  fi
  if [ ! -f "${out}" ]; then
    fetch_whole "${url}" "${out}" "${size}"
  fi
  got=$(stat -c %s "${out}")
  if [ "${got}" -ne "${size}" ]; then
    echo "FATAL: ${name} has ${got} bytes, pinned ${size}" >&2
    mv "${out}" "${out}.rejected"
    exit 1
  fi
  digest="$(sha256sum "${out}" | cut -d' ' -f1)"
  if [ "${pin}" != "-" ] && [ "${digest}" != "${pin}" ]; then
    echo "FATAL: ${name} sha256 ${digest} != pinned ${pin}" >&2
    mv "${out}" "${out}.rejected"
    exit 1
  fi
  if ! "${PY[@]}" "${HELPER}" header "${SOURCES}" "${name}" "${out}"; then
    echo "FATAL: ${name} is not the pinned DSK type-2 SPC ICQ model" >&2
    mv "${out}" "${out}.rejected"
    exit 1
  fi
  printf '%s  %s\n' "${digest}" "${name}" >> "${DL}/checksums.sha256.part"
  echo "ok ${name} bytes=${got} sha256=${digest}"
  count=$((count + 1))
  total=$((total + got))
done < <("${PY[@]}" "${HELPER}" files "${SOURCES}")

expected=$(($(wc -l < "${SOURCES}") - 1))
if [ "${count}" -ne "${expected}" ]; then
  echo "FATAL: validated ${count} files, expected ${expected}" >&2
  exit 1
fi
mv "${DL}/checksums.sha256.part" "${DL}/checksums.sha256"
echo "[$(date -u -Is)] download complete files=${count} bytes=${total}"
