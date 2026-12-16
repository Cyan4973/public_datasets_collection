#!/usr/bin/env bash
# Fetch the pinned Chandra ACIS Level-1 event files (acisf*_evt1.fits.gz,
# Timed Exposure FAINT, imaging) listed in sources.tsv from the Chandra Data
# Archive FTP-over-HTTPS tree
# (cxc.cfa.harvard.edu/cdaftp/byobsid/<last digit>/<obsid>/secondary/).
# Every file is checked semantically (pinned size, gzip CRC, EVENTS layout,
# TIMED/FAINT/9I regime keywords, pinned NAXIS2 and DATASUM, recomputed
# DATASUM, pinned SHA-256 when present) before it is accepted. Partial files
# resume with curl -C -.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="cxc_chandra_acis_evt1_faint_phas_island_i16"
SOURCES="${SCRIPT_DIR}/sources.tsv"
HELPER="${SCRIPT_DIR}/scripts/download_check.py"
DL="${DATA_DIR}/downloads/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-8}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${DL}/evt1" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=${DATASET_ID}"

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR == 2 { print $3 }' "${SOURCES}")"
curl -sS -L -f --connect-timeout 30 --max-time 120 -r 0-0 -o /dev/null "${first_url}"
echo "liveness ok: ${first_url}"

: > "${DL}/checksums.sha256.part"
count=0
total_bytes=0
while read -r obsid name url size; do
  out="${DL}/evt1/${name}"
  if [ -s "${out}" ]; then
    if digest="$(python3 "${HELPER}" check "${SOURCES}" "${name}" "${out}" < /dev/null)"; then
      echo "cached ok ${name}"
    else
      echo "cached ${name} failed validation; refetching"
      rm -f "${out}"
    fi
  fi
  if [ ! -s "${out}" ]; then
    attempt=0
    while :; do
      attempt=$((attempt + 1))
      if [ -f "${out}.part" ] && [ "$(wc -c < "${out}.part")" -eq "${size}" ]; then
        break  # complete from an earlier run; a resume request would get HTTP 416
      fi
      # --compressed is NOT used: the server sends the .gz with
      # Content-Encoding: x-gzip, and we keep the stored gzip bytes as-is.
      if curl -sS -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
          --speed-limit 1024 --speed-time 120 -o "${out}.part" "${url}" < /dev/null; then
        have=$(wc -c < "${out}.part")
        if [ "${have}" -eq "${size}" ]; then
          break
        fi
        echo "attempt ${attempt}: ${name} has ${have} bytes, expected ${size}" >&2
        if [ "${have}" -gt "${size}" ]; then rm -f "${out}.part"; fi
      else
        echo "attempt ${attempt}: curl failed for ${url}" >&2
      fi
      if [ "${attempt}" -ge "${MAX_ATTEMPTS}" ]; then
        echo "FATAL: giving up on ${url} (partial kept for resume)" >&2
        exit 1
      fi
      sleep $((attempt * 10))
    done
    mv "${out}.part" "${out}"
    if ! digest="$(python3 "${HELPER}" check "${SOURCES}" "${name}" "${out}" < /dev/null)"; then
      echo "FATAL: ${name} is not a valid pinned FAINT evt1 file" >&2
      mv "${out}" "${out}.rejected"
      exit 1
    fi
    echo "fetched ok ${name} obsid=${obsid} bytes=${size}"
  fi
  printf '%s  evt1/%s\n' "${digest}" "${name}" >> "${DL}/checksums.sha256.part"
  count=$((count + 1))
  total_bytes=$((total_bytes + size))
done < <(python3 "${HELPER}" names "${SOURCES}")

expected=$(($(wc -l < "${SOURCES}") - 1))
if [ "${count}" -ne "${expected}" ]; then
  echo "FATAL: validated ${count} files, expected ${expected}" >&2
  exit 1
fi
mv "${DL}/checksums.sha256.part" "${DL}/checksums.sha256"
echo "[$(date -u -Is)] download complete files=${count} bytes=${total_bytes}"
