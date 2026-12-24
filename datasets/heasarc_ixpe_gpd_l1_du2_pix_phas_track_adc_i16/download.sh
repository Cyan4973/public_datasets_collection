#!/usr/bin/env bash
# Fetch bounded gzip PREFIXES of the pinned IXPE Level-1 DU2 event files
# (ixpe<seg>_det2_evt1_vNN.fits.gz) listed in sources.tsv from the HEASARC
# public tree. Each file is one gzip stream: headers, the fixed-width EVENTS
# table (needed for the PIX_PHAS heap descriptors), then the multi-hundred-MB
# PIX_PHAS heap, of which only the arrays of the first N_EVENTS (3,000) rows
# are kept. download.sh therefore fetches byte ranges from offset 0 in bounded
# chunks and stops as soon as the decoded prefix covers the table plus those
# heap arrays (checked by scripts/download_check.py with
# zlib.decompressobj(31)); the next range is sized from the measured
# compression ratio, never fixed blindly.
#
# Resumable: the .part file only ever grows by complete, verified chunks
# (HTTP 206 and exact length), so a re-run continues from its size. Before
# appending to a .part, the upstream Content-Length and ETag are compared with
# the pins so bytes from two different upstream versions are never mixed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16"
SOURCES="${SCRIPT_DIR}/sources.tsv"
HELPER="${SCRIPT_DIR}/scripts/download_check.py"
DL="${DATA_DIR}/downloads/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
CHUNK="${CHUNK:-16777216}"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-8}"
MAX_ROUNDS=14
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${DL}/prefix" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=${DATASET_ID}"

CURL=(curl -sS -fL --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

first_url="$(awk -F'\t' 'NR == 2 { print $4 }' "${SOURCES}")"
curl -sS -L -f --connect-timeout 30 --max-time 120 -r 0-0 -o /dev/null "${first_url}"
echo "liveness ok: ${first_url}"

pin_check() {  # url size etag -> fails if upstream differs from the pin
  local url="$1" size="$2" etag="$3" hdr len tag
  hdr="$(curl -sS -fLI --connect-timeout 30 --max-time 120 "${url}" | tr -d '\r')"
  len="$(printf '%s\n' "${hdr}" | awk -F': ' 'tolower($1) == "content-length" { v = $2 } END { print v }')"
  tag="$(printf '%s\n' "${hdr}" | awk -F': ' 'tolower($1) == "etag" { v = $2 } END { print v }' | tr -d '"')"
  if [ "${len}" != "${size}" ] || [ "${tag}" != "${etag}" ]; then
    echo "FATAL: upstream changed for ${url}: length=${len} etag=${tag}, pinned ${size} ${etag}" >&2
    return 1
  fi
}

fetch_to() {  # url part target: grow part to >= target bytes in verified chunks
  local url="$1" part="$2" target="$3" have end code got attempt
  have=$(stat -c %s "${part}")
  while [ "${have}" -lt "${target}" ]; do
    end=$((have + CHUNK - 1))
    if [ "${end}" -ge "${target}" ]; then end=$((target - 1)); fi
    attempt=0
    while :; do
      attempt=$((attempt + 1))
      rm -f "${part}.chunk"
      if code="$("${CURL[@]}" -r "${have}-${end}" -o "${part}.chunk" -w '%{http_code}' "${url}" < /dev/null)"; then
        got=$(stat -c %s "${part}.chunk" 2>/dev/null || echo 0)
        if [ "${code}" = "206" ] && [ "${got}" -eq $((end - have + 1)) ]; then
          break
        fi
        echo "attempt ${attempt}: range ${have}-${end} gave HTTP ${code}, ${got} bytes" >&2
      else
        echo "attempt ${attempt}: curl failed for range ${have}-${end} of ${url}" >&2
      fi
      if [ "${attempt}" -ge "${MAX_ATTEMPTS}" ]; then
        echo "FATAL: giving up on ${url} (partial prefix kept for resume)" >&2
        rm -f "${part}.chunk"
        return 1
      fi
      sleep $((attempt * 10))
    done
    cat "${part}.chunk" >> "${part}"
    rm -f "${part}.chunk"
    have=$(stat -c %s "${part}")
  done
}

: > "${DL}/prefixes.tsv.part"
count=0
total_bytes=0
while read -r name url size etag initial; do
  out="${DL}/prefix/${name}.prefix"
  part="${out}.part"
  result=""
  if [ -s "${out}" ]; then
    if result="$(python3 "${HELPER}" check "${SOURCES}" "${name}" "${out}" < /dev/null)"; then
      echo "cached ok ${name}"
    else
      echo "cached ${name} failed validation; refetching"
      rm -f "${out}"
      result=""
    fi
  fi
  if [ ! -s "${out}" ]; then
    pin_check "${url}" "${size}" "${etag}"
    touch "${part}"
    target="${initial}"
    round=0
    while :; do
      round=$((round + 1))
      if [ "${round}" -gt "${MAX_ROUNDS}" ]; then
        echo "FATAL: ${name}: needed prefix not reached after ${MAX_ROUNDS} extensions" >&2
        exit 1
      fi
      fetch_to "${url}" "${part}" "${target}"
      set +e
      result="$(python3 "${HELPER}" check "${SOURCES}" "${name}" "${part}" < /dev/null)"
      rc=$?
      set -e
      if [ "${rc}" -eq 0 ]; then
        break
      elif [ "${rc}" -eq 3 ]; then
        next="${result#more }"
        have=$(stat -c %s "${part}")
        echo "  ${name}: prefix ${have} bytes does not cover table + kept heap yet; extending to ${next}"
        if [ "${next}" -le "${have}" ]; then
          echo "FATAL: ${name}: extension target ${next} not beyond ${have}" >&2
          exit 1
        fi
        target="${next}"
      else
        echo "FATAL: ${name}: semantically invalid payload" >&2
        mv "${part}" "${part}.rejected"
        exit 1
      fi
    done
    mv "${part}" "${out}"
  fi
  read -r _ok tdigest pdigest values need <<< "${result}"
  pbytes=$(stat -c %s "${out}")
  echo "ok ${name} prefix_bytes=${pbytes} of ${size} values=${values} decoded_need=${need} table_sha256=${tdigest} pix_sha256=${pdigest}"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${name}" "${pbytes}" "${values}" "${tdigest}" "${pdigest}" "${need}" >> "${DL}/prefixes.tsv.part"
  count=$((count + 1))
  total_bytes=$((total_bytes + pbytes))
done < <(python3 "${HELPER}" names "${SOURCES}")

expected=$(($(wc -l < "${SOURCES}") - 1))
if [ "${count}" -ne "${expected}" ]; then
  echo "FATAL: validated ${count} files, expected ${expected}" >&2
  exit 1
fi
mv "${DL}/prefixes.tsv.part" "${DL}/prefixes.tsv"
echo "[$(date -u -Is)] download complete files=${count} prefix_bytes=${total_bytes}"
