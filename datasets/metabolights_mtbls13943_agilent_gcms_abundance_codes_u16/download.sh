#!/usr/bin/env bash
# MetaboLights MTBLS13943: fetch only the full-scan ChemStation data.ms member
# of each of the 105 pinned GC-MS runs (RAW_FILES/<run>.D.zip; blanks and the
# two source-damaged runs D-20, H-14 excluded, see README), by
# exact HTTP byte range (local header + DEFLATE data, ending where the next
# ZIP member begins). Ranges, sizes and CRC32 are pinned in members.tsv
# (produced by discover.sh from each archive's central directory).
#
# Every member is checked for HTTP 206 with the exact Content-Range (which
# also pins the archive size), the local header (name, method, CRC, sizes),
# DEFLATE termination exactly at the compressed size, CRC32 and size of the
# inflated data.ms, and a full strict data.ms decode (header strings, method
# ScanSIM_Trp_MSTFA_2, MS model 5977B, every scan's structure, the closing
# per-scan index, and decoded-abundance sum vs stored TIC). Members are kept
# compressed as fetched; build.sh inflates them locally.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RECIPE_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "${DATA_DIR}" in /*) DATA_ROOT="${DATA_DIR}" ;; *) DATA_ROOT="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="metabolights_mtbls13943_agilent_gcms_abundance_codes_u16"
STUDY="https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13943"
RAW="${STUDY}/FILES/RAW_FILES"
ROOT="${DATA_ROOT}/downloads/${ID}"
MEMBER_DIR="${ROOT}/members"
LOG_DIR="${DATA_ROOT}/logs/${ID}"
MEMBERS="${RECIPE_DIR}/members.tsv"
HELPER="${RECIPE_DIR}/scripts/mtbls_gcms.py"
UA="openzl-public-datasets-collection/1.0"
EXPECTED_MEMBERS=105
EXPECTED_RANGE_BYTES=622277442

mkdir -p "${ROOT}" "${MEMBER_DIR}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=${ID}"

small_get() {  # url out maxbytes
  rm -f "$2.part"
  curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 \
    --max-filesize "$3" -A "${UA}" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# 0. Parser self-test on a synthetic data.ms inside a real ZIP.
python3 -I "${HELPER}" selftest --workdir "${ROOT}"

# 1. License gate (re-fetched every run).
small_get "${STUDY}/i_Investigation.txt" "${ROOT}/i_Investigation.txt" 2000000
python3 -I - "${ROOT}/i_Investigation.txt" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read().splitlines()
lic = [l.split("\t", 1)[1].strip().strip('"') for l in t if l.startswith("Comment[License]\t")]
if lic != ["CC0 1.0 Universal"]:
    raise SystemExit(f"FATAL: expected 'Comment[License]\\tCC0 1.0 Universal', got {lic!r}")
ident = [l.split("\t", 1)[1].strip().strip('"') for l in t if l.startswith("Study Identifier\t")]
if ident != ["MTBLS13943"]:
    raise SystemExit(f"FATAL: unexpected Study Identifier {ident!r}")
print("license ok: CC0 1.0 Universal; study MTBLS13943")
PY
sha256sum "${ROOT}/i_Investigation.txt"

# 2. Pinned table sanity.
n_rows=$(($(wc -l < "${MEMBERS}") - 1))
range_total="$(awk -F'\t' 'NR > 1 { s += $4 - $3 + 1 } END { print s }' "${MEMBERS}")"
if [ "${n_rows}" != "${EXPECTED_MEMBERS}" ] || [ "${range_total}" != "${EXPECTED_RANGE_BYTES}" ]; then
  echo "FATAL: members.tsv has ${n_rows} rows / ${range_total} bytes"; exit 1
fi

# 3. Liveness (one-byte range GET with -L).
first="$(awk -F'\t' 'NR == 2 { print $1 }' "${MEMBERS}")"
curl -fsSL --max-time 60 -r 0-0 -A "${UA}" -o /dev/null "${RAW}/${first}.D.zip"
echo "liveness ok: ${first}.D.zip"

# 4. Member ranges; validated members are kept across re-runs.
fetched=0
cached=0
while IFS=$'\t' read -r -u 3 run zip_bytes off end _csz _usz _crc _folder; do
  [ "${run}" = "run" ] && continue
  out="${MEMBER_DIR}/${run}.data.ms.zipmember"
  hdr="${MEMBER_DIR}/${run}.headers"
  validate() {
    python3 -I "${HELPER}" member --range-file "$1" --headers "$2" --members "${MEMBERS}" --run "${run}"
  }
  if [ -s "${out}" ] && [ -s "${hdr}" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate "${out}" "${hdr}" > /dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached ${run} failed validation; refetching"
  fi
  rm -f "${out}" "${hdr}"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "${out}.part" "${hdr}.part"
    if curl -fsS --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
         --speed-limit 1024 --speed-time 120 -A "${UA}" \
         -r "${off}-${end}" -D "${hdr}.part" -o "${out}.part" "${RAW}/${run}.D.zip" \
       && validate "${out}.part" "${hdr}.part"; then
      mv "${hdr}.part" "${hdr}"
      mv "${out}.part" "${out}"
      ok=1
      break
    fi
    echo "attempt ${attempt} for ${run} failed; retrying"
    sleep $((attempt * 10))
  done
  if [ "${ok}" != 1 ]; then
    rm -f "${out}.part" "${hdr}.part"
    echo "FATAL: ${run} could not be fetched and validated"; exit 1
  fi
  fetched=$((fetched + 1))
done 3< "${MEMBERS}"

have="$(find "${MEMBER_DIR}" -name '*.data.ms.zipmember' | wc -l)"
bytes="$(find "${MEMBER_DIR}" -name '*.data.ms.zipmember' -printf '%s\n' | awk '{ s += $1 } END { print s + 0 }')"
if [ "${have}" != "${EXPECTED_MEMBERS}" ] || [ "${bytes}" != "${EXPECTED_RANGE_BYTES}" ]; then
  echo "FATAL: have ${have} members / ${bytes} bytes, expected ${EXPECTED_MEMBERS} / ${EXPECTED_RANGE_BYTES}"; exit 1
fi
( cd "${MEMBER_DIR}" && sha256sum ./*.data.ms.zipmember > ../members.sha256 )
echo "[$(date -Is)] download done members=${have} fetched=${fetched} cached=${cached} bytes=${bytes}"
