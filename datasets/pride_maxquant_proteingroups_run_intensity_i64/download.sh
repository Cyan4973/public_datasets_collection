#!/usr/bin/env bash
# Fetch the pinned MaxQuant proteinGroups.txt tables (scripts/projects.tsv) of
# CC0 PRIDE projects. For every project the PRIDE v3 record and file listing
# are re-fetched and must still show CC0, modern Orbitrap instruments, no
# labeled quantification and the pinned size/path (PRIDE publishes no
# checksums). Each table is fully parsed before it is accepted.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
case "${DATA_DIR}" in /*) ;; *) DATA_DIR="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="pride_maxquant_proteingroups_run_intensity_i64"
ROOT="${DATA_DIR}/downloads/${ID}"
LOG_DIR="${DATA_DIR}/logs/${ID}"
PROJECTS="${SCRIPT_DIR}/scripts/projects.tsv"
PY="${SCRIPT_DIR}/scripts/pg.py"
API="https://www.ebi.ac.uk/pride/ws/archive/v3"
UA="openzl-public-datasets-collection/1.0"

mkdir -p "${ROOT}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/download.${RUN_TS}.log" "${LOG_DIR}/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=${ID}"
python3 -I "${PY}" selftest

getjson() {  # URL OUT
  rm -f "$2.part"
  curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors --max-time 180 \
    --max-filesize 20000000 -A "${UA}" -H "Accept: application/json" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

fetch() {  # ARCHIVE_PATH OUT ; resumable, https then http (the proxy has
           # intermittently refused CONNECT to ftp.pride.ebi.ac.uk)
  local scheme
  for scheme in https http; do
    if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 -A "${UA}" -sS \
         -o "$2" "${scheme}://ftp.pride.ebi.ac.uk/$1"; then
      return 0
    fi
    echo "warn: ${scheme} fetch failed for $1"
  done
  return 1
}

# Liveness: one-byte range GET of the first pinned table.
first="$(awk -F'\t' '!/^#/ && NF {print $3; exit}' "${PROJECTS}")"
code="000"
for scheme in https http; do
  code="$(curl -sS -L --max-time 60 -r 0-0 -A "${UA}" -o /dev/null -w '%{http_code}' "${scheme}://ftp.pride.ebi.ac.uk/${first}" || true)"
  case "${code}" in 200|206) echo "liveness ok: ${scheme} http=${code}"; break ;; esac
done
case "${code}" in 200|206) ;; *) echo "FATAL: liveness HTTP ${code}"; exit 1 ;; esac

n=0; bad=(); excl=()
while IFS=$'\t' read -r -u 3 acc size path runs inst pub; do
  case "${acc}" in ''|'#'*) continue ;; esac
  dir="${ROOT}/${acc}"
  mkdir -p "${dir}"
  out="${dir}/proteinGroups.txt"

  # Metadata gate (license, instrument, quantification, size, location).
  getjson "${API}/projects/${acc}" "${dir}/project.json"
  page=0; files=()
  while :; do
    ff="${dir}/files_${page}.json"
    getjson "${API}/projects/${acc}/files?pageSize=100&page=${page}" "${ff}"
    files+=("${ff}")
    cnt="$(python3 -I -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "${ff}")"
    [ "${cnt}" -lt 100 ] && break
    page=$((page + 1))
  done
  meta="$(python3 -I "${PY}" meta-check "${acc}" "${dir}/project.json" "${files[@]}")"
  want="$(printf 'OK\t%s\t%s\t%s' "${acc}" "${size}" "${path}")"
  case "${meta}" in
    "${want}"$'\t'*) ;;
    *) echo "INVALID ${acc}: metadata gate: ${meta}"; bad+=("${acc}"); continue ;;
  esac

  if [ -f "${out}" ] && [ "$(stat -c %s "${out}")" = "${size}" ]; then
    echo "present ${acc}; re-validating"
  else
    rm -f "${out}"
    part="${out}.part"
    if [ -f "${part}" ] && [ "$(stat -c %s "${part}")" -gt "${size}" ]; then rm -f "${part}"; fi
    if [ ! -f "${part}" ] || [ "$(stat -c %s "${part}")" != "${size}" ]; then
      echo "[$(date -Is)] fetch ${acc} (${size} bytes)"
      fetch "${path}" "${part}" || { echo "INVALID ${acc}: transfer failed"; bad+=("${acc}"); continue; }
    fi
    got="$(stat -c %s "${part}")"
    if [ "${got}" != "${size}" ]; then
      echo "INVALID ${acc}: size ${got} != ${size}"; bad+=("${acc}"); continue
    fi
    mv "${part}" "${out}"
  fi
  # Full parse: 0 valid, 3 = genuine MaxQuant table excluded by the
  # exact-integer rule (kept on disk, build.sh skips it), else invalid.
  rc=0; python3 -I "${PY}" validate "${out}" || rc=$?
  case "${rc}" in
    0) ;;
    3) excl+=("${acc}") ;;
    *) bad+=("${acc}"); continue ;;
  esac
  n=$((n + 1))
done 3< "${PROJECTS}"
echo "excluded_non_integer=${#excl[@]} ${excl[*]:-}"
pinned="$(grep -vc '^#' "${PROJECTS}")"
if [ "${#bad[@]}" -gt 0 ]; then
  echo "FATAL: ${#bad[@]} of ${pinned} pinned projects failed: ${bad[*]}"
  exit 1
fi
valid=$((n - ${#excl[@]}))
[ "${valid}" -ge 50 ] || { echo "FATAL: only ${valid} exact-integer projects (< 50)"; exit 1; }
[ "${n}" -eq "${pinned}" ] || { echo "FATAL: have ${n} of ${pinned}"; exit 1; }
( cd "${ROOT}" && sha256sum ./*/proteinGroups.txt > checksums.sha256 )
echo "[$(date -Is)] download done projects=${n} bytes=$(cat "${ROOT}"/*/proteinGroups.txt | wc -c)"
