#!/usr/bin/env bash
# MetaboLights MTBLS13712: fetch only the ChemStation <run>.D/DATA.MS member
# of each of the 333 experimental TW* GC-MS runs (FILES/RAW_FILES/<run>.zip;
# the 9 STDH* alkane-standard injections are not fetched), by exact HTTP byte
# range: local header + DEFLATE data + data descriptor, ending where the next
# ZIP member begins. Ranges, sizes, CRC32 and member names are pinned in
# members.tsv (produced by discover.sh from each archive's central directory).
#
# Each member is checked for HTTP 206 with a Content-Range inside the pinned
# archive size (which pins the archive too), the local header name/method,
# DEFLATE termination exactly at the compressed size, the data descriptor,
# CRC32 and size of the inflated DATA.MS, and a full strict DATA.MS decode
# (header strings, method TH_STD_AUTO, model MSD, data name = run, every scan
# record, the two closing index tables and the zero padding, abundance sum vs
# stored TIC). Members are kept compressed as fetched; build.sh inflates them.
#
# A member whose CRC matches but whose DATA.MS fails the strict decode is
# damaged upstream: it is moved to quarantine/ (never padded) and the script
# finishes the other runs, then fails listing the runs to exclude in
# members.tsv. Transport problems are retried (HTTPS first, plain HTTP
# fallback because the proxy intermittently answers HTTPS CONNECT with 503;
# integrity rests on Content-Range + CRC32 + decode, not on TLS).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RECIPE_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "${DATA_DIR}" in /*) DATA_ROOT="${DATA_DIR}" ;; *) DATA_ROOT="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="metabolights_mtbls13712_agilent_5975_gcms_scan_mz_codes_u16"
STUDY_PATH="ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13712"
RAW_PATH="${STUDY_PATH}/FILES/RAW_FILES"
ROOT="${DATA_ROOT}/downloads/${ID}"
MEMBER_DIR="${ROOT}/members"
QUAR_DIR="${ROOT}/quarantine"
LOG_DIR="${DATA_ROOT}/logs/${ID}"
MEMBERS="${RECIPE_DIR}/members.tsv"
HELPER="${RECIPE_DIR}/scripts/mtbls13712_gcms.py"
UA="openzl-public-datasets-collection/1.0"
EXPECTED_MEMBERS=333
EXPECTED_RANGE_BYTES=570229493

mkdir -p "${ROOT}" "${MEMBER_DIR}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=${ID}"

# fetch URLPATH [curl args...]: HTTPS (short retry), then plain HTTP (long retry)
fetch() {
  local urlpath="$1"
  shift
  curl -fsS --retry 2 --retry-delay 3 --retry-all-errors --connect-timeout 60 \
       --speed-limit 1024 --speed-time 120 -A "${UA}" "$@" "https://${urlpath}" \
    || curl -fsS --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
       --speed-limit 1024 --speed-time 120 -A "${UA}" "$@" "http://${urlpath}"
}

# 0. Parser self-test on a synthetic DATA.MS inside a real ZIP.
python3 -I "${HELPER}" selftest --workdir "${ROOT}"

# 1. License gate (re-fetched every run).
rm -f "${ROOT}/i_Investigation.txt.part"
fetch "${STUDY_PATH}/i_Investigation.txt" -L --max-filesize 2000000 -o "${ROOT}/i_Investigation.txt.part"
mv "${ROOT}/i_Investigation.txt.part" "${ROOT}/i_Investigation.txt"
python3 -I - "${ROOT}/i_Investigation.txt" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read().splitlines()
def field(key):
    return [l.split("\t", 1)[1].strip().strip('"') for l in t if l.startswith(key + "\t")]
lic = field("Comment[License]")
if lic != ["CC0 1.0 Universal"]:
    raise SystemExit(f"FATAL: expected 'Comment[License]\\tCC0 1.0 Universal', got {lic!r}")
ident = field("Study Identifier")
if ident != ["MTBLS13712"]:
    raise SystemExit(f"FATAL: unexpected Study Identifier {ident!r}")
design = " ".join(field("Study Design Type"))
for need in ("Agilent 6890 GC", "Agilent 5975 MSD"):
    if need not in design:
        raise SystemExit(f"FATAL: Study Design Type lacks {need!r}")
print("license ok: CC0 1.0 Universal; study MTBLS13712; Agilent 6890 GC + 5975 MSD")
PY
sha256sum "${ROOT}/i_Investigation.txt"

# 2. Pinned table sanity (333 TW runs, no STDH standards).
n_rows=$(($(wc -l < "${MEMBERS}") - 1))
range_total="$(awk -F'\t' 'NR > 1 { s += $4 - $3 + 1 } END { print s }' "${MEMBERS}")"
non_tw="$(awk -F'\t' 'NR > 1 && $1 !~ /^TW[0-9]+[a-z]?$/' "${MEMBERS}" | wc -l)"
if [ "${n_rows}" != "${EXPECTED_MEMBERS}" ] || [ "${range_total}" != "${EXPECTED_RANGE_BYTES}" ] || [ "${non_tw}" != 0 ]; then
  echo "FATAL: members.tsv has ${n_rows} rows / ${range_total} bytes / ${non_tw} non-TW rows"; exit 1
fi

# 3. Liveness (one-byte range GET with -L).
first="$(awk -F'\t' 'NR == 2 { print $1 }' "${MEMBERS}")"
fetch "${RAW_PATH}/${first}.zip" -L --max-time 60 -r 0-0 -o /dev/null
echo "liveness ok: ${first}.zip"

# 4. Member ranges. Validated members are kept across re-runs; partial
#    .part files are resumed with a range request for the missing suffix.
fetched=0
cached=0
damaged=()
while IFS=$'\t' read -r -u 3 run zip_bytes off end _csz _usz _crc _name; do
  [ "${run}" = "run" ] && continue
  out="${MEMBER_DIR}/${run}.datams.zipmember"
  hdr="${MEMBER_DIR}/${run}.headers"
  want=$((end - off + 1))
  validate() {
    python3 -I "${HELPER}" member --range-file "$1" --headers "$2" --members "${MEMBERS}" --run "${run}"
  }
  if [ -s "${out}" ] && [ -s "${hdr}" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate "${out}" "${hdr}" > /dev/null 2>&1; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached ${run} failed validation; refetching"
    rm -f "${out}" "${hdr}"
  fi
  ok=0
  for attempt in 1 2 3 4 5 6; do
    have=0
    [ -f "${out}.part" ] && have="$(stat -c %s "${out}.part")"
    if [ "${have}" -gt "${want}" ]; then rm -f "${out}.part" "${hdr}.part"; have=0; fi
    [ "${have}" = 0 ] && rm -f "${hdr}.part"
    if [ "${have}" -lt "${want}" ]; then
      start=$((off + have))
      rm -f "${out}.chunk" "${hdr}.chunk"
      fetch "${RAW_PATH}/${run}.zip" -r "${start}-${end}" -D "${hdr}.chunk" -o "${out}.chunk" || true
      # keep the received bytes only if the final response is the requested 206 range
      cr="$(grep -i '^content-range:' "${hdr}.chunk" 2>/dev/null | tail -n 1 | tr -d '\r' | tr 'A-Z' 'a-z' || true)"
      got=0
      [ -f "${out}.chunk" ] && got="$(stat -c %s "${out}.chunk")"
      if [ "${cr}" = "content-range: bytes ${start}-${end}/${zip_bytes}" ] && [ "${got}" -le $((end - start + 1)) ]; then
        cat "${out}.chunk" >> "${out}.part"
        cat "${hdr}.chunk" >> "${hdr}.part"
      fi
      rm -f "${out}.chunk" "${hdr}.chunk"
      have=0
      [ -f "${out}.part" ] && have="$(stat -c %s "${out}.part")"
      if [ "${have}" -lt "${want}" ]; then
        echo "attempt ${attempt} for ${run}: transfer incomplete (${have}/${want} bytes); resuming"
        sleep $((attempt * 10))
        continue
      fi
    fi
    set +e
    validate "${out}.part" "${hdr}.part" 2> "${MEMBER_DIR}/${run}.validate.err"
    rc=$?
    set -e
    cat "${MEMBER_DIR}/${run}.validate.err"
    if [ "${rc}" = 0 ]; then
      mv "${hdr}.part" "${hdr}"
      mv "${out}.part" "${out}"
      rm -f "${MEMBER_DIR}/${run}.validate.err"
      ok=1
      break
    elif [ "${rc}" = 3 ]; then
      mkdir -p "${QUAR_DIR}"
      mv "${out}.part" "${QUAR_DIR}/${run}.datams.zipmember"
      mv "${hdr}.part" "${QUAR_DIR}/${run}.headers"
      mv "${MEMBER_DIR}/${run}.validate.err" "${QUAR_DIR}/${run}.validate.err"
      echo "SOURCE-DAMAGED ${run}: CRC-valid member fails the strict DATA.MS decode; quarantined"
      ok=2
      break
    fi
    echo "attempt ${attempt} for ${run} failed integrity validation; refetching from scratch"
    rm -f "${out}.part" "${hdr}.part"
    sleep $((attempt * 10))
  done
  if [ "${ok}" = 2 ]; then
    damaged+=("${run}")
    continue
  fi
  if [ "${ok}" != 1 ]; then
    echo "FATAL: ${run} could not be fetched and validated"; exit 1
  fi
  fetched=$((fetched + 1))
  if [ $((fetched % 25)) = 0 ]; then echo "[$(date -Is)] progress fetched=${fetched} cached=${cached}"; fi
done 3< "${MEMBERS}"

if [ "${#damaged[@]}" -gt 0 ]; then
  echo "FATAL: ${#damaged[@]} run(s) damaged upstream (see ${QUAR_DIR}/*.validate.err): ${damaged[*]}"
  echo "Exclude them in members.tsv / discover.sh EXCLUDE and the expected totals, then re-run (validated members are cached)."
  exit 1
fi
have="$(find "${MEMBER_DIR}" -name '*.datams.zipmember' | wc -l)"
bytes="$(find "${MEMBER_DIR}" -name '*.datams.zipmember' -printf '%s\n' | awk '{ s += $1 } END { print s + 0 }')"
if [ "${have}" != "${EXPECTED_MEMBERS}" ] || [ "${bytes}" != "${EXPECTED_RANGE_BYTES}" ]; then
  echo "FATAL: have ${have} members / ${bytes} bytes, expected ${EXPECTED_MEMBERS} / ${EXPECTED_RANGE_BYTES}"; exit 1
fi
( cd "${MEMBER_DIR}" && sha256sum ./*.datams.zipmember > ../members.sha256 )
echo "[$(date -Is)] download done members=${have} fetched=${fetched} cached=${cached} bytes=${bytes}"
